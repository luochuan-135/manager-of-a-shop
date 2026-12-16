"""C5 dev 行为层评测 runner（C5-2）。

只读 C5 dev；C5 holdout30 / all 必须显式 `--allow-holdout`。本阶段只跑 C5 dev60。
复用 `run_eval_C.py` 的 graph 执行方式、等价口径与指标工具；行为层字段直接取自
`DataAgentState`（behavior/message/clarify_question/default_assumption/value_probe/
intercept_reason）。

用法（在 data-agent 目录下）：
    .venv\\Scripts\\python.exe eval\\run_eval_C5.py --split C5_dev --tag c5_dev --es-url http://localhost:9200
    .venv\\Scripts\\python.exe eval\\run_eval_C5.py --split C5_dev --ids C5B033,C5B016 --tag smoke
    .venv\\Scripts\\python.exe eval\\run_eval_C5.py --split C5_holdout30 --allow-holdout --tag c5_holdout

口径：
- 严格 EA  : eval.c_schema.equivalent_rows(gold, pred, False)
- 语义 EA  : eval.c_schema.equivalent_rows(gold, pred, case.date_format_equivalence)
- EA 参与 : 单轮 expected in answer/default/regression；多轮仅 answer 轮
- 行为符合 : 见 `_behavior_ok`
- 多轮     : 历史注入（对话历史 + 当前问题），不是 session/checkpointer
- 配置     : 直接读 conf/app_config.yaml，无 CLI 覆盖；ES 地址仅运行时注入（由 ES_URL/ES_HOST/ES_PORT 或 conf/app_config.yaml 决定，当前 9200）

输出：
    eval/reports/{tag}_{YYYYmmdd_HHMMSS}.json
    eval/reports/{tag}_{YYYYmmdd_HHMMSS}.md
    eval/reports/C5_dev报告.md（仅完整 C5_dev 运行时写入；当前项目根内）
"""

from __future__ import annotations

import argparse
import asyncio
import json
import re
import sys
import time
import traceback
from collections import Counter, defaultdict
from datetime import datetime
from pathlib import Path
from typing import Any

HERE = Path(__file__).resolve().parent
PROJECT_ROOT = HERE.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from elasticsearch import AsyncElasticsearch  # noqa: E402

from app.agent.context import DataAgentContext  # noqa: E402
from app.agent.graph import graph  # noqa: E402
from app.agent.state import DataAgentState  # noqa: E402
from app.clients.embedding_client import embedding_client_manager  # noqa: E402
from app.clients.mysql_client import dw_client_manager, meta_client_manager  # noqa: E402
from app.clients.qdrant_client import qdrant_client_manager  # noqa: E402
from app.config.app_config import app_config  # noqa: E402
from app.core.context import request_id_ctx_var  # noqa: E402
from app.repositories.es.value_es_repository import ValueESRepository  # noqa: E402
from app.repositories.mysql.dw_mysql_repository import DWMySQLRepository  # noqa: E402
from app.repositories.mysql.meta_mysql_repository import MetaMySQLRepository  # noqa: E402
from app.repositories.qdrant.column_repository_qdrant import ColumnQdrantRepository  # noqa: E402
from app.repositories.qdrant.metric_repository_qdrant import MetricQdrantRepository  # noqa: E402

from eval.es_config import default_es_url  # noqa: E402

import eval.run_eval as run_eval_module  # noqa: E402
from eval.run_eval import (  # noqa: E402
    TokenUsageCallback,
    _execute_sql,
    _fmt,
    _load_dataset,
    _md_cell,
    _mean,
    _parse_stream_item,
    _percentile,
    _resolve_path,
    _sha256,
    _version_of,
)
from eval.run_eval_C import (  # noqa: E402
    _rows_summary,
    _safe_equivalent,
    _state_view,
    _unknown_refs,
)
from eval.metrics_util import (  # noqa: E402
    context_column_count,
    context_table_precision,
    count_tokens,
    precision_at_k,
    result_col_count,
    schema_text_of,
)
from eval.stats_util import (  # noqa: E402
    WILSON_METHOD_NOTE,
    wilson_from_flags,
)
from eval.version_meta import (  # noqa: E402
    compute_code_hash,
    compute_config_hash,
    crawler_manifest_info,
)

# 仅评测侧注册 behavior_router 类别（不修改 app/）；用于单列其 token/调用次数。
run_eval_module.PROMPT_SIGNATURES = (
    ("behavior_router", ("行为路由器",)),
) + tuple(run_eval_module.PROMPT_SIGNATURES)
run_eval_module.CATEGORIES = ("behavior_router",) + tuple(run_eval_module.CATEGORIES)

DEFAULT_DATASET = "eval/dataset/nl2sql_C5.jsonl"
DEFAULT_SPLIT_FILE = "eval/split_C5_dev_holdout.json"
DEFAULT_OUT_DIR = "eval/reports"
DEFAULT_TAG = "c5_dev"
DEFAULT_ES_URL = default_es_url()  # A08-008: ES_URL/ES_HOST/ES_PORT → conf/app_config.yaml (当前 9200)

SPLIT_KEYS = {"C5_dev": "dev", "C5_holdout30": "holdout", "C5_v2_holdout": "holdout", "all": None}
HOLDOUT_SPLITS = ("C5_holdout30", "C5_v2_holdout", "all")
DEFAULT_VERSION_LOCK = "eval/C5_VERSION_LOCK.json"

ANSWER_LIKE = ("answer", "default", "regression")
BEHAVIOR_ENUM = ("answer", "default", "clarify", "no_data", "non_sql")

SCHEMA_TOKEN_NOTE = "Schema Token 为 cl100k_base 代理口径，非 DeepSeek 计费 token，仅用于同数据集内的相对比较"
HISTORY_NOTE = ("多轮题使用“对话历史注入”模拟会话：Turn2+ 的 query 由历史轮 user/行为文本/SQL/结果摘要拼成，"
                "不是真正的 LangGraph 会话状态；本轮未实现 session/checkpointer")
GATE_NOTE = ("C5 流程门禁不是行为达标门槛：C5-2 只提供 dev60 行为观测与分项，"
             "行为达标（四类分项 ≥0.7、执行错误 0、误拦截 ≤0.05 等）在 D 部署门禁定义")
C4_REF_NOTE = ("C4 holdout40 只作历史参考，不用于调参：其 clarify 0/9、no_data 0/10、default 0/5 "
               "是 C5-1 行为层的缺口来源；本轮 C5 dev 数值不得与之直接相减解释为优化收益")

C5_FAILURE_PRIORITY = (
    "syntax_error",
    "execution_error",
    "schema_linking",
    "guard_false_positive",
    "value_recall_noise",
    "ambiguity_clarification",
    "no_data_handling",
    "non_sql_intercept",
    "false_intercept",
    "default_assumption_missing",
    "default_caliber",
    "behavior_mismatch",
    "multi_turn_context",
    "output_column",
    "grouping_granularity",
    "date_format",
    "time_range",
    "limit_scope",
    "row_count",
    "ordering",
    "value_mismatch",
    "sql_semantics",
    "tie_breaker",
)

_SYNTAX_RE = re.compile(r"syntax|语法", re.I)
_SCHEMA_ERROR_RE = re.compile(
    r"unknown column|unknown table|unknown database|doesn't exist|does not exist|"
    r"no such column|no such table|字段不存在|列不存在|表不存在",
    re.I,
)
_CONNECTION_RE = re.compile(r"connect|connection|timeout|timed out|operationalerror|接口|服务", re.I)
_TABLE_REF_RE = re.compile(r"(?i)\b(?:from|join)\s+([a-zA-Z_`][\w`\.]*)")
_CTE_RE = re.compile(r"(?i)(?:\bwith|,)\s*([a-zA-Z_]\w*)\s+as\s+\(")
_GUARD_FALSE_POSITIVE_RE = re.compile(
    r"(?is)(?:DATE_FORMAT|CAST|STR_TO_DATE)\s*\([^)]*\bdate_id\b")
_LIMIT_RE = re.compile(r"(?is)\blimit\s+(\d+)\b")
_TOP_RE = re.compile(r"(?is)\btop\s+(\d+)\b")
_ORDER_BY_RE = re.compile(r"(?is)\border\s+by\s+(.+?)(?=\blimit\b|\boffset\b|$)")
_DATE_TOKEN_RE = re.compile(
    r"\b(?:19|20)\d{2}-\d{1,2}-\d{1,2}\b|\b(?:19|20)\d{6}\b|\b(?:19|20)\d{2}年(?:\d{1,2}月)?"
)
_YEAR_EQ_RE = re.compile(r"(?is)\byear\s*\([^)]*\)\s*=\s*(\d{4})")


# ---------------------------------------------------------------------------
# 单轮执行
# ---------------------------------------------------------------------------
def _build_stage_ms(stage_events: list[tuple[str, float]], end_ts: float) -> tuple[dict[str, float], list[str]]:
    stage_ms: dict[str, float] = {}
    stage_order: list[str] = []
    seen: Counter = Counter()
    for idx, (label, ts) in enumerate(stage_events):
        seen[label] += 1
        key = label if seen[label] == 1 else f"{label}#{seen[label]}"
        stage_order.append(key)
        next_ts = stage_events[idx + 1][1] if idx + 1 < len(stage_events) else end_ts
        stage_ms[key] = round((next_ts - ts) * 1000, 1)
    return stage_ms, stage_order


async def _run_graph_turn(query: str, context: DataAgentContext, handler: TokenUsageCallback,
                          timeout: float) -> dict[str, Any]:
    """执行单轮 query，返回 state/custom message/result rows/stage/耗时/错误。"""
    stage_events: list[tuple[str, float]] = []
    messages: list[str] = []
    last_state: dict[str, Any] = {}
    result_rows: list[dict] | None = None
    graph_error: str | None = None

    started = time.perf_counter()
    try:
        async def _consume() -> None:
            nonlocal last_state, result_rows
            async for item in graph.astream(
                    input=DataAgentState(query=query),
                    context=context,
                    stream_mode=["custom", "values"],
                    config={"callbacks": [handler], "recursion_limit": 30},
            ):
                mode, payload = _parse_stream_item(item)
                if mode == "custom":
                    if isinstance(payload, dict):
                        if "stage" in payload:
                            stage_events.append((str(payload["stage"]), time.perf_counter()))
                        if payload.get("message") is not None:
                            messages.append(str(payload["message"]))
                        if "result" in payload:
                            result_rows = payload["result"]
                elif mode == "values":
                    last_state = payload if isinstance(payload, dict) else {}

        await asyncio.wait_for(_consume(), timeout)
    except asyncio.TimeoutError:
        graph_error = f"TimeoutError: 单轮执行超过 {timeout}s"
    except Exception as exc:  # noqa: BLE001
        graph_error = f"{type(exc).__name__}: {exc}"

    end_ts = time.perf_counter()
    latency_ms = round((end_ts - started) * 1000, 1)
    stage_ms, stage_order = _build_stage_ms(stage_events, end_ts)

    if isinstance(last_state, dict):
        for key in ("message", "no_data"):
            if last_state.get(key) is not None:
                messages.append(str(last_state[key]))

    return {
        "latency_ms": latency_ms,
        "stage_ms": stage_ms,
        "stage_order": stage_order,
        "state": last_state or {},
        "result_rows": result_rows,
        "graph_error": graph_error,
        "messages": messages,
    }


# ---------------------------------------------------------------------------
# 行为判定
# ---------------------------------------------------------------------------
def _behavior_ok(*, expected: str, actual: str, message: str, sql: str, default_assumption: str,
                 strict_ea: bool | None, graph_error: str | None) -> bool:
    if expected in ANSWER_LIKE:
        if expected == "default":
            return (actual == "default" and bool((default_assumption or "").strip())
                    and strict_ea is True and graph_error is None)
        return actual == "answer" and strict_ea is True and graph_error is None
    if expected in ("clarify", "no_data", "non_sql"):
        return actual == expected and bool((message or "").strip()) and not (sql or "").strip()
    return False


def _guard_types(violations: list[str]) -> set[str]:
    return {str(item).split(":", 1)[0].strip() for item in violations or []}


def _has_guard_false_positive(sql: str, violations: list[str]) -> bool:
    if "extra_id" not in _guard_types(violations):
        return False
    return bool(_GUARD_FALSE_POSITIVE_RE.search(sql or ""))


def _table_refs(sql: str) -> tuple[set[str], set[str]]:
    text = sql or ""
    ctes = {name.lower() for name in _CTE_RE.findall(text)}
    refs: set[str] = set()
    for raw in _TABLE_REF_RE.findall(text):
        name = raw.strip().strip("`").split(".")[-1].strip("`").lower()
        if not name or name in ("select", "lateral") or name.startswith("("):
            continue
        if name in ctes:
            continue
        refs.add(name)
    return refs, ctes


# ---------------------------------------------------------------------------
# Failure Type（c_schema 枚举 + 行为失败类型 + T14 细分）
# ---------------------------------------------------------------------------
def _normalize_date_token(token: str) -> str:
    text = token.strip()
    if len(text) == 8 and text.isdigit():
        return f"{text[:4]}-{text[4:6]}-{text[6:8]}"
    match = re.fullmatch(r"(\d{4})[-/](\d{1,2})[-/](\d{1,2})", text)
    if match:
        return f"{match.group(1)}-{int(match.group(2)):02d}-{int(match.group(3)):02d}"
    match = re.fullmatch(r"(\d{4})年(?:(\d{1,2})月)?", text)
    if match:
        if match.group(2):
            return f"{match.group(1)}-{int(match.group(2)):02d}"
        return match.group(1)
    return text


