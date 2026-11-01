"""B1 输出列纪律确定性守卫（纯函数，无 LLM 调用）。

只依赖 SQL 结构与问题关键词，不依赖题号/数据集：

- ``select_star``       SELECT 列表出现 ``*`` 或 ``别名.*``
- ``extra_id``          SELECT 列表出现未被问题要求的裸 ``*_id`` 列
                        （``DATE_FORMAT(date_id, ...)`` / ``CAST`` / ``STR_TO_DATE`` 等
                        函数或表达式内部的 ``_id`` 不算）
- ``missing_name``      问题问姓名/名称等，但 SELECT 缺少名称类列
- ``missing_measure``   问题问金额/数量/次数等，但 SELECT 缺少聚合或原始度量
- ``group_granularity`` GROUP BY 在业务维度上多加了 ID 细分（B1.5）

解析口径：只解析外层 SELECT（`WITH` 取主查询、括号内的子查询不参与），
判断前先剥离注释与字符串字面量；GROUP BY 截到 ORDER BY / HAVING / LIMIT 前。
"""

from __future__ import annotations

import re

# ---------------------------------------------------------------------------
# 基础解析
# ---------------------------------------------------------------------------
_SELECT_RE = re.compile(r"(?i)\bselect\b")
_FROM_RE = re.compile(r"(?i)\bfrom\b")
_GROUP_BY_RE = re.compile(r"(?i)\bgroup\s+by\b")
_ORDER_BY_RE = re.compile(r"(?i)\border\s+by\b")
_HAVING_RE = re.compile(r"(?i)\bhaving\b")
_LIMIT_RE = re.compile(r"(?i)\blimit\b")

_AGG_CALL_RE = re.compile(r"(?is)\b(?:count|sum|avg|min|max)\s*\([^)]*\)")
_STAR_ITEM_RE = re.compile(r"(?i)^\s*(?:[a-z0-9_`]+\s*\.\s*)?\*\s*$")
# 裸列：`col` 或 `alias.col`（可带反引号），整条 SELECT 项只有这一个标识符
_BARE_COLUMN_RE = re.compile(r"(?i)^\s*(?:`?[a-z0-9_]+`?\s*\.\s*)?`?([a-z0-9_]+)`?\s*$")
_AS_ALIAS_RE = re.compile(r"(?is)\s+as\s+`?[^\s`]+`?\s*$")
_NAME_TOKEN_RE = re.compile(
    r"(?i)(?:\b[a-z0-9_]+_name\b|\bprovince\b|\bcategory\b|\bbrand\b|\bmember_level\b|\bgender\b)")
_RAW_MEASURE_RE = re.compile(r"(?i)\border_amount\b|\border_quantity\b|\bamount\b|\bquantity\b")

# “按……升序 / 按……排序”属于排序要求，不是展示要求
_ORDER_PHRASE_RE = re.compile(r"按[^，。；;,、]*?(?:升序|降序|排序|排列)")

# ---------------------------------------------------------------------------
# 问题关键词
# ---------------------------------------------------------------------------
_ID_ALLOWANCES: tuple[tuple[tuple[str, ...], frozenset[str]], ...] = (
    (("订单",), frozenset({"order_id"})),
    (("日期",), frozenset({"date_id"})),
    (("客户编号", "客户id", "用户编号", "用户id"), frozenset({"customer_id"})),
    (("商品编号", "商品id", "产品编号", "产品id"), frozenset({"product_id"})),
    (("地区id", "区域id", "大区id"), frozenset({"region_id"})),
)

_NAME_INTENTS: tuple[str, ...] = (
    "姓名", "名称", "是谁", "商品名", "产品名", "客户名",
    "哪些品牌", "哪些品类", "哪些大区", "哪些省份",
    "哪个大区", "哪个省份", "大区是哪些", "省份是哪些", "品类是哪些", "品牌是哪些",
    "会员等级", "性别",
)

# “订单数据/客户数据”是名词而非度量，排除掉“数据”后缀；“哪几个省份”是枚举而非度量，排除“哪几”
_MEASURE_RE = re.compile(r"金额|销售额|总额|消费|数量|件数|次数|人数|客户数(?!据)|订单数(?!据)|多少|(?<!哪)几")

# 比较/过滤场景下度量只用于 WHERE/HAVING/子查询，不要求出现在 SELECT
_MEASURE_FILTER_WORDS: tuple[str, ...] = (
    "高于", "低于", "大于", "小于", "超过", "不少于", "不超过", "多于", "少于", "平均",
)

# 客户实体本身统计时按 customer_id 分组是允许的
_CUSTOMER_ENTITY_WORDS: tuple[str, ...] = ("客户姓名", "每位客户", "每个客户", "哪个客户", "客户是谁", "客户名")


