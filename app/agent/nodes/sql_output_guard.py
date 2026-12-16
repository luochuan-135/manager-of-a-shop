"""C5 SQL 输出守卫：generate_sql / correct_sql 之后、validate/execute 之前拦截非 SELECT/WITH 输出。

D2-1：判定逻辑收敛为**唯一纯函数** `classify_sql_output(raw, source_hint)`：
- 去 Markdown 围栏、首尾空白与末尾分号；
- 首个 token 必须是 `SELECT` / `WITH`（注释先剔除，故允许前置注释）；
- 在“去掉注释与字符串/反引号字面量”后的 skeleton 上做**位置感知** CJK 判定：
  只有处于合法别名/标识符位置的中文才放行（`AS 销售额`、`SUM(x) 销售额`、
  `SELECT 商品名称`、`ORDER BY 销售额` 等），其余 CJK 一律 `mixed_text`；
- 语句中出现中文句读标点（注释/字符串外）→ `mixed_text`；
- 分号后仍有非空尾随内容 → 多语句/尾随文本拦截。
拓扑守卫与 `execute_sql` 唯一执行入口都调用它，不得另写第二套判定。

守卫只决定「执行 / 不执行 + 文本回退」，不写 `behavior`（`non_sql` 只能由行为路由产生）。
同一实现注册在 `generate_sql` 与 `correct_sql` 之后；仅按 `correction_attempts > 0`
追加来源标注（`correct_sql` / `generate_sql`），判定逻辑不变。
"""

import re
import time

import sqlglot
from sqlglot import exp
from sqlglot.errors import ParseError

from langgraph.runtime import Runtime

from app.agent.context import DataAgentContext
from app.agent.observability import elapsed_ms, emit, redact_text
from app.agent.state import DataAgentState
from app.core.logging import logger

NON_SQL_MESSAGE = "我无法把这个问题转换为可执行 SQL，请补充指标/时间/维度。"
_SELECT_START_RE = re.compile(r"(?is)^(?:select|with)\b")
_FENCE_LINE_RE = re.compile(r"^\s*```[^\n]*$", re.M)
_LEADING_FENCE_RE = re.compile(r"^```[a-zA-Z0-9_+-]*\s*")
_TRAILING_FENCE_RE = re.compile(r"\s*```$")
# 中日韩字符 + CJK 标点 + 全角字符（与 D2_PROTOCOL §3.1 一致）
_CJK_RE = re.compile(r"[\u3000-\u303f\u3400-\u4dbf\u4e00-\u9fff\uff00-\uffef]")
# 连续 CJK 片段（位置感知判定的基本单位）
_CJK_RUN_RE = re.compile(r"[\u3400-\u4dbf\u4e00-\u9fff]+")
# 中文句读标点：出现在注释/字符串外即硬拦截
_CJK_PUNCT_RE = re.compile(r"[，。；！？、：]")
# skeleton token 化：引号/反引号块、标点、标识符、数字、CJK 片段、其他单字符
_TOKEN_RE = re.compile(
    r"'[^']*'"
    r'|"[^"]*"'
    r"|`[^`]*`"
    r"|[(),;]"
    r"|[A-Za-z_][A-Za-z0-9_$.]*"
    r"|\d+(?:\.\d+)?"
    r"|[\u3400-\u4dbf\u4e00-\u9fff]+"
    r"|\S",
    re.S,
)
# 合法别名/标识符位置后继 token
_ALIAS_FOLLOWERS = {",", "from", "where", "group", "order", "having", "limit", ")"}

# 拦截原因
REASON_NON_SELECT = "non_select_text"
REASON_MIXED = "mixed_text"
REASON_MULTI = "multi_statement_or_tail_text"
REASON_INVALID_SQL = "invalid_sql"
REASON_SIDE_EFFECT = "unsafe_side_effect"

# AST 白名单：根语句只能是 SELECT（含 WITH ... SELECT）或 SELECT 的集合运算。
# 不把 DELETE/UPDATE/INSERT/CREATE/ALTER/DROP/事务/Command 等放进白名单；
# 即使文本以 WITH 开头，也不靠字符串判断。
_ALLOWED_AST_ROOTS = (exp.Select, exp.SetOperation)
# 有副作用/可被用来拖垮会话的内置函数（AST Anonymous 节点，不是整句字符串黑名单）。
_SIDE_EFFECT_FUNCTIONS = frozenset({
    "sleep", "benchmark", "load_file", "get_lock", "release_lock",
    "release_all_locks", "is_free_lock", "is_used_lock", "master_pos_wait",
    "wait_for_executed_gtid_set",
})