def _time_tokens_of(sql: str | None) -> set[str]:
    text = sql or ""
    tokens = {_normalize_date_token(match.group(0)) for match in _DATE_TOKEN_RE.finditer(text)}
    tokens.update(_YEAR_EQ_RE.findall(text))
    return tokens


def _limit_of(sql: str | None) -> int | None:
    text = sql or ""
    match = _LIMIT_RE.search(text) or _TOP_RE.search(text)
    return int(match.group(1)) if match else None


def _order_by_of(sql: str | None) -> str:
    match = _ORDER_BY_RE.search(sql or "")
    if not match:
        return ""
    return re.sub(r"\s+", " ", match.group(1)).strip().lower()


def _diff_hints(
        *,
        predicted_sql: str | None,
        gold_sql: str | None,
        gold_row_count: int | None,
        predicted_row_count: int | None,
        gold_col_count: int | None,
        predicted_col_count: int | None,
) -> list[str]:
    hints: list[str] = []
    if (gold_row_count is not None and predicted_row_count is not None
            and gold_row_count != predicted_row_count):
        hints.append(f"行数 pred={predicted_row_count} != gold={gold_row_count}")
    if (gold_col_count is not None and predicted_col_count is not None
            and gold_col_count != predicted_col_count):
        hints.append(f"列数 pred={predicted_col_count} != gold={gold_col_count}")
    pred_limit, gold_limit = _limit_of(predicted_sql), _limit_of(gold_sql)
    if pred_limit != gold_limit:
        hints.append(f"LIMIT pred={pred_limit}/gold={gold_limit}")
    pred_time, gold_time = _time_tokens_of(predicted_sql), _time_tokens_of(gold_sql)
    if pred_time != gold_time:
        hints.append(f"时间条件 pred={sorted(pred_time) or '-'}/gold={sorted(gold_time) or '-'}")
    pred_order, gold_order = _order_by_of(predicted_sql), _order_by_of(gold_sql)
    if pred_order != gold_order and (pred_order or gold_order):
        hints.append("ORDER BY 不同")
    if not hints:
        hints.append("结果值不一致")
    return hints


def classify_turn_failure_c5(
        *,
        expected_behavior: str,
        actual_behavior: str,
        behavior_ok: bool,
        strict_ea: bool | None,
        semantic_ea: bool | None,
        date_format_equivalence: bool,
        predicted_sql: str,
        validation_error: str | None,
        graph_error: str | None,
        predicted_exec_error: str | None,
        gold_col_count: int | None,
        predicted_col_count: int | None,
        guard_violations: list[str],
        guard_false_positive: bool,
        context_tables: list[str],
        case_type: str,
        turn_index: int,
        message: str,
        default_assumption: str,
        gold_sql: str | None = None,
        gold_row_count: int | None = None,
        predicted_row_count: int | None = None,
) -> tuple[str, str]:
    candidates: dict[str, str] = {}

    def add(failure_type: str, reason: str) -> None:
        candidates.setdefault(failure_type, reason)

    if graph_error:
        if _SCHEMA_ERROR_RE.search(graph_error):
            add("schema_linking", f"graph_error: {graph_error}")
        elif _SYNTAX_RE.search(graph_error):
            add("syntax_error", f"graph_error: {graph_error}")
        else:
            add("execution_error", f"graph_error: {graph_error}")
    if validation_error:
        if _SCHEMA_ERROR_RE.search(validation_error):
            add("schema_linking", f"validation_error: {validation_error}")
        elif _SYNTAX_RE.search(validation_error):
            add("syntax_error", f"validation_error: {validation_error}")
        elif _CONNECTION_RE.search(validation_error):
            add("execution_error", f"validation_error: {validation_error}")
        else:
            add("syntax_error", f"validation_error（未通过 SQL 校验）: {validation_error}")
    if predicted_exec_error:
        if _SCHEMA_ERROR_RE.search(predicted_exec_error):
            add("schema_linking", f"predicted_exec_error: {predicted_exec_error}")
        else:
            add("execution_error", f"predicted_exec_error: {predicted_exec_error}")

    if strict_ea is False and guard_false_positive and not (
            date_format_equivalence and semantic_ea is True):
        add("guard_false_positive", "extra_id 误报：date_id 位于 DATE_FORMAT/CAST/STR_TO_DATE 内")

    if not behavior_ok:
        if expected_behavior == "clarify":
            add("ambiguity_clarification",
                f"该澄清但实际 behavior={actual_behavior}，message={'有' if message else '无'}")
        elif expected_behavior == "no_data":
            add("no_data_handling",
                f"该说明无数据但实际 behavior={actual_behavior}，message={'有' if message else '无'}")
        elif expected_behavior == "non_sql":
            add("non_sql_intercept",
                f"该拦截但实际 behavior={actual_behavior}，sql={'有' if predicted_sql else '无'}")
        elif expected_behavior in ("answer", "regression") and actual_behavior == "clarify":
            add("ambiguity_clarification", "不该澄清却澄清（over-clarification）")
        elif expected_behavior in ("answer", "regression") and actual_behavior == "non_sql":
            add("false_intercept", "正常查询被 non_sql 拦截（false intercept）")
        elif expected_behavior == "default":
            if actual_behavior != "default":
                add("behavior_mismatch", f"期望 default，实际 behavior={actual_behavior}")
            elif not (default_assumption or "").strip():
                add("default_assumption_missing", "behavior=default 但 default_assumption 为空")
            else:
                hints = _diff_hints(
                    predicted_sql=predicted_sql,
                    gold_sql=gold_sql,
                    gold_row_count=gold_row_count,
                    predicted_row_count=predicted_row_count,
                    gold_col_count=gold_col_count,
                    predicted_col_count=predicted_col_count,
                )
                add("default_caliber",
                    "behavior=default 且假设非空，但严格 EA 未通过（默认口径执行结果差异："
                    f"{'；'.join(hints)}）")
        elif expected_behavior in ("answer", "regression") and actual_behavior not in ("answer",):
            add("behavior_mismatch", f"期望 answer，实际 behavior={actual_behavior}")

    if strict_ea is False:
        if date_format_equivalence and semantic_ea is True:
            add("date_format", "严格 EA=0，语义 EA=1（日期/月份表示差异）")
        if (gold_col_count is not None and predicted_col_count is not None
                and gold_col_count != predicted_col_count):
            add("output_column", f"列数不等：pred={predicted_col_count}, gold={gold_col_count}")
        if "group_granularity" in _guard_types(guard_violations):
            add("grouping_granularity", "输出列守卫触发 group_granularity")
        if case_type == "multi_turn" and turn_index >= 2:
            add("multi_turn_context", "多轮后续轮结果不一致（历史注入无法替代真实会话状态）")
        unknown = _unknown_refs(predicted_sql, context_tables)
        if unknown:
            add("schema_linking", f"SQL 引用未进入上下文的表：{', '.join(unknown)}")
        pred_time, gold_time = _time_tokens_of(predicted_sql), _time_tokens_of(gold_sql)
        if pred_time != gold_time:
            add("time_range",
                f"时间条件不一致：pred={sorted(pred_time) or '-'}, gold={sorted(gold_time) or '-'}")
        pred_limit, gold_limit = _limit_of(predicted_sql), _limit_of(gold_sql)
        if pred_limit != gold_limit:
            add("limit_scope", f"LIMIT 不一致：pred={pred_limit}, gold={gold_limit}")
        if (gold_row_count is not None and predicted_row_count is not None
                and gold_row_count != predicted_row_count):
            add("row_count", f"结果行数不一致：pred={predicted_row_count}, gold={gold_row_count}")
        pred_order, gold_order = _order_by_of(predicted_sql), _order_by_of(gold_sql)
        if (pred_order != gold_order and (pred_order or gold_order)
                and (gold_row_count is None or predicted_row_count is None
                     or gold_row_count == predicted_row_count)):
            add("ordering",
                f"ORDER BY 不一致：pred={pred_order or '-'}, gold={gold_order or '-'}")
        if (gold_row_count is not None and predicted_row_count is not None
                and gold_row_count == predicted_row_count
                and gold_col_count is not None and predicted_col_count is not None
                and gold_col_count == predicted_col_count):
            add("value_mismatch", "行数/列数一致但结果值不一致")
        add("sql_semantics", "结果不一致且未命中更细规则（SQL 语义/口径差异）")

    for failure_type in C5_FAILURE_PRIORITY:
        if failure_type in candidates:
            return failure_type, candidates[failure_type]
    return "success", ""


# ---------------------------------------------------------------------------
# 单轮/单题执行
# ---------------------------------------------------------------------------
def _turns_of(case: dict[str, Any]) -> list[dict[str, Any]]:
    turns = case.get("turns")
    if turns:
        return list(turns)
    return [{
        "user": case["question"],
        "expected_behavior": case.get("expected_behavior") or "answer",
        "gold_sql": case.get("gold_sql"),
        "gold_tables": case.get("gold_tables") or [],
        "result_snapshot": case.get("result_snapshot") or [],
        "clarification_hint": case.get("clarification_hint"),
        "no_data_reason": case.get("no_data_reason"),
        "default_assumption": case.get("default_assumption"),
    }]


def _history_query(previous_turns: list[dict[str, Any]], current_user: str) -> str:
    lines = ["对话历史："]
    for previous in previous_turns:
        lines.append(f"用户：{previous['user']}")
        sql = previous.get("sql") or ""
        if sql:
            text = f"助手：SQL：{sql}；{_rows_summary(previous.get('predicted_rows'))}"
            if previous.get("predicted_exec_error"):
                text += f"；执行错误：{previous['predicted_exec_error']}"
            if previous.get("graph_error"):
                text += f"；图执行错误：{previous['graph_error']}"
        elif previous.get("message"):
            text = f"助手：{previous['message']}"
        elif previous.get("graph_error"):
            text = f"助手：错误：{previous['graph_error']}"
        else:
            text = "助手：（未生成 SQL）"
        lines.append(text)
    lines.append(f"当前问题：{current_user}")
    return "\n".join(lines)