def _strip_comments_and_literals(sql: str) -> str:
    """去掉 /* */、-- 注释，并把字符串字面量替换为空串，避免误判。"""
    text = re.sub(r"/\*.*?\*/", " ", sql or "", flags=re.S)
    text = re.sub(r"--[^\n]*", " ", text)
    text = re.sub(r"'(?:''|\\.|[^'])*'", "''", text)
    return text


def _depths(text: str) -> list[int]:
    """每个下标处的括号深度（处理该字符之前）。"""
    depths: list[int] = []
    depth = 0
    for char in text:
        depths.append(depth)
        if char == "(":
            depth += 1
        elif char == ")":
            depth = max(depth - 1, 0)
    return depths


def _top_matches(text: str, pattern: re.Pattern[str], depths: list[int]) -> list[re.Match[str]]:
    return [match for match in pattern.finditer(text) if depths[match.start()] == 0]


def _split_top_level(text: str) -> list[str]:
    parts: list[str] = []
    current: list[str] = []
    depth = 0
    for char in text:
        if char == "(":
            depth += 1
        elif char == ")":
            depth = max(depth - 1, 0)
        if char == "," and depth == 0:
            parts.append("".join(current))
            current = []
        else:
            current.append(char)
    parts.append("".join(current))
    return [part.strip() for part in parts if part.strip()]


def _outer_select_body(sql: str) -> str:
    """外层 SELECT 的列表文本（不含 SELECT 关键字与 FROM 之后的内容）。"""
    text = _strip_comments_and_literals(sql)
    if not text.strip():
        return ""
    depths = _depths(text)
    selects = _top_matches(text, _SELECT_RE, depths)
    if not selects:
        return ""
    # WITH 查询：CTE 内部的 SELECT 处于括号中，主查询的 SELECT 是最后一个顶层 SELECT
    select_match = selects[-1] if text.lstrip().lower().startswith("with") else selects[0]
    end = len(text)
    for match in _top_matches(text, _FROM_RE, depths):
        if match.start() > select_match.start():
            end = match.start()
            break
    body = text[select_match.end():end]
    body = re.sub(r"(?is)^\s*(?:distinct|all)\s+", "", body)
    body = re.sub(r"(?is)^\s*top\s+\d+\s+", "", body)
    return body.strip()


def _group_by_body(sql: str) -> str:
    text = _strip_comments_and_literals(sql)
    if not text.strip():
        return ""
    depths = _depths(text)
    groups = _top_matches(text, _GROUP_BY_RE, depths)
    if not groups:
        return ""
    start = groups[0].end()
    end = len(text)
    for pattern in (_ORDER_BY_RE, _HAVING_RE, _LIMIT_RE):
        for match in _top_matches(text, pattern, depths):
            if match.start() >= start:
                end = min(end, match.start())
    return text[start:end].strip()


def normalize_order_by(sql: str) -> str:
    """外层 ORDER BY 的规范化文本：小写、压缩空白、显式 ASC 视同默认。

    用于修复前后对比——排序键、顺序或 ASC/DESC 任一变化都会得到不同文本。
    """
    text = _strip_comments_and_literals(sql)
    if not text.strip():
        return ""
    depths = _depths(text)
    orders = _top_matches(text, _ORDER_BY_RE, depths)
    if not orders:
        return ""
    start = orders[0].end()
    end = len(text)
    for match in _top_matches(text, _LIMIT_RE, depths):
        if match.start() >= start:
            end = min(end, match.start())
    clause = text[start:end].strip().rstrip(";").strip()
    parts: list[str] = []
    for item in _split_top_level(clause):
        item = re.sub(r"\s+", " ", item).strip().lower()
        item = re.sub(r"\s+asc$", "", item)
        parts.append(item)
    return ", ".join(parts)


def order_by_preserved(before_sql: str, after_sql: str) -> bool:
    """修复前后 ORDER BY 是否等价（排序键、顺序、ASC/DESC 均不变）。"""
    return normalize_order_by(before_sql) == normalize_order_by(after_sql)


def _strip_order_phrases(question: str) -> str:
    return _ORDER_PHRASE_RE.sub("", question or "")


_CURRENT_QUESTION_MARK = "当前问题："


def current_question(question: str) -> str:
    """取“当前轮问题”文本：多轮历史注入（含“当前问题：”）只保留最后一段。

    历史轮里的“客户姓名/名称”等词不应参与当前轮的输出列意图判断；
    无“当前问题：”标记时原样返回，单轮行为不变。
    """
    text = question or ""
    index = text.rfind(_CURRENT_QUESTION_MARK)
    if index < 0:
        return text
    return text[index + len(_CURRENT_QUESTION_MARK):].strip()


def _allowed_ids(display_question: str) -> set[str]:
    text = display_question.lower()
    allowed: set[str] = set()
    for words, ids in _ID_ALLOWANCES:
        if any(word.lower() in text for word in words):
            allowed |= ids
    return allowed