def _strip_fences(text: str) -> str:
    """去掉整行 Markdown 围栏（含语句中间的闭合围栏）与首尾空白。"""
    sql = (text or "").strip()
    sql = _FENCE_LINE_RE.sub("", sql)
    sql = _LEADING_FENCE_RE.sub("", sql)
    sql = _TRAILING_FENCE_RE.sub("", sql)
    return sql.strip()


def _scan_sql(text: str) -> tuple[str, list[int]]:
    """扫描 SQL：返回（屏蔽文本, 顶层分号下标列表）。

    屏蔽规则（判定用，不改执行文本）：
    - `-- 行注释`、`# 行注释` 与 `/* 块注释 */` 整体替换为空格；
    - 单引号 / 双引号 / 反引号包裹的内容替换为空格（引号本身保留）；
    - 括号深度 0 且位于引号/注释外时记录分号位置（用于多语句判定）。
    """
    chars = list(text)
    out = list(text)
    semicolons: list[int] = []
    depth = 0
    state = "normal"
    i, n = 0, len(text)
    while i < n:
        ch = text[i]
        nxt = text[i + 1] if i + 1 < n else ""
        if state == "normal":
            if ch == "-" and nxt == "-":
                out[i] = " "
                out[i + 1] = " "
                state = "line_comment"
                i += 2
                continue
            if ch == "/" and nxt == "*":
                out[i] = " "
                out[i + 1] = " "
                state = "block_comment"
                i += 2
                continue
            if ch == "#":
                out[i] = " "
                state = "line_comment"
                i += 1
                continue
            if ch in ("'", '"', "`"):
                state = {"'": "single", '"': "double", "`": "backtick"}[ch]
                i += 1
                continue
            if ch == "(":
                depth += 1
            elif ch == ")":
                depth = max(0, depth - 1)
            elif ch == ";" and depth == 0:
                semicolons.append(i)
            i += 1
            continue
        if state == "line_comment":
            if ch == "\n":
                state = "normal"
                i += 1
                continue
            out[i] = " "
            i += 1
            continue
        if state == "block_comment":
            if ch == "*" and nxt == "/":
                out[i] = " "
                out[i + 1] = " "
                state = "normal"
                i += 2
                continue
            if ch != "\n":
                out[i] = " "
            i += 1
            continue
        # 引号 / 反引号内部：屏蔽内容，保留换行；反引号不支持反斜杠转义
        quote = {"single": "'", "double": '"', "backtick": "`"}[state]
        if ch == "\\" and state != "backtick":
            out[i] = " "
            if i + 1 < n:
                out[i + 1] = " "
            i += 2
            continue
        if ch == quote:
            if nxt == quote:  # '' / "" / `` 转义
                out[i] = " "
                out[i + 1] = " "
                i += 2
                continue
            state = "normal"
            i += 1
            continue
        if ch != "\n":
            out[i] = " "
        i += 1
    return "".join(out), semicolons


def _is_expr_end_token(token: str) -> bool:
    """表达式结束 token：标识符 / 数字 / `)` / 引号内容。"""
    if token == ")":
        return True
    if token.startswith(("'", '"', "`")):
        return True
    if re.fullmatch(r"\d+(?:\.\d+)?", token):
        return True
    return bool(re.fullmatch(r"[A-Za-z_][A-Za-z0-9_$.]*", token))


def _is_legal_cjk_position(tokens: list[str], index: int, depth: int,
                           select_depths: set[int], by_depths: set[int]) -> bool:
    """CJK 片段是否处于合法别名/标识符位置。

    合法位置：
    - `AS` 之后（`AS 销售额`）；
    - `BY` 之后（`ORDER BY 销售额` / `GROUP BY 商品名称`）；
    - `BY` 子句内逗号之后（`ORDER BY 销售额 DESC, 品牌 ASC`）；
    - `SELECT` 之后（`SELECT 商品名称`）；
    - SELECT 列表内逗号之后（`SELECT 商品名称, 销售件数`）；
    - SELECT 列表内、表达式结束 token 之后且后继为 `, FROM WHERE GROUP ORDER HAVING LIMIT )`
      或语句结束（`SUM(x) 销售额`）。
    """
    prev = tokens[index - 1].lower() if index > 0 else ""
    nxt = tokens[index + 1].lower() if index + 1 < len(tokens) else ""
    if prev in ("as", "by", "select"):
        return True
    if prev == "," and (depth in select_depths or depth in by_depths):
        return True
    if (depth in select_depths and index > 0 and _is_expr_end_token(tokens[index - 1])
            and (not nxt or nxt in _ALIAS_FOLLOWERS)):
        return True
    return False