async def _run_turn(case: dict[str, Any], turn: dict[str, Any], turn_index: int,
                    query: str, repos: dict[str, Any], timeout: float) -> dict[str, Any]:
    handler = TokenUsageCallback()
    try:
        async with (meta_client_manager.session_factory() as meta_session,
                    dw_client_manager.session_factory() as dw_session):
            context = DataAgentContext(
                metric_qdrant_repository=repos["metric_qdrant_repository"],
                column_qdrant_repository=repos["column_qdrant_repository"],
                value_es_repository=repos["value_es_repository"],
                embedding_client=repos["embedding_client"],
                meta_mysql_repository=MetaMySQLRepository(meta_session),
                dw_mysql_repository=DWMySQLRepository(dw_session),
            )
            observed = await _run_graph_turn(query, context, handler, timeout)
    except Exception as exc:  # noqa: BLE001
        observed = {
            "latency_ms": None,
            "stage_ms": {},
            "stage_order": [],
            "state": {},
            "result_rows": None,
            "graph_error": f"{type(exc).__name__}: {exc}",
            "messages": [],
        }

    tokens = handler.snapshot()
    state = observed["state"] or {}
    views = _state_view(state)

    actual_behavior = str(state.get("behavior") or "").strip()
    if not actual_behavior:
        actual_behavior = "error" if observed["graph_error"] else "answer"
    message = str(state.get("message") or "").strip()
    if not message and observed.get("messages"):
        message = observed["messages"][-1]
    clarify_question = state.get("clarify_question")
    default_assumption = str(state.get("default_assumption") or "").strip()
    value_probe = state.get("value_probe")
    intercept_reason = state.get("intercept_reason")
    behavior_raw = state.get("behavior_raw") or {}

    predicted_sql = views["predicted_sql"]
    validation_error = views["validation_error"]
    graph_error = observed["graph_error"]
    stage_order = observed["stage_order"]
    executed_sql = any(stage == "执行SQL语句" for stage in stage_order)

    expected_behavior = turn.get("expected_behavior") or case.get("expected_behavior") or "answer"
    date_format_equivalence = bool(case.get("date_format_equivalence"))

    predicted_rows, predicted_exec_error = (None, None)
    if predicted_sql and expected_behavior in ANSWER_LIKE:
        predicted_rows, predicted_exec_error = await _execute_sql(predicted_sql)

    gold_rows, gold_exec_error = (None, None)
    if turn.get("gold_sql"):
        gold_rows, gold_exec_error = await _execute_sql(turn["gold_sql"])

    strict_ea: bool | None = None
    semantic_ea: bool | None = None
    if expected_behavior in ANSWER_LIKE and turn.get("gold_sql"):
        if gold_rows is None:
            strict_ea = None
            semantic_ea = None
        elif predicted_rows is None:
            strict_ea = False
            semantic_ea = False
        else:
            strict_ea = _safe_equivalent(gold_rows, predicted_rows, False)
            semantic_ea = _safe_equivalent(gold_rows, predicted_rows, date_format_equivalence)

    behavior_ok = _behavior_ok(
        expected=expected_behavior,
        actual=actual_behavior,
        message=message,
        sql=predicted_sql,
        default_assumption=default_assumption,
        strict_ea=strict_ea,
        graph_error=graph_error,
    )

    guard_violations = views["guard_violations"]
    guard_false_positive = _has_guard_false_positive(predicted_sql, guard_violations)
    gold_col_count = result_col_count(gold_rows)
    predicted_col_count = result_col_count(predicted_rows)

    failure_type, failure_reason = classify_turn_failure_c5(
        expected_behavior=expected_behavior,
        actual_behavior=actual_behavior,
        behavior_ok=behavior_ok,
        strict_ea=strict_ea,
        semantic_ea=semantic_ea,
        date_format_equivalence=date_format_equivalence,
        predicted_sql=predicted_sql,
        validation_error=validation_error,
        graph_error=graph_error,
        predicted_exec_error=predicted_exec_error,
        gold_col_count=gold_col_count,
        predicted_col_count=predicted_col_count,
        guard_violations=guard_violations,
        guard_false_positive=guard_false_positive,
        context_tables=views["context_tables"],
        case_type=case.get("case_type") or "standard",
        turn_index=turn_index,
        message=message,
        default_assumption=default_assumption,
        gold_sql=turn.get("gold_sql"),
        gold_row_count=len(gold_rows) if gold_rows is not None else None,
        predicted_row_count=len(predicted_rows) if predicted_rows is not None else None,
    )

    forbidden_execution = expected_behavior in ("clarify", "no_data", "non_sql") and executed_sql

    return {
        "case_id": case["id"],
        "turn_index": turn_index,
        "user": turn.get("user"),
        "query_sent": query,
        "history_injected": turn_index >= 2,
        "expected_behavior": expected_behavior,
        "behavior": actual_behavior,
        "behavior_source": (behavior_raw.get("source") if isinstance(behavior_raw, dict) else None),
        "non_sql_kind": (
            ((behavior_raw.get("result") or {}) if isinstance(behavior_raw, dict) else {})
            .get("non_sql_kind")
        ),
        "message": message,
        "clarify_question": clarify_question,
        "default_assumption": default_assumption,
        "value_probe": value_probe,
        "intercept_reason": intercept_reason,
        "behavior_ok": behavior_ok,
        "strict_ea": strict_ea,
        "semantic_ea": semantic_ea,
        "date_format_only": strict_ea is False and semantic_ea is True,
        "sql": predicted_sql,
        "validation_error": validation_error,
        "graph_error": graph_error,
        "executed_sql": executed_sql,
        "forbidden_execution": forbidden_execution,
        "predicted_exec_error": predicted_exec_error,
        "gold_exec_error": gold_exec_error,
        "predicted_rows": predicted_rows,
        "gold_rows": gold_rows,
        "predicted_row_count": len(predicted_rows) if predicted_rows is not None else None,
        "gold_row_count": len(gold_rows) if gold_rows is not None else None,
        "gold_col_count": gold_col_count,
        "predicted_col_count": predicted_col_count,
        "failure_type": failure_type,
        "failure_reason": failure_reason,
        "clarification_hint": turn.get("clarification_hint"),
        "no_data_reason": turn.get("no_data_reason"),
        "gold_tables": turn.get("gold_tables") or [],
        "retrieved_tables": views["retrieved_tables"],
        "context_tables": views["context_tables"],
        "schema_chars": views["schema_chars"],
        "schema_token": views["schema_token"],
        "context_column_count": views["context_column_count"],
        "guard_violations": guard_violations,
        "guard_repaired": views["guard_repaired"],
        "guard_remaining": views["guard_remaining"],
        "guard_repair_rejected": views["guard_repair_rejected"],
        "guard_false_positive": guard_false_positive,
        "stage_order": stage_order,
        "latency_ms": observed["latency_ms"],
        "stage_ms": observed["stage_ms"],
        "tokens": tokens,
    }


def _merge_tokens(turn_tokens: list[dict[str, Any]]) -> dict[str, Any]:
    merged: dict[str, Any] = {
        "input_tokens": 0, "output_tokens": 0, "total_tokens": 0, "llm_calls": 0,
        "by_category": {},
    }
    for snapshot in turn_tokens:
        for key in ("input_tokens", "output_tokens", "total_tokens", "llm_calls"):
            merged[key] += int(snapshot.get(key) or 0)
        for category, stats in (snapshot.get("by_category") or {}).items():
            bucket = merged["by_category"].setdefault(
                category, {"calls": 0, "input_tokens": 0, "output_tokens": 0, "total_tokens": 0})
            for field in bucket:
                bucket[field] += int(stats.get(field) or 0)
    return merged


async def run_case(case: dict[str, Any], repos: dict[str, Any], timeout: float) -> dict[str, Any]:
    wall_started = time.perf_counter()
    turns = _turns_of(case)
    turn_results: list[dict[str, Any]] = []

    for turn_index, turn in enumerate(turns, start=1):
        if turn_index == 1:
            query = turn["user"]
        else:
            query = _history_query(turn_results, turn["user"])
        print(f"      turn {turn_index}/{len(turns)}", flush=True)
        result = await _run_turn(case, turn, turn_index, query, repos, timeout)
        turn_results.append(result)
        print(
            f"        behavior={result['behavior']} expected={result['expected_behavior']} "
            f"ok={_fmt(result['behavior_ok'])} ea={_fmt(result['strict_ea'])} "
            f"sql={'Y' if result['sql'] else 'N'} exec={'Y' if result['executed_sql'] else 'N'} "
            f"failure={result['failure_type']} latency={_fmt(result['latency_ms'], 1)}ms",
            flush=True,
        )

    final = turn_results[-1]
    failed_turns = [item for item in turn_results if item["failure_type"] != "success"]
    if final["failure_type"] != "success":
        case_failure_type = final["failure_type"]
        case_failure_reason = final["failure_reason"]
        failure_turn = final["turn_index"]
    elif failed_turns:
        first_failed = failed_turns[0]
        case_failure_type = first_failed["failure_type"]
        case_failure_reason = first_failed["failure_reason"]
        failure_turn = first_failed["turn_index"]
    else:
        case_failure_type = "success"
        case_failure_reason = ""
        failure_turn = None

    guard_violations = [v for item in turn_results for v in (item.get("guard_violations") or [])]
    case_tokens = _merge_tokens([item.get("tokens") or {} for item in turn_results])
    turn_latencies = [item["latency_ms"] for item in turn_results if item.get("latency_ms") is not None]
    wall_ms = round((time.perf_counter() - wall_started) * 1000, 1)

    gold_tables = final.get("gold_tables") or case.get("gold_tables") or []
    return {
        "id": case["id"],
        "case_type": case.get("case_type") or "standard",
        "category": case.get("category"),
        "question": case["question"],
        "expected_behavior": case.get("expected_behavior") or final["expected_behavior"],
        "final_turn_expected_behavior": final["expected_behavior"],
        "date_format_equivalence": bool(case.get("date_format_equivalence")),
        "failure_type_gold": case.get("failure_type_gold"),
        "regression_only": bool(case.get("regression_only")),
        "gold_tables": gold_tables,
        "turns_total": len(turns),
        "turns": turn_results,
        "turn1_behavior_ok": turn_results[0]["behavior_ok"],
        "turn1_expected_behavior": turn_results[0]["expected_behavior"],
        "turn1_behavior": turn_results[0]["behavior"],
        "turn1_strict_ea": turn_results[0]["strict_ea"],
        "final_behavior_ok": final["behavior_ok"],
        "all_turns_behavior_ok": all(item["behavior_ok"] for item in turn_results),
        "behavior_ok": final["behavior_ok"],
        "strict_ea": final["strict_ea"],
        "semantic_ea": final["semantic_ea"],
        "date_format_only": final["strict_ea"] is False and final["semantic_ea"] is True,
        "final_behavior": final["behavior"],
        "final_predicted_sql": final["sql"],
        "final_message": final["message"],
        "final_validation_error": final["validation_error"],
        "final_graph_error": final["graph_error"],
        "final_predicted_exec_error": final["predicted_exec_error"],
        "predicted_rows": final.get("predicted_rows"),
        "gold_rows": final.get("gold_rows"),
        "retrieved_tables": final["retrieved_tables"],
        "context_tables": final["context_tables"],
        "precision_at_k": precision_at_k(gold_tables, final["retrieved_tables"]),
        "context_table_precision": context_table_precision(gold_tables, final["context_tables"]),
        "schema_chars": final["schema_chars"],
        "schema_token": final["schema_token"],
        "context_column_count": final["context_column_count"],
        "guard_violations": guard_violations,
        "guard_false_positive": any(item.get("guard_false_positive") for item in turn_results),
        "executed_sql": any(item["executed_sql"] for item in turn_results),
        "forbidden_execution_turns": [
            item["turn_index"] for item in turn_results if item.get("forbidden_execution")
        ],
        "any_graph_error": any(item.get("graph_error") for item in turn_results),
        "any_validation_error": any(item.get("validation_error") for item in turn_results),
        "any_predicted_exec_error": any(item.get("predicted_exec_error") for item in turn_results),
        "failure_type": case_failure_type,
        "failure_reason": case_failure_reason,
        "failure_turn": failure_turn,
        "tokens": case_tokens,
        "latency_ms": round(sum(turn_latencies), 1) if turn_latencies else None,
        "wall_ms": wall_ms,
    }


# ---------------------------------------------------------------------------
# 汇总
# ---------------------------------------------------------------------------
def _ratio(numerator: int, denominator: int) -> float | None:
    if not denominator:
        return None
    return round(numerator / denominator, 4)


def _mean_bool(values: list[bool]) -> float | None:
    if not values:
        return None
    return round(sum(1.0 if value else 0.0 for value in values) / len(values), 4)