# ---------------------------------------------------------------------------
# 单项检查
# ---------------------------------------------------------------------------
def _check_select_star(items: list[str]) -> list[dict]:
    for item in items:
        # COUNT(*) / SUM(...) 内的星号不算，剥离聚合调用后再判断
        stripped = _AGG_CALL_RE.sub(" ", item).strip()
        if _STAR_ITEM_RE.match(stripped):
            return [{"type": "select_star", "detail": f"SELECT 列表出现 * 或别名.*：{item}"}]
    return []


def _bare_select_column(item: str) -> str | None:
    """若整条 SELECT 项就是 ``col`` / ``alias.col``（可带 AS 别名）则返回列名。

    任何函数调用、运算符或复合表达式都返回 ``None``：
    ``DATE_FORMAT(STR_TO_DATE(CAST(date_id AS CHAR), '%Y%m%d'), '%Y-%m')``
    内部虽有 ``date_id``，但不是外层 SELECT 的裸列，不参与输出 ID 判定。
    """
    text = _AS_ALIAS_RE.sub("", item.strip()).strip()
    match = _BARE_COLUMN_RE.match(text)
    if not match:
        # 隐式别名：``d.date_id 下单日期``；去掉末段别名后再判断前半段是否裸列
        head, separator, _alias = text.rpartition(" ")
        if not separator:
            return None
        match = _BARE_COLUMN_RE.match(head.strip())
    return match.group(1).lower() if match else None


def _check_extra_id(items: list[str], display_question: str) -> list[dict]:
    allowed = _allowed_ids(display_question)
    extra: list[str] = []
    for item in items:
        column = _bare_select_column(item)
        if column is None or not column.endswith("_id"):
            continue
        if column not in allowed and column not in extra:
            extra.append(column)
    if not extra:
        return []
    return [{
        "type": "extra_id",
        "detail": "SELECT 列表包含问题未要求展示的 ID 列：" + "、".join(extra),
    }]


def _check_missing_name(select_text: str, question: str) -> list[dict]:
    if not any(word in question for word in _NAME_INTENTS):
        return []
    if _NAME_TOKEN_RE.search(select_text):
        return []
    return [{
        "type": "missing_name",
        "detail": "问题要求姓名/名称类结果，但 SELECT 缺少名称类列（如 *_name / category / brand / province）",
    }]


def _check_missing_measure(select_text: str, question: str) -> list[dict]:
    if not _MEASURE_RE.search(question):
        return []
    if any(word in question for word in _MEASURE_FILTER_WORDS):
        return []
    if _AGG_CALL_RE.search(select_text) or _RAW_MEASURE_RE.search(select_text):
        return []
    return [{
        "type": "missing_measure",
        "detail": "问题要求金额/数量/次数等度量，但 SELECT 既无聚合函数也无原始度量列",
    }]


def _check_group_granularity(group_by_text: str, question: str) -> list[dict]:
    if not group_by_text:
        return []
    group_by = group_by_text.lower()
    violations: list[dict] = []
    if "大区" in question and "省份" not in question and re.search(r"(?i)\bregion_id\b", group_by):
        violations.append({
            "type": "group_granularity",
            "detail": "问大区（非省份）时 GROUP BY 含 region_id，会按大区 ID 细分粒度",
        })
    if ("品类" in question or "品牌" in question) and re.search(r"(?i)\bproduct_id\b", group_by):
        violations.append({
            "type": "group_granularity",
            "detail": "问品类/品牌时 GROUP BY 含 product_id，会按商品 ID 细分粒度",
        })
    if (("会员等级" in question or "性别" in question)
            and not any(word in question for word in _CUSTOMER_ENTITY_WORDS)
            and re.search(r"(?i)\bcustomer_id\b", group_by)):
        violations.append({
            "type": "group_granularity",
            "detail": "问会员等级/性别时 GROUP BY 含 customer_id，会按客户 ID 细分粒度",
        })
    return violations


# ---------------------------------------------------------------------------
# 对外接口
# ---------------------------------------------------------------------------
def check_sql(question: str, sql: str) -> list[dict]:
    """返回违规项列表（每项含 ``type`` 与 ``detail``）；无违规返回空列表。"""
    if not sql or not sql.strip():
        return []
    items = _split_top_level(_outer_select_body(sql))
    if not items:
        return []
    select_text = ", ".join(items)
    intent_question = current_question(question)
    display_question = _strip_order_phrases(intent_question)
    group_by_text = _group_by_body(sql)

    violations: list[dict] = []
    violations.extend(_check_select_star(items))
    violations.extend(_check_extra_id(items, display_question))
    violations.extend(_check_missing_name(select_text, display_question))
    violations.extend(_check_missing_measure(select_text, display_question))
    violations.extend(_check_group_granularity(group_by_text, intent_question))
    return violations


def format_violations(violations: list[dict]) -> list[str]:
    """把违规项转为 ``type: detail`` 文本，便于写入 state / 日志 / 报告。"""
    return [f"{item.get('type')}: {item.get('detail')}" for item in violations or []]