def _has_non_alias_cjk(skeleton: str) -> bool:
    """skeleton 上逐 token 判定 CJK：非合法别名/标识符位置即视为混合文本。"""
    tokens = _TOKEN_RE.findall(skeleton)
    depth = 0
    select_depths: set[int] = set()
    by_depths: set[int] = set()
    for index, token in enumerate(tokens):
        if _CJK_RUN_RE.fullmatch(token):
            if not _is_legal_cjk_position(tokens, index, depth, select_depths, by_depths):
                return True
            continue
        if _CJK_RE.search(token):
            # 非连续 CJK 片段里的 CJK/全角字符（如全角括号）同样按混合文本处理
            return True
        if token == "(":
            depth += 1
            continue
        if token == ")":
            select_depths.discard(depth)
            by_depths.discard(depth)
            depth = max(0, depth - 1)
            continue
        low = token.lower()
        if low == "select":
            select_depths.add(depth)
        elif low == "from":
            select_depths.discard(depth)
        elif low == "by":
            by_depths.add(depth)
        elif low in ("limit", "having", ";"):
            by_depths.discard(depth)
    return False


def _sqlglot_readonly_rejection(statement: str) -> str | None:
    """用 sqlglot(MySQL) 的 AST 做只读判定；通过返回 None，否则返回拦截 reason。

    - 必须恰好解析为 1 条语句；
    - 根节点只能是 Select / SetOperation（Union/Intersect/Except）；
    - 树里不得有 Lock（FOR UPDATE / FOR SHARE / LOCK IN SHARE MODE）、
      Into（SELECT ... INTO 语句）、Hint（/*+ ... */，可 SET_VAR 绕过）、Command；
    - 拒绝 SLEEP/BENCHMARK/LOAD_FILE/GET_LOCK 等有副作用的函数调用；
    - MySQL 可执行版本注释 /*! ... */ 会被服务器执行但 sqlglot 会当普通注释忽略，
      因此必须显式拒绝。
    """
    # MySQL 条件注释 sqlglot 30.40 的 tokenizer 不保留（实测），见 tests。
    if "/*!" in statement:
        return REASON_SIDE_EFFECT
    try:
        parsed = sqlglot.parse(statement, read="mysql")
    except ParseError:
        return REASON_INVALID_SQL
    except Exception:  # noqa: BLE001 - 解析器异常一律拒绝（fail closed）
        return REASON_INVALID_SQL

    parsed = [item for item in parsed if item is not None]
    if len(parsed) != 1:
        return REASON_MULTI
    root = parsed[0]
    if not isinstance(root, _ALLOWED_AST_ROOTS):
        return REASON_NON_SELECT
    for node in root.walk():
        if isinstance(node, (exp.Lock, exp.Into, exp.Hint, exp.Command)):
            return REASON_SIDE_EFFECT
        if isinstance(node, exp.Anonymous) and str(node.name).lower() in _SIDE_EFFECT_FUNCTIONS:
            return REASON_SIDE_EFFECT
    return None


def assert_readonly_select(statement: str) -> None:
    """最后一道 AST 断言（execute_sql 在调用 DB 前再调一次）；不通过抛 ValueError。"""
    reason = _sqlglot_readonly_rejection(statement)
    if reason is not None:
        raise ValueError(f"refusing non-read-only SQL: {reason}")