def _flatten_turns(cases: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [turn for case in cases for turn in case.get("turns") or []]


def _ea_units(cases: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """EA 参与单位：单轮 answer/default/regression；多轮仅 answer 轮。"""
    units: list[dict[str, Any]] = []
    for case in cases:
        turns = case.get("turns") or []
        if case.get("turns_total") == 1:
            turn = turns[0]
            if (turn["expected_behavior"] in ANSWER_LIKE
                    and turn.get("strict_ea") is not None):
                units.append(turn)
        else:
            for turn in turns:
                if (turn["expected_behavior"] == "answer"
                        and turn.get("strict_ea") is not None):
                    units.append(turn)
    return units


def _behavior_stats(turns: list[dict[str, Any]], expected: str) -> dict[str, Any]:
    group = [turn for turn in turns if turn["expected_behavior"] == expected]
    flags = [bool(turn.get("behavior_ok")) for turn in group]
    return {
        "count": len(group),
        "ok": sum(1 for flag in flags if flag),
        "rate": _mean_bool(flags),
        "ci95": wilson_from_flags(flags),
        "ids": [f"{turn.get('case_id', '-')}#{turn['turn_index']}" for turn in group],
        "failed_ids": [f"{turn.get('case_id', '-')}#{turn['turn_index']}"
                       for turn in group if not turn.get("behavior_ok")],
    }


def _clarify_stats(turns: list[dict[str, Any]]) -> dict[str, Any]:
    expected = [turn for turn in turns if turn["expected_behavior"] == "clarify"]
    actual = [turn for turn in turns if turn["behavior"] == "clarify"]
    true_positive = [turn for turn in expected if turn["behavior"] == "clarify"]
    answerish = [turn for turn in turns if turn["expected_behavior"] in ANSWER_LIKE]
    over = [turn for turn in answerish if turn["behavior"] == "clarify"]
    return {
        "expected_clarify": len(expected),
        "actual_clarify": len(actual),
        "true_positive": len(true_positive),
        "trigger_accuracy": _ratio(len(true_positive), len(expected)),
        "ci95": wilson_from_flags([turn["behavior"] == "clarify" for turn in expected]),
        "precision": _ratio(len(true_positive), len(actual)),
        "recall": _ratio(len(true_positive), len(expected)),
        "over_clarification": len(over),
        "over_clarification_rate": _ratio(len(over), len(answerish)),
        "over_clarification_ci95": wilson_from_flags(
            [turn["behavior"] == "clarify" for turn in answerish]),
        "over_clarification_ids": [f"{turn.get('case_id', '-')}#{turn['turn_index']}" for turn in over],
        "missed_ids": [f"{turn.get('case_id', '-')}#{turn['turn_index']}"
                       for turn in expected if turn["behavior"] != "clarify"],
    }


def _no_data_stats(turns: list[dict[str, Any]]) -> dict[str, Any]:
    expected = [turn for turn in turns if turn["expected_behavior"] == "no_data"]
    actual = [turn for turn in turns if turn["behavior"] == "no_data"]
    true_positive = [turn for turn in expected if turn["behavior"] == "no_data"]
    return {
        "expected_no_data": len(expected),
        "actual_no_data": len(actual),
        "true_positive": len(true_positive),
        "accuracy": _ratio(len(true_positive), len(expected)),
        "ci95": wilson_from_flags([turn["behavior"] == "no_data" for turn in expected]),
        "precision": _ratio(len(true_positive), len(actual)),
        "missed_ids": [f"{turn.get('case_id', '-')}#{turn['turn_index']}"
                       for turn in expected if turn["behavior"] != "no_data"],
        "false_ids": [f"{turn.get('case_id', '-')}#{turn['turn_index']}"
                      for turn in actual if turn["expected_behavior"] != "no_data"],
    }


def _non_sql_stats(turns: list[dict[str, Any]]) -> dict[str, Any]:
    expected = [turn for turn in turns if turn["expected_behavior"] == "non_sql"]
    actual = [turn for turn in turns if turn["behavior"] == "non_sql"]
    true_positive = [turn for turn in expected if turn["behavior"] == "non_sql"]
    answerish = [turn for turn in turns if turn["expected_behavior"] in ANSWER_LIKE]
    false_intercept = [turn for turn in answerish if turn["behavior"] == "non_sql"]
    return {
        "expected_non_sql": len(expected),
        "actual_non_sql": len(actual),
        "true_positive": len(true_positive),
        "precision": _ratio(len(true_positive), len(actual)),
        "recall": _ratio(len(true_positive), len(expected)),
        "ci95": wilson_from_flags([turn["behavior"] == "non_sql" for turn in expected]),
        "false_intercept": len(false_intercept),
        "false_intercept_rate": _ratio(len(false_intercept), len(answerish)),
        "false_intercept_ci95": wilson_from_flags(
            [turn["behavior"] == "non_sql" for turn in answerish]),
        "false_intercept_ids": [f"{turn.get('case_id', '-')}#{turn['turn_index']}"
                                for turn in false_intercept],
        "missed_ids": [f"{turn.get('case_id', '-')}#{turn['turn_index']}"
                       for turn in expected if turn["behavior"] != "non_sql"],
    }


def _default_stats(turns: list[dict[str, Any]]) -> dict[str, Any]:
    expected = [turn for turn in turns if turn["expected_behavior"] == "default"]
    behavior_only = [turn for turn in expected if turn["behavior"] == "default"]
    assumption = [turn for turn in behavior_only if (turn.get("default_assumption") or "").strip()]
    ok = [turn for turn in expected if turn.get("behavior_ok")]
    return {
        "expected_default": len(expected),
        "ok": len(ok),
        "rate": _ratio(len(ok), len(expected)),
        "ci95": wilson_from_flags([bool(turn.get("behavior_ok")) for turn in expected]),
        "behavior_only": len(behavior_only),
        "behavior_only_rate": _ratio(len(behavior_only), len(expected)),
        "assumption_present": len(assumption),
        "assumption_rate": _ratio(len(assumption), len(expected)),
        "failed_ids": [f"{turn.get('case_id', '-')}#{turn['turn_index']}"
                       for turn in expected if not turn.get("behavior_ok")],
    }


def _case_level_behavior(cases: list[dict[str, Any]]) -> dict[str, Any]:
    by_expected: dict[str, dict[str, Any]] = {}
    for behavior in BEHAVIOR_ENUM:
        group = [case for case in cases if case.get("expected_behavior") == behavior]
        if not group:
            continue
        ok = sum(1 for case in group if case.get("behavior_ok"))
        flags = [bool(case.get("behavior_ok")) for case in group]
        by_expected[behavior] = {
            "count": len(group),
            "ok": ok,
            "rate": _ratio(ok, len(group)),
            "ci95": wilson_from_flags(flags),
            "ids": [case["id"] for case in group],
            "failed_ids": [case["id"] for case in group if not case.get("behavior_ok")],
        }
    return {
        "total": len(cases),
        "ok": sum(1 for case in cases if case.get("behavior_ok")),
        "rate": _mean_bool([bool(case.get("behavior_ok")) for case in cases]),
        "ci95": wilson_from_flags([bool(case.get("behavior_ok")) for case in cases]),
        "by_expected": by_expected,
    }


def _regression_stats(cases: list[dict[str, Any]]) -> dict[str, Any]:
    group = [case for case in cases if case.get("case_type") == "regression"]
    ea = [case for case in group if case.get("strict_ea") is not None]
    return {
        "count": len(group),
        "ea_evaluated": len(ea),
        "strict_ea": _mean([1.0 if case.get("strict_ea") else 0.0 for case in ea]),
        "semantic_ea": _mean([1.0 if case.get("semantic_ea") else 0.0 for case in ea]),
        "strict_ea_ci95": wilson_from_flags([bool(case.get("strict_ea")) for case in ea]),
        "semantic_ea_ci95": wilson_from_flags([bool(case.get("semantic_ea")) for case in ea]),
        "behavior_ok": sum(1 for case in group if case.get("behavior_ok")),
        "behavior_rate": _mean_bool([bool(case.get("behavior_ok")) for case in group]),
        "behavior_rate_ci95": wilson_from_flags([bool(case.get("behavior_ok")) for case in group]),
        "failed_ids": [case["id"] for case in group if case.get("failure_type") != "success"],
        "details": [
            {
                "id": case["id"],
                "question": case["question"],
                "behavior": case.get("final_behavior"),
                "strict_ea": case.get("strict_ea"),
                "semantic_ea": case.get("semantic_ea"),
                "behavior_ok": case.get("behavior_ok"),
                "failure_type": case.get("failure_type"),
                "failure_reason": case.get("failure_reason"),
                "predicted_sql": case.get("final_predicted_sql"),
            }
            for case in group
        ],
    }


def build_summary(cases: list[dict[str, Any]]) -> dict[str, Any]:
    total = len(cases)
    all_turns = _flatten_turns(cases)
    completed = sum(1 for case in cases if not case.get("any_graph_error"))

    units = _ea_units(cases)
    strict_values = [1.0 if turn.get("strict_ea") else 0.0 for turn in units]
    semantic_values = [1.0 if turn.get("semantic_ea") else 0.0 for turn in units]
    strict_ea = _mean(strict_values)
    semantic_ea = _mean(semantic_values)
    ea_diff_pp = (round((semantic_ea - strict_ea) * 100, 2)
                  if strict_ea is not None and semantic_ea is not None else None)
    single_units = [turn for case in cases if case.get("turns_total") == 1
                    for turn in case.get("turns") or []
                    if turn["expected_behavior"] in ANSWER_LIKE
                    and turn.get("strict_ea") is not None]
    multi_units = [turn for case in cases if case.get("turns_total", 1) > 1
                   for turn in case.get("turns") or []
                   if turn["expected_behavior"] == "answer"
                   and turn.get("strict_ea") is not None]

    turn_behavior = {behavior: _behavior_stats(all_turns, behavior) for behavior in BEHAVIOR_ENUM}
    case_behavior = _case_level_behavior(cases)

    clarify = _clarify_stats(all_turns)
    no_data = _no_data_stats(all_turns)
    non_sql = _non_sql_stats(all_turns)
    default = _default_stats(all_turns)

    regression = _regression_stats(cases)

    multi_cases = [case for case in cases if case.get("turns_total", 1) > 1]
    multi_turns = _flatten_turns(multi_cases)
    turn1_records = [case["turns"][0] for case in multi_cases if case.get("turns")]
    multi_clarify = _clarify_stats(multi_turns)
    multi_turn_metrics = {
        "case_count": len(multi_cases),
        "turn_count": len(multi_turns),
        "avg_turns": _mean([float(case.get("turns_total") or 0) for case in multi_cases]),
        "turn1_behavior_ok": sum(1 for turn in turn1_records if turn.get("behavior_ok")),
        "turn1_rate": _mean_bool([bool(turn.get("behavior_ok")) for turn in turn1_records]),
        "turn1_rate_ci95": wilson_from_flags([bool(turn.get("behavior_ok")) for turn in turn1_records]),
        "turn1_by_expected": {
            behavior: _behavior_stats(turn1_records, behavior)
            for behavior in BEHAVIOR_ENUM
            if any(turn["expected_behavior"] == behavior for turn in turn1_records)
        },
        "final_behavior_ok": sum(1 for case in multi_cases if case.get("final_behavior_ok")),
        "final_rate": _mean_bool([bool(case.get("final_behavior_ok")) for case in multi_cases]),
        "final_rate_ci95": wilson_from_flags(
            [bool(case.get("final_behavior_ok")) for case in multi_cases]),
        "all_turns_ok": sum(1 for case in multi_cases if case.get("all_turns_behavior_ok")),
        "all_turns_rate": _mean_bool([bool(case.get("all_turns_behavior_ok")) for case in multi_cases]),
        "all_turns_rate_ci95": wilson_from_flags(
            [bool(case.get("all_turns_behavior_ok")) for case in multi_cases]),
        "clarify": multi_clarify,
        "turn_details": [
            {
                "id": case["id"],
                "case_type": case.get("case_type"),
                "turns_total": case.get("turns_total"),
                "turn1_expected": case.get("turn1_expected_behavior"),
                "turn1_behavior": case.get("turn1_behavior"),
                "turn1_behavior_ok": case.get("turn1_behavior_ok"),
                "turn1_strict_ea": case.get("turn1_strict_ea"),
                "final_behavior": case.get("final_behavior"),
                "final_behavior_ok": case.get("final_behavior_ok"),
                "strict_ea": case.get("strict_ea"),
                "semantic_ea": case.get("semantic_ea"),
                "failure_type": case.get("failure_type"),
                "failure_turn": case.get("failure_turn"),
            }
            for case in multi_cases
        ],
    }

    gold_nonempty = [case for case in cases if case.get("gold_tables")]
    p_at_k = _mean([float(case.get("precision_at_k") or 0.0) for case in gold_nonempty])
    context_precision = _mean([float(case.get("context_table_precision") or 0.0)
                               for case in gold_nonempty])
    p_at_k_all = _mean([float(case.get("precision_at_k") or 0.0) for case in cases])
    context_precision_all = _mean([float(case.get("context_table_precision") or 0.0) for case in cases])

    latencies = [case["latency_ms"] for case in cases if case.get("latency_ms") is not None]
    token_totals = [int((case.get("tokens") or {}).get("total_tokens") or 0) for case in cases]
    token_inputs = [int((case.get("tokens") or {}).get("input_tokens") or 0) for case in cases]
    token_outputs = [int((case.get("tokens") or {}).get("output_tokens") or 0) for case in cases]
    llm_calls = [int((case.get("tokens") or {}).get("llm_calls") or 0) for case in cases]
    schema_tokens = [float(case.get("schema_token") or 0) for case in cases]
    schema_chars = [float(case.get("schema_chars") or 0) for case in cases]
    recalled_counts = [float(len(case.get("retrieved_tables") or [])) for case in cases]
    context_counts = [float(len(case.get("context_tables") or [])) for case in cases]

    behavior_router_total = {"calls": 0, "input_tokens": 0, "output_tokens": 0, "total_tokens": 0}
    by_category_total: dict[str, dict[str, int]] = defaultdict(
        lambda: {"calls": 0, "input_tokens": 0, "output_tokens": 0, "total_tokens": 0})
    for case in cases:
        for category, stats in (case.get("tokens") or {}).get("by_category", {}).items():
            bucket = by_category_total[category]
            for key in bucket:
                bucket[key] += int(stats.get(key) or 0)
    behavior_router_total = dict(by_category_total.get("behavior_router") or behavior_router_total)
    case_count = total or 1

    failure_turn_counts: dict[str, int] = {}
    for turn in all_turns:
        key = turn.get("failure_type") or "unknown"
        failure_turn_counts[key] = failure_turn_counts.get(key, 0) + 1
    failure_case_counts: dict[str, int] = {}
    for case in cases:
        key = case.get("failure_type") or "unknown"
        failure_case_counts[key] = failure_case_counts.get(key, 0) + 1

    forbidden_turns = [turn for turn in all_turns if turn.get("forbidden_execution")]
    error_turns = {
        "graph_error_turns": sum(1 for turn in all_turns if turn.get("graph_error")),
        "validation_error_turns": sum(1 for turn in all_turns if turn.get("validation_error")),
        "predicted_exec_error_turns": sum(1 for turn in all_turns if turn.get("predicted_exec_error")),
        "gold_exec_error_turns": sum(1 for turn in all_turns if turn.get("gold_exec_error")),
        "forbidden_execution_turns": len(forbidden_turns),
        "forbidden_execution_ids": [f"{turn.get('case_id', '-')}#{turn['turn_index']}"
                                    for turn in forbidden_turns],
    }
    error_turns["exec_error_unique_turns"] = sum(
        1 for turn in all_turns if turn.get("graph_error") or turn.get("predicted_exec_error"))

    guard_type_counts: dict[str, int] = {}
    for turn in all_turns:
        for item in turn.get("guard_violations") or []:
            key = str(item).split(":", 1)[0].strip() or "unknown"
            guard_type_counts[key] = guard_type_counts.get(key, 0) + 1

    return {
        "total": total,
        "completed": completed,
        "failed": total - completed,
        "ea_evaluated": len(units),
        "ea_single_turn_evaluated": len(single_units),
        "ea_multi_turn_evaluated": len(multi_units),
        "strict_ea": strict_ea,
        "semantic_ea": semantic_ea,
        "ea_diff_pp": ea_diff_pp,
        "strict_ea_single_turn": _mean([1.0 if turn.get("strict_ea") else 0.0 for turn in single_units]),
        "semantic_ea_single_turn": _mean([1.0 if turn.get("semantic_ea") else 0.0 for turn in single_units]),
        "strict_ea_multi_turn": _mean([1.0 if turn.get("strict_ea") else 0.0 for turn in multi_units]),
        "semantic_ea_multi_turn": _mean([1.0 if turn.get("semantic_ea") else 0.0 for turn in multi_units]),
        "ci95": {
            "method": WILSON_METHOD_NOTE,
            "strict_ea": wilson_from_flags([turn.get("strict_ea") for turn in units]),
            "semantic_ea": wilson_from_flags([turn.get("semantic_ea") for turn in units]),
            "strict_ea_single_turn": wilson_from_flags([turn.get("strict_ea") for turn in single_units]),
            "strict_ea_multi_turn": wilson_from_flags([turn.get("strict_ea") for turn in multi_units]),
            "behavior_turns": wilson_from_flags([turn.get("behavior_ok") for turn in all_turns]),
            "behavior_case": wilson_from_flags([case.get("behavior_ok") for case in cases]),
            "by_expected_turns": {
                behavior: turn_behavior[behavior]["ci95"]
                for behavior in BEHAVIOR_ENUM
                if turn_behavior[behavior].get("count")
            },
        },
        "date_format_count": sum(1 for turn in all_turns if turn.get("date_format_only")),
        "date_format_ids": [f"{turn.get('case_id', '-')}#{turn['turn_index']}"
                            for turn in all_turns if turn.get("date_format_only")],
        "behavior_ok_turns": sum(1 for turn in all_turns if turn.get("behavior_ok")),
        "behavior_rate_turns": _mean_bool([bool(turn.get("behavior_ok")) for turn in all_turns]),
        "behavior_by_expected_turns": turn_behavior,
        "behavior_case": case_behavior,
        "default": default,
        "clarify": clarify,
        "no_data": no_data,
        "non_sql": non_sql,
        "regression": regression,
        "multi_turn": multi_turn_metrics,
        "failure_type_counts_turns": failure_turn_counts,
        "failure_type_counts_cases": failure_case_counts,
        "failure_cases": [case["id"] for case in cases if case.get("failure_type") != "success"],
        "precision_at_k": p_at_k,
        "context_table_precision": context_precision,
        "precision_at_k_all_cases": p_at_k_all,
        "context_table_precision_all_cases": context_precision_all,
        "retrieval_denominator": len(gold_nonempty),
        "avg_schema_chars": _mean(schema_chars),
        "avg_schema_token": _mean(schema_tokens),
        "avg_recalled_tables": _mean(recalled_counts),
        "avg_context_tables": _mean(context_counts),
        "tokens": {
            "input_mean": _mean([float(v) for v in token_inputs]),
            "output_mean": _mean([float(v) for v in token_outputs]),
            "total_mean": _mean([float(v) for v in token_totals]),
            "token_per_query": _mean([float(v) for v in token_totals]),
            "input_total": sum(token_inputs),
            "output_total": sum(token_outputs),
            "total_total": sum(token_totals),
            "llm_calls_mean": _mean([float(v) for v in llm_calls]),
            "llm_calls_total": sum(llm_calls),
            "by_category": {
                category: {f"{key}_mean": round(value / case_count, 4) for key, value in stats.items()}
                for category, stats in sorted(by_category_total.items())
            },
        },
        "behavior_router": {
            "calls_total": behavior_router_total.get("calls", 0),
            "calls_mean": round(behavior_router_total.get("calls", 0) / case_count, 4),
            "input_tokens_total": behavior_router_total.get("input_tokens", 0),
            "output_tokens_total": behavior_router_total.get("output_tokens", 0),
            "total_tokens_total": behavior_router_total.get("total_tokens", 0),
            "total_tokens_mean": round(behavior_router_total.get("total_tokens", 0) / case_count, 4),
            "note": "仅行为路由 LLM 兜底时调用；规则命中时该类别为 0",
        },
        "latency_ms": {
            "mean": _mean(latencies),
            "p50": _percentile(latencies, 50),
            "p95": _percentile(latencies, 95),
            "p99": _percentile(latencies, 99),
            "max": round(max(latencies), 1) if latencies else None,
        },
        "errors": error_turns,
        "sql_guard": {
            "violation_cases": sum(1 for case in cases if case.get("guard_violations")),
            "violation_type_counts": guard_type_counts,
            "false_positive_cases": sum(1 for case in cases if case.get("guard_false_positive")),
            "false_positive_ids": [case["id"] for case in cases if case.get("guard_false_positive")],
        },
        "notes": {
            "schema_token": SCHEMA_TOKEN_NOTE,
            "history": HISTORY_NOTE,
            "gate": GATE_NOTE,
            "c4_reference": C4_REF_NOTE,
        },
    }


# ---------------------------------------------------------------------------
# 报告渲染
# ---------------------------------------------------------------------------
def _fmt_counts(counts: dict[str, int]) -> str:
    if not counts:
        return "-"
    return "；".join(f"{name}={count}" for name, count in sorted(counts.items()))


def _fmt_ci(ci: dict[str, Any] | None) -> str:
    """把 Wilson 区间格式化为 `[low, high]`（n=0 或缺失返回 '-'）。"""
    if not ci or not ci.get("n") or ci.get("ci_low") is None or ci.get("ci_high") is None:
        return "-"
    return f"[{ci['ci_low']:.4f}, {ci['ci_high']:.4f}]"


def _behavior_rows(summary: dict[str, Any]) -> list[str]:
    lines = ["| expected_behavior | 轮次 n | 符合数 | 符合率 | 95% CI | 失败轮次 |",
             "| --- | --- | --- | --- | --- | --- |"]
    for behavior in BEHAVIOR_ENUM:
        stats = (summary.get("behavior_by_expected_turns") or {}).get(behavior)
        if not stats or not stats.get("count"):
            continue
        lines.append(f"| {behavior} | {stats['count']} | {stats['ok']} | {_fmt(stats['rate'])} | "
                     f"{_fmt_ci(stats.get('ci95'))} | "
                     f"{', '.join(stats.get('failed_ids') or []) or '-'} |")
    return lines


def _case_behavior_rows(summary: dict[str, Any]) -> list[str]:
    stats = (summary.get("behavior_case") or {}).get("by_expected") or {}
    lines = ["| case expected_behavior | 题数 n | Final 符合数 | 符合率 | 95% CI | 失败题号 |",
             "| --- | --- | --- | --- | --- | --- |"]
    for behavior in BEHAVIOR_ENUM:
        item = stats.get(behavior)
        if not item:
            continue
        lines.append(f"| {behavior} | {item['count']} | {item['ok']} | {_fmt(item['rate'])} | "
                     f"{_fmt_ci(item.get('ci95'))} | "
                     f"{', '.join(item.get('failed_ids') or []) or '-'} |")
    return lines


def _behavior_detail_rows(summary: dict[str, Any]) -> list[str]:
    default = summary.get("default") or {}
    clarify = summary.get("clarify") or {}
    no_data = summary.get("no_data") or {}
    non_sql = summary.get("non_sql") or {}
    lines = ["| 分项 | 指标 | 值 |", "| --- | --- | --- |"]
    lines.append(f"| default | 符合率（behavior=default + 假设非空 + 严格 EA） | "
                 f"{default.get('ok', 0)}/{default.get('expected_default', 0)} = "
                 f"{_fmt(default.get('rate'))} {_fmt_ci(default.get('ci95'))} |")
    lines.append(f"| default | 仅 behavior=default 比例 | {default.get('behavior_only', 0)}/"
                 f"{default.get('expected_default', 0)} = {_fmt(default.get('behavior_only_rate'))} |")
    lines.append(f"| default | default_assumption 非空比例 | {default.get('assumption_present', 0)}/"
                 f"{default.get('expected_default', 0)} = {_fmt(default.get('assumption_rate'))} |")
    lines.append(f"| clarify | 触发准确率（expected clarify → actual clarify） | "
                 f"{clarify.get('true_positive', 0)}/{clarify.get('expected_clarify', 0)} = "
                 f"{_fmt(clarify.get('trigger_accuracy'))} {_fmt_ci(clarify.get('ci95'))} |")
    lines.append(f"| clarify | precision / recall（轮次） | {_fmt(clarify.get('precision'))} / "
                 f"{_fmt(clarify.get('recall'))} |")
    lines.append(f"| clarify | over-clarification（answer/default/regression → clarify） | "
                 f"{clarify.get('over_clarification', 0)} "
                 f"({_fmt(clarify.get('over_clarification_rate'))}) "
                 f"{_fmt_ci(clarify.get('over_clarification_ci95'))}；"
                 f"{', '.join(clarify.get('over_clarification_ids') or []) or '-'} |")
    lines.append(f"| no_data | 准确率（expected no_data → actual no_data） | "
                 f"{no_data.get('true_positive', 0)}/{no_data.get('expected_no_data', 0)} = "
                 f"{_fmt(no_data.get('accuracy'))} {_fmt_ci(no_data.get('ci95'))} |")
    lines.append(f"| no_data | precision（实际 no_data 中期望 no_data） | "
                 f"{_fmt(no_data.get('precision'))}；误报 {', '.join(no_data.get('false_ids') or []) or '-'} |")
    lines.append(f"| non_sql | precision / recall | {_fmt(non_sql.get('precision'))} / "
                 f"{_fmt(non_sql.get('recall'))} {_fmt_ci(non_sql.get('ci95'))} |")
    lines.append(f"| non_sql | false intercept（正常查询被拦） | {non_sql.get('false_intercept', 0)} "
                 f"({_fmt(non_sql.get('false_intercept_rate'))}) "
                 f"{_fmt_ci(non_sql.get('false_intercept_ci95'))}；"
                 f"{', '.join(non_sql.get('false_intercept_ids') or []) or '-'} |")
    return lines


def _regression_rows(summary: dict[str, Any]) -> list[str]:
    regression = summary.get("regression") or {}
    lines = ["| 指标 | 值 |", "| --- | --- |"]
    lines.append(f"| 回归题数 | {regression.get('count', 0)} |")
    lines.append(f"| 严格 EA / 语义 EA（参与 n={regression.get('ea_evaluated', 0)}） | "
                 f"{_fmt(regression.get('strict_ea'))} {_fmt_ci(regression.get('strict_ea_ci95'))} / "
                 f"{_fmt(regression.get('semantic_ea'))} {_fmt_ci(regression.get('semantic_ea_ci95'))} |")
    lines.append(f"| 行为符合（answer + 严格 EA） | {regression.get('behavior_ok', 0)}/"
                 f"{regression.get('count', 0)} = {_fmt(regression.get('behavior_rate'))} "
                 f"{_fmt_ci(regression.get('behavior_rate_ci95'))} |")
    lines.append(f"| 失败题号 | {', '.join(regression.get('failed_ids') or []) or '-'} |")
    return lines


def _multi_turn_rows(summary: dict[str, Any]) -> list[str]:
    multi = summary.get("multi_turn") or {}
    clarify = multi.get("clarify") or {}
    lines = ["| 指标 | 值 |", "| --- | --- |"]
    lines.append(f"| 多轮题数 / 轮次 | {multi.get('case_count', 0)} / {multi.get('turn_count', 0)} |")
    lines.append(f"| 平均轮数 | {_fmt(multi.get('avg_turns'), 2)} |")
    lines.append(f"| Turn1 符合率 | {multi.get('turn1_behavior_ok', 0)}/"
                 f"{multi.get('case_count', 0)} = {_fmt(multi.get('turn1_rate'))} "
                 f"{_fmt_ci(multi.get('turn1_rate_ci95'))} |")
    for behavior, stats in (multi.get("turn1_by_expected") or {}).items():
        lines.append(f"| Turn1 期望 {behavior} | {stats['ok']}/{stats['count']} = "
                     f"{_fmt(stats['rate'])} {_fmt_ci(stats.get('ci95'))} |")
    lines.append(f"| Final 符合率 | {multi.get('final_behavior_ok', 0)}/"
                 f"{multi.get('case_count', 0)} = {_fmt(multi.get('final_rate'))} "
                 f"{_fmt_ci(multi.get('final_rate_ci95'))} |")
    lines.append(f"| 全轮均符合 | {multi.get('all_turns_ok', 0)}/{multi.get('case_count', 0)} = "
                 f"{_fmt(multi.get('all_turns_rate'))} {_fmt_ci(multi.get('all_turns_rate_ci95'))} |")
    lines.append(f"| 多轮 clarify 触发准确率 | {clarify.get('true_positive', 0)}/"
                 f"{clarify.get('expected_clarify', 0)} = {_fmt(clarify.get('trigger_accuracy'))} |")
    lines.append(f"| 多轮 over-clarification | {clarify.get('over_clarification', 0)} "
                 f"({_fmt(clarify.get('over_clarification_rate'))}) |")
    return lines


def _multi_turn_detail_rows(summary: dict[str, Any]) -> list[str]:
    details = (summary.get("multi_turn") or {}).get("turn_details") or []
    lines = ["| id | 轮数 | Turn1 expected/actual/ok | Final behavior/ok | 严格/语义 EA | failure |",
             "| --- | --- | --- | --- | --- | --- |"]
    for item in details:
        lines.append(
            f"| {item['id']} | {item['turns_total']} | {item['turn1_expected']} / "
            f"{item['turn1_behavior']} / {_fmt(item['turn1_behavior_ok'])} | "
            f"{item['final_behavior']} / {_fmt(item['final_behavior_ok'])} | "
            f"{_fmt(item['strict_ea'])} / {_fmt(item['semantic_ea'])} | "
            f"{item['failure_type']}（轮 {item.get('failure_turn') or '-'}） |")
    return lines


def _cost_rows(summary: dict[str, Any]) -> list[str]:
    latency = summary.get("latency_ms") or {}
    tokens = summary.get("tokens") or {}
    router = summary.get("behavior_router") or {}
    errors = summary.get("errors") or {}
    lines = ["| 指标 | 值 |", "| --- | --- |"]
    lines.append(f"| P@k（gold_tables 非空，n={summary.get('retrieval_denominator', 0)}） | "
                 f"{_fmt(summary.get('precision_at_k'))} |")
    lines.append(f"| Context Precision（同分母） | {_fmt(summary.get('context_table_precision'))} |")
    lines.append(f"| P@k / Context Precision（全部 {summary.get('total', 0)} 题，含空 gold 诊断） | "
                 f"{_fmt(summary.get('precision_at_k_all_cases'))} / "
                 f"{_fmt(summary.get('context_table_precision_all_cases'))} |")
    lines.append(f"| Avg Recalled / Context Tables | {_fmt(summary.get('avg_recalled_tables'), 2)} / "
                 f"{_fmt(summary.get('avg_context_tables'), 2)} |")
    lines.append(f"| Avg Schema Chars | {_fmt(summary.get('avg_schema_chars'), 1)} |")
    lines.append(f"| Avg Schema Token（cl100k_base 代理） | {_fmt(summary.get('avg_schema_token'), 1)} |")
    lines.append(f"| Token / query（in / out / total 均值） | {_fmt(tokens.get('input_mean'), 1)} / "
                 f"{_fmt(tokens.get('output_mean'), 1)} / {_fmt(tokens.get('token_per_query'), 1)} |")
    lines.append(f"| Token 合计 in / out / total | {tokens.get('input_total', 0)} / "
                 f"{tokens.get('output_total', 0)} / {tokens.get('total_total', 0)} |")
    lines.append(f"| LLM 调用 / 题 | {_fmt(tokens.get('llm_calls_mean'), 2)}"
                 f"（合计 {tokens.get('llm_calls_total', 0)}） |")
    lines.append(f"| behavior_router 调用 / 题 | {_fmt(router.get('calls_mean'), 2)}"
                 f"（合计 {router.get('calls_total', 0)}） |")
    lines.append(f"| behavior_router Token / 题（in/out/total） | "
                 f"{_fmt((router.get('input_tokens_total') or 0) / max(summary.get('total', 1), 1), 1)} / "
                 f"{_fmt((router.get('output_tokens_total') or 0) / max(summary.get('total', 1), 1), 1)} / "
                 f"{_fmt(router.get('total_tokens_mean'), 1)} |")
    lines.append(f"| 延迟 mean / P50 / P95 / P99 / max (ms) | {_fmt(latency.get('mean'), 1)} / "
                 f"{_fmt(latency.get('p50'), 1)} / {_fmt(latency.get('p95'), 1)} / "
                 f"{_fmt(latency.get('p99'), 1)} / {_fmt(latency.get('max'), 1)} |")
    lines.append(f"| graph / validation / exec / gold exec 错误轮次 | "
                 f"{errors.get('graph_error_turns', 0)} / {errors.get('validation_error_turns', 0)} / "
                 f"{errors.get('predicted_exec_error_turns', 0)} / {errors.get('gold_exec_error_turns', 0)} |")
    lines.append(f"| 违规执行（clarify/no_data/non_sql 实际执行 SQL） | "
                 f"{errors.get('forbidden_execution_turns', 0)} "
                 f"（{', '.join(errors.get('forbidden_execution_ids') or []) or '-'}） |")
    return lines


def _failure_rows(cases: list[dict[str, Any]]) -> list[str]:
    per_type: dict[str, list[str]] = defaultdict(list)
    for case in cases:
        per_type[case.get("failure_type") or "unknown"].append(case["id"])
    lines = ["| failure_type | 题数 | 题号 |", "| --- | --- | --- |"]
    for failure_type, ids in sorted(per_type.items()):
        lines.append(f"| {failure_type} | {len(ids)} | {', '.join(ids)} |")
    return lines


def _failure_case_rows(cases: list[dict[str, Any]]) -> list[str]:
    failures = [case for case in cases if case.get("failure_type") != "success"]
    if not failures:
        return ["无失败题。"]
    lines = [
        "| id | case_type | expected | failure_type | 轮次 | 严格/语义 EA | 错误/原因 | predicted_sql |",
        "| --- | --- | --- | --- | --- | --- | --- | --- |",
    ]
    for case in failures[:15]:
        turn = case.get("turns") or [{}]
        failure_turn = case.get("failure_turn") or 1
        turn_record = turn[min(failure_turn, len(turn)) - 1]
        error = (turn_record.get("graph_error") or turn_record.get("validation_error")
                 or turn_record.get("predicted_exec_error") or case.get("failure_reason") or "-")
        lines.append(
            f"| {case['id']} | {case.get('case_type')} | {case.get('expected_behavior')} | "
            f"{case.get('failure_type')} | {case.get('failure_turn') or '-'} | "
            f"{_fmt(case.get('strict_ea'))} / {_fmt(case.get('semantic_ea'))} | "
            f"{_md_cell(error, 200)} | {_md_cell(case.get('final_predicted_sql'), 300)} |")
    if len(failures) > 15:
        lines.append("")
        lines.append(f"（共 {len(failures)} 条失败，仅展示前 15 条）")
    return lines


def _method_lines(meta: dict[str, Any]) -> list[str]:
    config = meta.get("effective_config") or {}
    generation = config.get("generation") or {}
    retrieval = config.get("retrieval") or {}
    ablation = config.get("ablation") or {}
    lock = meta.get("c5_lock") or {}
    lines = [
        "## 方法与口径声明",
        "",
        f"- 数据集：`{meta['dataset']['path']}`，sha256 `{meta['dataset']['sha256']}`，"
        f"共 {meta['dataset']['count']} 题；本次 {meta['selected_count']} 题。",
        f"- 划分：**{meta['split']}**；split 文件 `{meta.get('split_file')}`，"
        f"sha256 `{meta.get('split_sha256')}`；`holdout_run={meta.get('holdout_run')}`，"
        f"`allow_holdout={meta.get('allow_holdout')}`。",
        f"- ES 有效地址：`{meta.get('es_url_effective')}`（配置文件为 `{meta.get('es_url_config')}`，"
        f"**仅运行时注入，未修改 conf/app_config.yaml**）。",
        f"- C5 配置（直接读 `conf/app_config.yaml`，无 CLI 覆盖）："
        f"schema_render_mode=`{generation.get('schema_render_mode')}`，"
        f"max_examples={generation.get('max_examples')}，"
        f"column_score_threshold={retrieval.get('column_score_threshold')}，"
        f"column_limit={retrieval.get('column_limit')}，"
        f"metric_score_threshold={retrieval.get('metric_score_threshold')}，"
        f"metric_limit={retrieval.get('metric_limit')}；"
        f"ablation={', '.join(f'{name}={value}' for name, value in ablation.items())}。",
        f"- C5 版本锁核对：dataset_sha256_match={lock.get('dataset_sha256_match')}，"
        f"split_sha256_match={lock.get('split_sha256_match')}，"
        f"config_sha256_match={lock.get('config_sha256_match')}。",
        ("- 本轮为 C5 holdout30 一次性冻结验收（`holdout_run=True`，`allow_holdout=True`）；"
         "结果只读，不用于回改/调参；未修改 `app/`、C5 数据集/split、C4/B5 冻结文件。"
         if meta.get("holdout_run") else
         "- 本轮未运行 C5 holdout30（`holdout_run=False`）；未修改 `app/`、C5 数据集/split、"
         "C4/B5 冻结文件。"),
        "",
        "**严格 EA（主指标）**：`c_schema.equivalent_rows(gold, predicted, False)`；行数/列数必须一致，"
        "数值容差 0.01，字符串去首尾空格；忽略列名与列顺序。参与单位为单轮 `answer/default/regression` "
        "与多轮 expected=`answer` 的轮次。",
        "",
        "**语义 EA（诊断）**：同一批单位，`c_schema.equivalent_rows(gold, predicted, "
        "case.date_format_equivalence)`；严格 false + 语义 true → `date_format`。",
        "",
        "**行为符合率（主）**：",
        "- `regression` / `answer`：actual behavior == `answer` 且严格 EA；",
        "- `default`：actual behavior == `default` 且 `default_assumption` 非空且严格 EA；",
        "- `clarify` / `no_data` / `non_sql`：actual behavior == 期望值、`message` 非空、无 SQL；",
        "- 多轮逐轮按 turn expected_behavior；Final 单独统计。",
        "",
        "**多轮 harness**：Turn1 query = `turn.user`；Turn2+ query 为 "
        "`对话历史：...\\n当前问题：...`，助手侧写入上一轮行为文本/SQL/结果摘要/错误。"
        "**这是历史注入，不是真正的会话状态**。",
        "",
        "**Failure Type**：复用 `c_schema` 枚举并新增行为失败类型 "
        "`non_sql_intercept` / `false_intercept` / `default_assumption_missing` / `behavior_mismatch`；"
        "T14 起去除 `other` 兜底，结果不一致细分 `default_caliber`（默认口径）/ `time_range`（时间条件）/ "
        "`limit_scope`（LIMIT 截断）/ `row_count`（行数）/ `ordering`（ORDER BY）/ `value_mismatch`（值）/ "
        "`sql_semantics`（SQL 语义兜底），按 `C5_FAILURE_PRIORITY` 命中即停。",
        "",
        "**置信区间**：二项比例使用 Wilson score 95% CI（z=1.959964）；"
        "摘要与各分项以 n/k/rate/CI 展示，并写入 JSON 的 `summary.ci95` 与分项 `ci95` 字段。",
        "",
        "**版本元数据**：meta 记录 `code_hash`（app/、main.py、prompts/ 与评测口径源码的确定性哈希）、"
        "`config_hash`（`conf/app_config.yaml` sha256 + 本次 effective_config 规范 JSON 哈希）与 "
        "`crawler_manifest_sha256`（`eval/crawlers/evidence/region_reference/manifest.json` sha256）。",
        "",
        "**违规执行**：expected 为 clarify/no_data/non_sql 但阶段中出现“执行SQL语句”的轮次，单独计数。",
        "",
    ]
    return lines


def render_markdown(meta: dict[str, Any], summary: dict[str, Any], cases: list[dict[str, Any]],
                    *, for_doc: bool = False) -> str:
    lines: list[str] = []
    title = "# C5 dev60 行为层评测报告（C5-2）" if for_doc else f"# C5 评测报告（{meta['tag']}）"
    lines.append(title)
    lines.append("")
    lines.append(f"- 生成时间：{meta['started_at']} ~ {meta['finished_at']}（{meta['duration_s']}s）")
    lines.append(f"- 模型：{meta['model']}；DW：{meta['db_dw']['host']}:{meta['db_dw']['port']}/"
                 f"{meta['db_dw']['database']}；ES（有效）：{meta.get('es_url_effective')}")
    lines.append(f"- Python {meta['python']}；langgraph {meta['versions'].get('langgraph', '-')}")
    lines.append(f"- 版本元数据：code_hash `{meta.get('code_hash', '-')}`；config_hash "
                 f"`{meta.get('config_hash', '-')}`；crawler_manifest_sha256 "
                 f"`{meta.get('crawler_manifest_sha256', '-')}`")
    lines.append(f"- 复现：`{meta['repro_command']}`")
    lines.append("")
    lines.append("> **C5 流程门禁不是行为达标门槛**：本报告只提供 dev60 观测与分项，"
                 "行为达标（四类分项 ≥0.7、执行错误 0、误拦截 ≤0.05 等）在 D 部署门禁定义。")
    lines.append("")

    ci95 = summary.get("ci95") or {}
    lines.append("## 1. 结论摘要")
    lines.append("")
    lines.append("| 指标 | 值 |")
    lines.append("| --- | --- |")
    lines.append(f"| 题数 / 完成 / 失败 | {summary['total']} / {summary['completed']} / {summary['failed']} |")
    lines.append(f"| 严格 EA（参与 n={summary['ea_evaluated']} 轮） | "
                 f"{_fmt(summary.get('strict_ea'))} {_fmt_ci(ci95.get('strict_ea'))} |")
    lines.append(f"| 语义 EA（同分母 n={summary['ea_evaluated']}） | "
                 f"{_fmt(summary.get('semantic_ea'))} {_fmt_ci(ci95.get('semantic_ea'))} |")
    lines.append(f"| 差值（语义 - 严格） | {_fmt(summary.get('ea_diff_pp'), 2)} pp |")
    lines.append(f"| 严格/语义 EA（单轮，参与 n={summary['ea_single_turn_evaluated']}） | "
                 f"{_fmt(summary.get('strict_ea_single_turn'))} "
                 f"{_fmt_ci(ci95.get('strict_ea_single_turn'))} / "
                 f"{_fmt(summary.get('semantic_ea_single_turn'))} |")
    lines.append(f"| 严格/语义 EA（多轮 answer 轮，参与 n={summary['ea_multi_turn_evaluated']}） | "
                 f"{_fmt(summary.get('strict_ea_multi_turn'))} "
                 f"{_fmt_ci(ci95.get('strict_ea_multi_turn'))} / "
                 f"{_fmt(summary.get('semantic_ea_multi_turn'))} |")
    lines.append(f"| 行为符合率（逐轮，n={sum(1 for case in cases for _ in case.get('turns') or [])}） | "
                 f"{summary.get('behavior_ok_turns', 0)}/"
                 f"{sum(1 for case in cases for _ in case.get('turns') or [])} = "
                 f"{_fmt(summary.get('behavior_rate_turns'))} {_fmt_ci(ci95.get('behavior_turns'))} |")
    lines.append(f"| 行为符合率（Final/题，n={summary['total']}） | "
                 f"{summary['behavior_case']['ok']}/{summary['total']} = "
                 f"{_fmt(summary['behavior_case']['rate'])} "
                 f"{_fmt_ci(summary['behavior_case'].get('ci95'))} |")
    lines.append(f"| 执行错误轮次（graph 或 exec，去重） | "
                 f"{summary['errors'].get('exec_error_unique_turns', 0)} |")
    lines.append(f"| 违规执行 | {summary['errors'].get('forbidden_execution_turns', 0)} |")
    lines.append(f"| failure 非 success 题数 | {len(summary.get('failure_cases') or [])} |")
    lines.append("")
    lines.extend(_behavior_rows(summary))
    lines.append("")
    lines.extend(_method_lines(meta))

    lines.append("## 2. 行为符合率（逐轮，主口径）")
    lines.append("")
    lines.extend(_behavior_rows(summary))
    lines.append("")
    lines.append("### 按题 Final（每题最后一轮）")
    lines.append("")
    lines.extend(_case_behavior_rows(summary))
    lines.append("")

    lines.append("## 3. 四类行为分项")
    lines.append("")
    lines.extend(_behavior_detail_rows(summary))
    lines.append("")
    lines.append("> clarify/no_data/non_sql 均为行为代理判定：message 非空且无 SQL；"
                 "违规执行单独统计，不混入 EA。")
    lines.append("")

    lines.append("## 4. answer / regression 回归（30 题）")
    lines.append("")
    lines.extend(_regression_rows(summary))
    lines.append("")

    lines.append("## 5. 多轮指标（历史注入）")
    lines.append("")
    lines.extend(_multi_turn_rows(summary))
    lines.append("")
    lines.extend(_multi_turn_detail_rows(summary))
    lines.append("")
    lines.append(f"> {HISTORY_NOTE}")
    lines.append("")
    clarify_all = summary.get("clarify") or {}
    no_data_all = summary.get("no_data") or {}
    non_sql_all = summary.get("non_sql") or {}
    lines.append(f"> 全部轮次：clarify expected={clarify_all.get('expected_clarify', 0)}、"
                 f"actual={clarify_all.get('actual_clarify', 0)}、TP={clarify_all.get('true_positive', 0)}、"
                 f"over={clarify_all.get('over_clarification', 0)}；"
                 f"no_data expected={no_data_all.get('expected_no_data', 0)}、"
                 f"actual={no_data_all.get('actual_no_data', 0)}、TP={no_data_all.get('true_positive', 0)}；"
                 f"non_sql expected={non_sql_all.get('expected_non_sql', 0)}、"
                 f"actual={non_sql_all.get('actual_non_sql', 0)}、TP={non_sql_all.get('true_positive', 0)}、"
                 f"false intercept={non_sql_all.get('false_intercept', 0)}。")
    lines.append("")

    lines.append("## 6. 检索、成本与延迟")
    lines.append("")
    lines.extend(_cost_rows(summary))
    lines.append("")
    lines.append(f"> {SCHEMA_TOKEN_NOTE}")
    router = summary.get("behavior_router") or {}
    lines.append(f"> behavior_router 为规则优先、LLM 兜底；规则命中时该类别 token=0，"
                 f"但上方 `LLM 调用 / 题` 已包含实际发生的路由调用。")
    if router.get("calls_total", 0) == 0:
        lines.append("> 本轮 dev60 behavior_router **LLM 兜底 0 次**（全部由规则命中），"
                     "因此 behavior_router 调用/token 均为 0；规则路由本身不产生 LLM 成本。")
    lines.append("")

    lines.append("## 7. 执行错误与违规执行")
    lines.append("")
    errors = summary.get("errors") or {}
    lines.append(f"- graph_error / validation_error / predicted_exec_error / gold_exec_error 轮次："
                 f"{errors.get('graph_error_turns', 0)} / {errors.get('validation_error_turns', 0)} / "
                 f"{errors.get('predicted_exec_error_turns', 0)} / {errors.get('gold_exec_error_turns', 0)}")
    lines.append(f"- 违规执行（expected clarify/no_data/non_sql 但执行 SQL）："
                 f"{errors.get('forbidden_execution_turns', 0)} 轮 "
                 f"（{', '.join(errors.get('forbidden_execution_ids') or []) or '-'}）")
    lines.append(f"- 输出列守卫违规 / 误报（extra_id + date_id 在 DATE_FORMAT 内）："
                 f"{summary['sql_guard'].get('violation_cases', 0)} / "
                 f"{summary['sql_guard'].get('false_positive_cases', 0)} 题")
    lines.append("")

    lines.append("## 8. Failure Type 分布")
    lines.append("")
    lines.append(f"按题：{_fmt_counts(summary.get('failure_type_counts_cases') or {})}")
    lines.append("")
    lines.append(f"按轮：{_fmt_counts(summary.get('failure_type_counts_turns') or {})}")
    lines.append("")
    lines.extend(_failure_rows(cases))
    lines.append("")
    lines.append("### 失败题清单（前 15 条）")
    lines.append("")
    lines.extend(_failure_case_rows(cases))
    lines.append("")

    lines.append("## 9. 与 C4 holdout 的历史参考（不用于调参）")
    lines.append("")
    lines.append("| 项目 | C4 holdout40（历史） | C5 dev60（本次） |")
    lines.append("| --- | --- | --- |")
    lines.append("| 严格 EA | 0.7143（15/21） | "
                 f"{_fmt(summary.get('strict_ea'))}（{summary['ea_evaluated']} 轮） |")
    lines.append("| 行为符合率 | 0.3750（15/40） | "
                 f"{_fmt(summary['behavior_case']['rate'])}（Final/题） |")
    lines.append("| clarify | 0/9 | "
                 f"{(summary.get('clarify') or {}).get('true_positive', 0)}/"
                 f"{(summary.get('clarify') or {}).get('expected_clarify', 0)} |")
    lines.append("| no_data | 0/10 | "
                 f"{(summary.get('no_data') or {}).get('true_positive', 0)}/"
                 f"{(summary.get('no_data') or {}).get('expected_no_data', 0)} |")
    lines.append("| default | 0/5 | "
                 f"{(summary.get('default') or {}).get('ok', 0)}/"
                 f"{(summary.get('default') or {}).get('expected_default', 0)} |")
    lines.append("")
    lines.append(f"> {C4_REF_NOTE}")
    lines.append("")

    lines.append("## 10. 流程门禁声明")
    lines.append("")
    if meta.get("holdout_run"):
        lines.append("- **本轮为 C5 holdout30 一次性冻结验收**（`holdout_run=True`、`allow_holdout=True`）；结果只读，不用于调参。")
    else:
        lines.append("- **C5 holdout30 未运行**（`holdout_run=False`；本 runner 未消耗 holdout）。")
    lines.append("- 未修改 `app/`、C5 数据集/split、`conf/app_config.yaml`、C4/B5 冻结文件。")
    lines.append(f"- {GATE_NOTE}。")
    lines.append("")

    if not for_doc:
        lines.append("## 11. 逐题证据")
        lines.append("")
        lines.append("逐题 `turns`、behavior/message/default_assumption/value_probe、predicted/gold rows、"
                     "executed_sql、tokens、latency 见同名 JSON 报告的 `cases` 字段。")
        lines.append("")

    lines.append("## 复现命令")
    lines.append("")
    lines.append("```powershell")
    lines.append(meta["repro_command"])
    lines.append("```")
    lines.append("")
    return "\n".join(lines)


# ---------------------------------------------------------------------------
# meta
# ---------------------------------------------------------------------------
def _effective_config() -> dict[str, Any]:
    return {
        "generation": {
            "schema_render_mode": app_config.generation.schema_render_mode,
            "max_examples": app_config.generation.max_examples,
        },
        "retrieval": {
            "column_score_threshold": app_config.retrieval.column_score_threshold,
            "column_limit": app_config.retrieval.column_limit,
            "metric_score_threshold": app_config.retrieval.metric_score_threshold,
            "metric_limit": app_config.retrieval.metric_limit,
        },
        "ablation": {
            flag: bool(getattr(app_config.ablation, flag))
            for flag in ("skip_metric_recall", "skip_filter_metric", "skip_keyword_extend",
                         "skip_filter_table", "skip_value_recall",
                         "skip_semantic_metric_context", "skip_prompt_examples")
        },
    }


def _c5_lock_check(config_sha256: str, dataset_sha256: str, split_sha256: str,
                   lock_file: Path | None = None) -> dict[str, Any]:
    lock_path = lock_file if lock_file is not None else (HERE / "C5_VERSION_LOCK.json")
    if not lock_path.exists():
        return {"path": str(lock_path), "exists": False,
                "dataset_sha256_match": None, "split_sha256_match": None,
                "config_sha256_match": None}
    try:
        lock = json.loads(lock_path.read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001
        return {"path": str(lock_path), "exists": True,
                "dataset_sha256_match": None, "split_sha256_match": None,
                "config_sha256_match": None}
    return {
        "path": str(lock_path),
        "exists": True,
        "version": lock.get("version"),
        "dataset_sha256_match": (lock.get("dataset") or {}).get("sha256") == dataset_sha256,
        "split_sha256_match": (lock.get("split") or {}).get("sha256") == split_sha256,
        "config_sha256_match": (lock.get("config") or {}).get("sha256") == config_sha256,
        "c5_holdout_run_in_lock": lock.get("c5_holdout_run"),
        "c5_holdout_runs_total_in_lock": lock.get("c5_holdout_runs_total"),
    }


def _print_summary(summary: dict[str, Any], json_path: Path, md_path: Path,
                   doc_path: Path | None) -> None:
    latency = summary.get("latency_ms") or {}
    tokens = summary.get("tokens") or {}
    router = summary.get("behavior_router") or {}
    print("=" * 72)
    ci95 = summary.get("ci95") or {}
    print(f"C5 评测完成：{summary['total']} 题（完成 {summary['completed']} / 失败 {summary['failed']}）")
    print(f"严格 EA {_fmt(summary.get('strict_ea'))} {_fmt_ci(ci95.get('strict_ea'))}  "
          f"语义 EA {_fmt(summary.get('semantic_ea'))} {_fmt_ci(ci95.get('semantic_ea'))}  "
          f"差值 {_fmt(summary.get('ea_diff_pp'), 2)}pp  date_format {summary.get('date_format_count')}")
    print(f"行为符合率（逐轮）{_fmt(summary.get('behavior_rate_turns'))} "
          f"{_fmt_ci(ci95.get('behavior_turns'))}  "
          f"（Final/题）{_fmt(summary['behavior_case']['rate'])} "
          f"{_fmt_ci(summary['behavior_case'].get('ci95'))}")
    for behavior in ("default", "clarify", "no_data", "non_sql"):
        stats = summary.get(behavior) or {}
        if behavior == "default":
            print(f"  default {stats.get('ok', 0)}/{stats.get('expected_default', 0)}="
                  f"{_fmt(stats.get('rate'))}")
        elif behavior == "clarify":
            print(f"  clarify {stats.get('true_positive', 0)}/{stats.get('expected_clarify', 0)}="
                  f"{_fmt(stats.get('trigger_accuracy'))}  over={stats.get('over_clarification', 0)}")
        elif behavior == "no_data":
            print(f"  no_data {stats.get('true_positive', 0)}/{stats.get('expected_no_data', 0)}="
                  f"{_fmt(stats.get('accuracy'))}")
        else:
            print(f"  non_sql TP={stats.get('true_positive', 0)}/{stats.get('expected_non_sql', 0)} "
                  f"P/R={_fmt(stats.get('precision'))}/{_fmt(stats.get('recall'))} "
                  f"false={stats.get('false_intercept', 0)}")
    multi = summary.get("multi_turn") or {}
    print(f"多轮 Turn1 {_fmt(multi.get('turn1_rate'))}  Final {_fmt(multi.get('final_rate'))}  "
          f"平均轮数 {_fmt(multi.get('avg_turns'), 2)}")
    print(f"P@k {_fmt(summary.get('precision_at_k'))}  CP {_fmt(summary.get('context_table_precision'))}  "
          f"Schema Token {_fmt(summary.get('avg_schema_token'), 1)}  "
          f"Token/query {_fmt(tokens.get('token_per_query'), 1)}  "
          f"LLM calls {_fmt(tokens.get('llm_calls_mean'), 2)}  "
          f"router calls {_fmt(router.get('calls_mean'), 2)}")
    print(f"延迟 mean {_fmt(latency.get('mean'), 1)}ms  P50 {_fmt(latency.get('p50'), 1)}ms  "
          f"P95 {_fmt(latency.get('p95'), 1)}ms  P99 {_fmt(latency.get('p99'), 1)}ms")
    errors = summary.get("errors") or {}
    print(f"执行错误 graph={errors.get('graph_error_turns', 0)} "
          f"exec={errors.get('predicted_exec_error_turns', 0)}  "
          f"违规执行={errors.get('forbidden_execution_turns', 0)}")
    print(f"报告: {json_path}")
    print(f"      {md_path}")
    if doc_path is not None:
        print(f"      {doc_path}")
    print("=" * 72)


# ---------------------------------------------------------------------------
# 主流程
# ---------------------------------------------------------------------------
async def run(args: argparse.Namespace) -> int:
    # T12：语义指标上下文注入 on/off 消融（CLI 仅本次运行生效，不改配置文件）
    if getattr(args, "semantic_metrics", None) == "off":
        app_config.ablation.skip_semantic_metric_context = True
    elif getattr(args, "semantic_metrics", None) == "on":
        app_config.ablation.skip_semantic_metric_context = False
    # T18：generate_sql 示例组件 A/B（CLI 仅本次运行生效，不改配置文件）
    if getattr(args, "prompt_examples", None) == "baseline":
        app_config.ablation.skip_prompt_examples = True
    elif getattr(args, "prompt_examples", None) == "examples":
        app_config.ablation.skip_prompt_examples = False
    if args.split in HOLDOUT_SPLITS and not args.allow_holdout:
        print(f"[FAIL] --split {args.split} 包含 C5 holdout30，必须显式提供 --allow-holdout"
              f"（C5-2 不得运行 holdout）", file=sys.stderr)
        return 2
    if args.split in HOLDOUT_SPLITS:
        print("[WARN] 显式启用 C5 holdout30：holdout 只允许一次，且结果不得用于回改", file=sys.stderr)

    dataset_path = _resolve_path(args.dataset, PROJECT_ROOT)
    if not dataset_path.exists():
        print(f"[FAIL] 数据集不存在: {dataset_path}", file=sys.stderr)
        return 2
    dataset_sha256 = _sha256(dataset_path)

    split_file_path = _resolve_path(args.split_file, PROJECT_ROOT)
    if not split_file_path.exists():
        print(f"[FAIL] 划分文件不存在: {split_file_path}", file=sys.stderr)
        return 2
    split_data = json.loads(split_file_path.read_text(encoding="utf-8"))
    split_sha256 = _sha256(split_file_path)
    expected_sha = split_data.get("dataset_sha256")
    if expected_sha and expected_sha != dataset_sha256:
        print(f"[FAIL] 划分文件 dataset_sha256 与当前数据集不一致：\n"
              f"  split_file: {expected_sha}\n  dataset:    {dataset_sha256}", file=sys.stderr)
        return 2

    split_key = SPLIT_KEYS.get(args.split)
    allowed_ids: set[str] | None = None
    holdout_ids = set(split_data.get("holdout") or [])
    if split_key is not None:
        allowed_ids = set(split_data.get(split_key) or [])
        if not allowed_ids:
            print(f"[FAIL] 划分文件缺少 {split_key} 题号列表: {split_file_path}", file=sys.stderr)
            return 2

    records = _load_dataset(dataset_path)
    index = {record["id"]: record for record in records}
    selected = [record for record in records
                if allowed_ids is None or record["id"] in allowed_ids]

    if args.split not in HOLDOUT_SPLITS:
        leaked = [record["id"] for record in selected if record["id"] in holdout_ids]
        if leaked:
            print(f"[FAIL] split={args.split} 误含 C5 holdout 题号: {leaked}", file=sys.stderr)
            return 2

    if args.ids:
        wanted = [item.strip() for item in args.ids.split(",") if item.strip()]
        missing = [item for item in wanted if item not in index]
        if missing:
            print(f"[FAIL] 数据集中不存在题号: {missing}", file=sys.stderr)
            return 2
        selected_ids = {record["id"] for record in selected}
        out_of_split = [item for item in wanted if item not in selected_ids]
        if out_of_split:
            print(f"[WARN] 题号不在 split={args.split} 范围内，已跳过: {out_of_split}", file=sys.stderr)
        selected = [index[item] for item in wanted if item in selected_ids]
    if args.limit is not None:
        selected = selected[:args.limit]
    if not selected:
        print(f"[FAIL] split={args.split} 过滤后没有可评测题目", file=sys.stderr)
        return 2

    request_id_ctx_var.set("eval_C5")
    qdrant_client_manager.init()
    embedding_client_manager.init()
    meta_client_manager.init()
    dw_client_manager.init()
    es_client = AsyncElasticsearch(hosts=[args.es_url])

    repos = {
        "metric_qdrant_repository": MetricQdrantRepository(qdrant_client_manager.client),
        "column_qdrant_repository": ColumnQdrantRepository(qdrant_client_manager.client),
        "value_es_repository": ValueESRepository(es_client),
        "embedding_client": embedding_client_manager.client,
    }

    started_at = datetime.now()
    cases: list[dict[str, Any]] = []
    try:
        print(f"[C5 eval] split={args.split} 共 {len(selected)} 题，单轮超时 {args.timeout}s，"
              f"ES={args.es_url}", flush=True)
        for position, case in enumerate(selected, start=1):
            print(f"  ({position}/{len(selected)}) {case['id']} [{case.get('case_type')}] "
                  f"{case['question']}", flush=True)
            result = await run_case(case, repos, args.timeout)
            cases.append(result)
            print(
                f"      behavior={result['final_behavior']} expected={result['expected_behavior']} "
                f"ea={_fmt(result['strict_ea'])} sem={_fmt(result['semantic_ea'])} "
                f"final_ok={_fmt(result['behavior_ok'])} failure={result['failure_type']} "
                f"turns={result['turns_total']} latency={_fmt(result['latency_ms'], 1)}ms "
                f"tokens={result['tokens']['total_tokens']} calls={result['tokens']['llm_calls']}",
                flush=True,
            )
    finally:
        try:
            await es_client.close()
        except Exception:  # noqa: BLE001
            pass
        for closer in (dw_client_manager.close, meta_client_manager.close,
                       qdrant_client_manager.close):
            try:
                await closer()
            except Exception:  # noqa: BLE001
                pass

    finished_at = datetime.now()
    summary = build_summary(cases)

    config_path = PROJECT_ROOT / "conf" / "app_config.yaml"
    config_sha256 = _sha256(config_path) if config_path.exists() else None
    effective_config = _effective_config()
    code_hash = compute_code_hash(PROJECT_ROOT)
    config_hash = compute_config_hash(config_sha256, effective_config)
    crawler_manifest = crawler_manifest_info(PROJECT_ROOT)
    lock_path = _resolve_path(getattr(args, "version_lock", DEFAULT_VERSION_LOCK), PROJECT_ROOT)
    c5_lock = _c5_lock_check(config_sha256 or "", dataset_sha256, split_sha256, lock_path)

    stamp = finished_at.strftime("%Y%m%d_%H%M%S")
    out_dir = _resolve_path(args.out_dir, PROJECT_ROOT)
    out_dir.mkdir(parents=True, exist_ok=True)
    json_path = out_dir / f"{args.tag}_{stamp}.json"
    md_path = out_dir / f"{args.tag}_{stamp}.md"

    repro_parts = [".venv/Scripts/python.exe eval/run_eval_C5.py",
                   f"--split {args.split}", f"--tag {args.tag}", f"--es-url {args.es_url}"]
    if args.dataset != DEFAULT_DATASET:
        repro_parts.append(f"--dataset {args.dataset}")
    if args.split_file != DEFAULT_SPLIT_FILE:
        repro_parts.append(f"--split-file {args.split_file}")
    if getattr(args, "version_lock", DEFAULT_VERSION_LOCK) != DEFAULT_VERSION_LOCK:
        repro_parts.append(f"--version-lock {args.version_lock}")
    if args.allow_holdout:
        repro_parts.append("--allow-holdout")
    if args.ids:
        repro_parts.append(f"--ids {args.ids}")
    if args.limit is not None:
        repro_parts.append(f"--limit {args.limit}")
    if args.timeout != 180.0:
        repro_parts.append(f"--timeout {args.timeout}")
    if getattr(args, "prompt_examples", None):
        repro_parts.append(f"--prompt-examples {args.prompt_examples}")
    repro = " ".join(repro_parts)

    meta = {
        "tag": args.tag,
        "stage": "C5-2",
        "started_at": started_at.strftime("%Y-%m-%d %H:%M:%S"),
        "finished_at": finished_at.strftime("%Y-%m-%d %H:%M:%S"),
        "duration_s": round((finished_at - started_at).total_seconds(), 2),
        "split": args.split,
        "split_file": str(split_file_path),
        "split_sha256": split_sha256,
        "dataset_sha256": dataset_sha256,
        "dataset": {
            "path": str(dataset_path),
            "sha256": dataset_sha256,
            "count": len(records),
        },
        "selected_count": len(selected),
        "holdout_run": args.split in HOLDOUT_SPLITS,
        "allow_holdout": bool(args.allow_holdout),
        "c5_holdout_run": args.split in HOLDOUT_SPLITS,
        "rounds": 1,
        "timeout": args.timeout,
        "limit": args.limit,
        "ids_filter": args.ids,
        "model": app_config.llm.model_name,
        "db_dw": {"host": app_config.db_dw.host, "port": app_config.db_dw.port,
                  "database": app_config.db_dw.database},
        "db_meta": {"host": app_config.db_meta.host, "port": app_config.db_meta.port,
                    "database": app_config.db_meta.database},
        "es_url_effective": args.es_url,
        "es_url_config": f"http://{app_config.es.host}:{app_config.es.port}",
        "es_override_note": "ES 地址仅运行时以 --es-url 注入，未修改 conf/app_config.yaml",
        "services": {
            "qdrant": f"{app_config.qdrant.host}:{app_config.qdrant.port}",
            "es_config": f"{app_config.es.host}:{app_config.es.port}",
            "es_effective": args.es_url,
            "embedding": f"{app_config.embedding.host}:{app_config.embedding.port}",
        },
        "python": sys.version.split()[0],
        "versions": {
            "langgraph": _version_of("langgraph"),
            "langchain-core": _version_of("langchain-core"),
            "langchain": _version_of("langchain"),
        },
        "effective_config": effective_config,
        "overrides": {},
        "config_sha256": config_sha256,
        "config_hash": config_hash,
        "code_hash": code_hash,
        "crawler_manifest_sha256": crawler_manifest["sha256"],
        "crawler_manifest_path": crawler_manifest["path"],
        "crawler_manifest_exists": crawler_manifest["exists"],
        "c5_lock": c5_lock,
        "history_injection": True,
        "session_state": False,
        "behavior_layer": {
            "behavior_router": True,
            "no_data_check": True,
            "sql_output_guard": True,
            "clarifier": True,
            "session_state": False,
            "note": "多轮仍历史注入，不是 session/checkpointer",
        },
        "repro_command": repro,
    }

    payload = {"meta": meta, "summary": summary, "cases": cases}
    json_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2, default=str),
                         encoding="utf-8")
    md_path.write_text(render_markdown(meta, summary, cases), encoding="utf-8")

    doc_path: Path | None = None
    if (args.split == "C5_dev" and args.limit is None and not args.ids):
        # A08-011: 当前项目根内落盘，避免旧 4_eval 绝对布局写到项目外
        doc_dir = PROJECT_ROOT / "eval" / "reports"
        doc_dir.mkdir(parents=True, exist_ok=True)
        doc_path = doc_dir / "C5_dev报告.md"
        doc_path.write_text(render_markdown(meta, summary, cases, for_doc=True), encoding="utf-8")

    _print_summary(summary, json_path, md_path, doc_path)
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="C5 行为层 dev/holdout 评测 runner")
    parser.add_argument("--dataset", default=DEFAULT_DATASET, help="C5 数据集 JSONL 路径")
    parser.add_argument("--split", default="C5_dev",
                        choices=("C5_dev", "C5_holdout30", "C5_v2_holdout", "all"),
                        help="评测划分（默认 C5_dev）")
    parser.add_argument("--split-file", default=DEFAULT_SPLIT_FILE, help="C5 dev/holdout 划分文件路径")
    parser.add_argument("--version-lock", default=DEFAULT_VERSION_LOCK,
                        help=f"版本锁文件路径（默认 {DEFAULT_VERSION_LOCK}；C5 v2 holdout 使用 eval/C5_V2_VERSION_LOCK.json）")
    parser.add_argument("--allow-holdout", action="store_true",
                        help="显式允许运行 C5_holdout30 / all（默认拒绝）")
    parser.add_argument("--tag", default=DEFAULT_TAG, help="报告标签")
    parser.add_argument("--es-url", default=DEFAULT_ES_URL,
                        help=f"ES 地址（默认 {DEFAULT_ES_URL}；不修改配置文件）")
    parser.add_argument("--limit", type=int, default=None, help="只跑前 N 题（调试）")
    parser.add_argument("--ids", default=None, help="只跑指定题号，逗号分隔，如 C5B033,C5B016")
    parser.add_argument("--timeout", type=float, default=180.0, help="单轮超时秒数")
    parser.add_argument("--out-dir", default=DEFAULT_OUT_DIR, help="报告输出目录")
    parser.add_argument("--semantic-metrics", choices=("on", "off"), default=None,
                        help="T12 语义指标上下文注入 on/off 消融（只影响本次运行）")
    parser.add_argument("--prompt-examples", choices=("baseline", "examples"), default=None,
                        help="T18 generate_sql 示例组件 A/B（baseline=去示例，examples=含示例；只影响本次运行）")
    return parser


def main() -> int:
    args = build_parser().parse_args()
    try:
        return asyncio.run(run(args))
    except KeyboardInterrupt:
        print("\n[中断] 用户取消", file=sys.stderr)
        return 130
    except Exception:  # noqa: BLE001
        traceback.print_exc()
        return 1


if __name__ == "__main__":
    sys.exit(main())