def classify_sql_output(raw: str, source_hint: str = "") -> dict:
    """唯一判定纯函数：返回 `{"sql", "ok", "reason", "source_hint"}`。

    - ok=True：`sql` 为可执行文本（已去围栏/首尾空白/尾分号）
    - ok=False：`reason` ∈ {non_select_text, mixed_text, multi_statement_or_tail_text}
    """
    sql = _strip_fences(raw)
    if not sql:
        return {"sql": "", "ok": False, "reason": REASON_NON_SELECT, "source_hint": source_hint}

    masked, semicolons = _scan_sql(sql)
    if semicolons:
        cut = semicolons[0]
        statement = sql[:cut].strip()
        masked_statement = masked[:cut]
        tail = masked[cut + 1:]
    else:
        statement = sql.strip()
        masked_statement = masked
        tail = ""

    tail = tail.strip()
    if tail:
        # 尾随中文说明（如围栏后附带的解释）优先按混合文本归类；其余按多语句/尾随文本。
        if _CJK_RE.search(tail):
            return {"sql": "", "ok": False, "reason": REASON_MIXED, "source_hint": source_hint}
        return {"sql": "", "ok": False, "reason": REASON_MULTI, "source_hint": source_hint}

    if not statement:
        return {"sql": "", "ok": False, "reason": REASON_NON_SELECT, "source_hint": source_hint}

    if not _SELECT_START_RE.match(masked_statement.lstrip()):
        return {"sql": "", "ok": False, "reason": REASON_NON_SELECT, "source_hint": source_hint}
    # 中文句读标点（注释/字符串外）→ 硬拦截
    if _CJK_PUNCT_RE.search(masked_statement):
        return {"sql": "", "ok": False, "reason": REASON_MIXED, "source_hint": source_hint}
    if _has_non_alias_cjk(masked_statement):
        return {"sql": "", "ok": False, "reason": REASON_MIXED, "source_hint": source_hint}

    # 文本启发式只负责原有 reason 归类；真正的只读边界由下面 sqlglot AST 判定。
    ast_reason = _sqlglot_readonly_rejection(statement)
    if ast_reason is not None:
        return {"sql": "", "ok": False, "reason": ast_reason, "source_hint": source_hint}

    return {"sql": statement, "ok": True, "reason": "", "source_hint": source_hint}


def normalize_sql_candidate(text: str) -> str:
    """去掉 Markdown 围栏、首尾空白与末尾分号。"""
    sql = (text or "").strip()
    sql = re.sub(r"^```[a-zA-Z]*\s*", "", sql)
    sql = re.sub(r"\s*```$", "", sql)
    return sql.strip().rstrip(";").strip()


def is_select_like(sql: str) -> bool:
    return bool(_SELECT_START_RE.match(normalize_sql_candidate(sql)))


async def sql_output_guard(state: DataAgentState, runtime: Runtime[DataAgentContext]):
    start = time.perf_counter()
    emit("node_start", step_id="sql_guard", tool_name="sql_output_guard",
         behavior=state.get("behavior"), output_guard_blocked=state.get("output_guard_blocked"),
         correction_attempts=int(state.get("correction_attempts") or 0))
    writer = runtime.stream_writer
    writer({"stage": "SQL输出守卫"})

    raw_sql = state.get("sql") or ""
    # D0R3-1：仅标注来源（同一判定实现注册在两处），不改判定、不写 behavior
    source = "correct_sql" if int(state.get("correction_attempts") or 0) > 0 else "generate_sql"
    behavior = str(state.get("behavior") or "").strip()
    retries = int(state.get("output_guard_retries") or 0)
    verdict = classify_sql_output(raw_sql, source_hint=source)
    if not verdict["ok"]:
        reason = str(verdict["reason"])
        # D2-1 v3：只对 generate_sql 路径、answer/default、首次拦截标记可重生成（≤1 次）
        retryable = (source == "generate_sql" and behavior in ("answer", "default")
                     and retries < 1)
        logger.warning(f"SQL输出守卫拦截不可执行输出（来源 {source}，原因 {reason}）: {raw_sql[:120]!r}")
        patch = {
            "sql": "",
            "output_guard_blocked": True,
            "output_guard_blocked_reason": f"{reason}:{source}",
            "intercept_reason": f"sql_output_guard[{source}]: {reason}",
        }
        if retryable:
            # 首次拦截可能自愈：不向用户/流写错误文案，避免重生成成功后仍残留
            patch["output_guard_retries"] = retries + 1
        else:
            writer({"message": NON_SQL_MESSAGE})
            patch["message"] = NON_SQL_MESSAGE
        emit("node_end", step_id="sql_guard", tool_name="sql_output_guard",
             behavior=behavior, output_guard_blocked=True, duration_ms=elapsed_ms(start),
             status="blocked", source=source, error_code="guard_block",
             guard_reason=reason, retryable=retryable, retries=retries,
             sql=redact_text(raw_sql))
        return patch

    patch = {"sql": verdict["sql"], "output_guard_blocked": False}
    if retries >= 1:
        # 重生成成功：清掉首次拦截留下的可观测字段，避免“已执行却仍显示被拦”
        patch.update({"intercept_reason": None, "output_guard_blocked_reason": None,
                      "message": None})
    emit("node_end", step_id="sql_guard", tool_name="sql_output_guard",
         behavior=behavior, output_guard_blocked=False, duration_ms=elapsed_ms(start),
         status="ok", source=source, retries=retries, sql=redact_text(verdict["sql"]))
    return patch
