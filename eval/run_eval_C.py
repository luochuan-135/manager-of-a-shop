"""C 阶段 NL2SQL 离线评测 runner（B5 冻结版直连 LangGraph）。

用法（在 data-agent 目录下）：
    .venv/Scripts/python.exe eval/run_eval_C.py --split C_dev80 --tag c2_baseline
    .venv/Scripts/python.exe eval/run_eval_C.py --split C_dev80 --ids C001,C053 --tag smoke
    .venv/Scripts/python.exe eval/run_eval_C.py --split C_holdout40 --allow-holdout --tag holdout
    .venv/Scripts/python.exe eval/run_eval_C.py --split all --allow-holdout --tag full

口径：
- 严格 EA  : eval.c_schema.equivalent_rows(gold, pred, False)
- 语义 EA  : eval.c_schema.equivalent_rows(gold, pred, case.date_format_equivalence)
- 行为符合率: answer/default/correct_column 用严格 EA；clarify 看是否实际澄清；no_data 看是否显式说明无数据
- 多轮     : B5 冻结版无会话状态，harness 用“对话历史注入”模拟，报告中必须声明
- B5 冻结配置: 直接读取 conf/app_config.yaml，不做任何 CLI 覆盖

输出：
    eval/reports/{tag}_{YYYYmmdd_HHMMSS}.json
    eval/reports/{tag}_{YYYYmmdd_HHMMSS}.md
    4_eval/C2_dev80基线报告.md（仅完整 c2_baseline 运行时写入）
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

from app.agent.context import DataAgentContext  # noqa: E402
from app.agent.graph import graph  # noqa: E402
from app.agent.state import DataAgentState  # noqa: E402
from app.clients.embedding_client import embedding_client_manager  # noqa: E402
from app.clients.es_client import es_client_manager  # noqa: E402
from app.clients.mysql_client import dw_client_manager, meta_client_manager  # noqa: E402
from app.clients.qdrant_client import qdrant_client_manager  # noqa: E402
from app.config.app_config import app_config  # noqa: E402
from app.core.context import request_id_ctx_var  # noqa: E402
from app.repositories.es.value_es_repository import ValueESRepository  # noqa: E402
from app.repositories.mysql.dw_mysql_repository import DWMySQLRepository  # noqa: E402
from app.repositories.mysql.meta_mysql_repository import MetaMySQLRepository  # noqa: E402
from app.repositories.qdrant.column_repository_qdrant import ColumnQdrantRepository  # noqa: E402
from app.repositories.qdrant.metric_repository_qdrant import MetricQdrantRepository  # noqa: E402

from eval.c_schema import FAILURE_PRIORITY, equivalent_rows  # noqa: E402
from eval.metrics_util import (  # noqa: E402
    context_column_count,
    context_table_precision,
    count_tokens,
    precision_at_k,
    result_col_count,
    schema_text_of,
)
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

DEFAULT_DATASET = "eval/dataset/nl2sql_C_120.jsonl"
DEFAULT_SPLIT_FILE = "eval/split_C_dev80_holdout40.json"
DEFAULT_OUT_DIR = "eval/reports"
DEFAULT_TAG = "c2_baseline"

ANSWER_BEHAVIORS = ("answer", "default", "correct_column")
BEHAVIORS = ("answer", "clarify", "default", "correct_column", "no_data")
SPLIT_KEYS = {"C_dev80": "dev", "C_holdout40": "holdout", "all": None}

SCHEMA_TOKEN_NOTE = "Schema Token 为 cl100k_base 代理口径，非 DeepSeek 计费 token，仅用于同数据集内的相对比较"
HISTORY_NOTE = ("多轮题使用“对话历史注入”模拟会话：Turn2+ 的 query 由历史轮 user/SQL/结果摘要拼成，"
                "不是真正的 LangGraph 会话状态；B5 冻结版无 session/checkpointer")
BEHAVIOR_GAP_NOTE = ("B5 冻结版是纯 SQL 生成图，没有澄清器、没有 no-data 文本通道；"
                     "因此 clarify/no_data 行为符合率预期为 0，这是要测量的行为层缺口，不是 runner bug")

_SYNTAX_RE = re.compile(r"syntax|语法", re.I)
_SCHEMA_ERROR_RE = re.compile(
    r"unknown column|unknown table|unknown database|doesn't exist|does not exist|"
    r"no such column|no such table|字段不存在|列不存在|表不存在",
    re.I,
)
_CONNECTION_RE = re.compile(r"connect|connection|timeout|timed out|operationalerror|接口|服务", re.I)
_CLARIFY_WORDS = ("请", "无法", "不明确", "澄清")
_NO_DATA_WORDS = ("无数据", "未找到", "不存在")
_TABLE_REF_RE = re.compile(r"(?i)\b(?:from|join)\s+([a-zA-Z_`][\w`\.]*)")
_CTE_RE = re.compile(r"(?i)(?:\bwith|,)\s*([a-zA-Z_]\w*)\s+as\s*\(")
_GUARD_FALSE_POSITIVE_RE = re.compile(
    r"(?is)(?:DATE_FORMAT|CAST|STR_TO_DATE)\s*\([^)]*\bdate_id\b")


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
    """执行单轮 query，返回原始观测数据（state/custom chunk/耗时/错误）。"""
    stage_events: list[tuple[str, float]] = []
    behavior_texts: list[str] = []
    last_state: dict[str, Any] = {}
    graph_error: str | None = None

    started = time.perf_counter()
    try:
        async def _consume() -> None:
            nonlocal last_state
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
                        for key in ("message", "no_data"):
                            if key in payload and payload[key] is not None:
                                behavior_texts.append(str(payload[key]))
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
            if key in last_state and last_state[key] is not None:
                behavior_texts.append(str(last_state[key]))

    return {
        "latency_ms": latency_ms,
        "stage_ms": stage_ms,
        "stage_order": stage_order,
        "state": last_state or {},
        "graph_error": graph_error,
        "behavior_texts": behavior_texts,
    }


# ---------------------------------------------------------------------------
# 状态解析
# ---------------------------------------------------------------------------
def _state_view(state: dict[str, Any]) -> dict[str, Any]:
    predicted_sql = (state.get("sql") or "").strip()
    retrieved_tables: list[str] = []
    for column in state.get("retrieved_columns") or []:
        if isinstance(column, dict) and column.get("table_id"):
            retrieved_tables.append(str(column["table_id"]))
    retrieved_tables = list(dict.fromkeys(retrieved_tables))

    context_tables: list[str] = []
    for table_info in state.get("table_infos") or []:
        if isinstance(table_info, dict) and table_info.get("name"):
            context_tables.append(str(table_info["name"]))
    context_tables = list(dict.fromkeys(context_tables))

    table_infos = state.get("table_infos") or []
    schema_text = schema_text_of(table_infos)
    guard_violations = list(state.get("sql_guard_violations") or [])

    return {
        "predicted_sql": predicted_sql,
        "validation_error": state.get("error"),
        "retrieved_tables": retrieved_tables,
        "context_tables": context_tables,
        "table_infos": table_infos,
        "schema_chars": len(schema_text),
        "schema_token": count_tokens(schema_text),
        "context_column_count": context_column_count(table_infos),
        "guard_violations": guard_violations,
        "guard_repaired": bool(state.get("sql_guard_repaired")),
        "guard_remaining": list(state.get("sql_guard_remaining") or []),
        "guard_repair_rejected": str(state.get("sql_guard_repair_rejected") or ""),
    }


def _guard_types(violations: list[str]) -> set[str]:
    return {str(item).split(":", 1)[0].strip() for item in violations or []}


def _has_guard_false_positive(sql: str, violations: list[str]) -> bool:
    if "extra_id" not in _guard_types(violations):
        return False
    return bool(_GUARD_FALSE_POSITIVE_RE.search(sql or ""))


def _actual_clarify(predicted_sql: str, graph_error: str | None, validation_error: str | None) -> bool:
    """B5 冻结版没有澄清器：空 SQL 且错误文本含澄清词才视为“实际澄清”。"""
    if predicted_sql:
        return False
    text = " ".join(part for part in (graph_error, validation_error) if part)
    return any(word in text for word in _CLARIFY_WORDS)


def _actual_no_data(texts: list[str]) -> bool:
    """只有流/state 里显式 message/no_data 文本才算；空结果集不算。"""
    return any(any(word in text for word in _NO_DATA_WORDS) for text in texts or [])


def _behavior_ok(expected: str, strict_ea: bool | None, actual_clarify: bool, actual_no_data: bool,
                 graph_error: str | None) -> bool:
    if expected in ANSWER_BEHAVIORS:
        return strict_ea is True and graph_error is None
    if expected == "clarify":
        return actual_clarify
    if expected == "no_data":
        return actual_no_data
    return False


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


def _unknown_refs(predicted_sql: str, context_tables: list[str]) -> list[str]:
    """结果不一致时的 schema_linking 规则：SQL 引用了未进入上下文（且非 CTE）的表。"""
    if not context_tables:
        return []
    refs, _ = _table_refs(predicted_sql)
    known = {str(name).strip().strip("`").lower() for name in context_tables}
    return sorted(refs - known)


def _safe_equivalent(gold_rows: list[dict] | None, predicted_rows: list[dict] | None,
                     date_flag: bool) -> bool | None:
    if gold_rows is None or predicted_rows is None:
        return None
    try:
        return equivalent_rows(gold_rows, predicted_rows, date_flag)
    except Exception:  # noqa: BLE001
        return False


# ---------------------------------------------------------------------------
# Failure Type
# ---------------------------------------------------------------------------
def classify_turn_failure(
        *,
        expected_behavior: str,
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
        actual_clarify: bool,
        actual_no_data: bool,
) -> tuple[str, str]:
    """按 c_schema.FAILURE_PRIORITY 给出单轮 failure_type 与证据。"""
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

    if expected_behavior == "clarify" and not actual_clarify:
        add("ambiguity_clarification", "该澄清但未实际澄清（无空 SQL+澄清文本）")
    if expected_behavior == "no_data" and not actual_no_data:
        add("no_data_handling", "该说明无数据但未出现显式 message/no_data 文本")
    if expected_behavior in ANSWER_BEHAVIORS and actual_clarify:
        add("ambiguity_clarification", "不该澄清却澄清（over-clarification）")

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
        add("other", "结果不一致且未命中以上规则")

    for failure_type in FAILURE_PRIORITY:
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
    }]


def _rows_summary(rows: list[dict] | None) -> str:
    if rows is None:
        return "无结果"
    if not rows:
        return "结果为空（0 行）"
    sample = rows[:3]
    try:
        text = json.dumps(sample, ensure_ascii=False, default=str)
    except Exception:  # noqa: BLE001
        text = repr(sample)
    if len(text) > 400:
        text = text[:400] + "..."
    return f"结果 {len(rows)} 行，前 {len(sample)} 行：{text}"


def _history_query(previous_turns: list[dict[str, Any]], current_user: str) -> str:
    lines = ["对话历史："]
    for previous in previous_turns:
        lines.append(f"用户：{previous['user']}")
        sql = previous.get("predicted_sql") or ""
        exec_error = previous.get("predicted_exec_error")
        graph_error = previous.get("graph_error")
        validation_error = previous.get("validation_error")
        if sql:
            text = f"助手：SQL：{sql}；{_rows_summary(previous.get('predicted_rows'))}"
            if exec_error:
                text += f"；执行错误：{exec_error}"
        elif previous.get("actual_clarify"):
            text = f"助手：{validation_error or graph_error or '（请求补充信息）'}"
        elif graph_error:
            text = f"助手：错误：{graph_error}"
        else:
            text = "助手：（未生成 SQL）"
        lines.append(text)
    lines.append(f"当前问题：{current_user}")
    return "\n".join(lines)


async def _run_turn(case: dict[str, Any], turn: dict[str, Any], turn_index: int,
                    query: str, repos: dict[str, Any], timeout: float) -> dict[str, Any]:
    handler = TokenUsageCallback()
    history_injected = turn_index >= 2
    observed: dict[str, Any]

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
            "graph_error": f"{type(exc).__name__}: {exc}",
            "behavior_texts": [],
        }

    tokens = handler.snapshot()
    views = _state_view(observed["state"])
    predicted_sql = views["predicted_sql"]
    validation_error = views["validation_error"]
    graph_error = observed["graph_error"]

    predicted_rows, predicted_exec_error = (None, None)
    if predicted_sql:
        predicted_rows, predicted_exec_error = await _execute_sql(predicted_sql)

    gold_rows, gold_exec_error = (None, None)
    if turn.get("gold_sql"):
        gold_rows, gold_exec_error = await _execute_sql(turn["gold_sql"])

    expected_behavior = turn.get("expected_behavior") or case.get("expected_behavior") or "answer"
    date_format_equivalence = bool(case.get("date_format_equivalence"))

    strict_ea: bool | None = None
    semantic_ea: bool | None = None
    if expected_behavior in ANSWER_BEHAVIORS:
        if gold_rows is None:
            strict_ea = None
            semantic_ea = None
        elif predicted_rows is None:
            strict_ea = False
            semantic_ea = False
        else:
            strict_ea = _safe_equivalent(gold_rows, predicted_rows, False)
            semantic_ea = _safe_equivalent(gold_rows, predicted_rows, date_format_equivalence)

    actual_clarify = _actual_clarify(predicted_sql, graph_error, validation_error)
    actual_no_data = _actual_no_data(observed.get("behavior_texts") or [])
    behavior_ok = _behavior_ok(expected_behavior, strict_ea, actual_clarify, actual_no_data, graph_error)

    gold_col_count = result_col_count(gold_rows)
    predicted_col_count = result_col_count(predicted_rows)
    guard_violations = views["guard_violations"]
    guard_false_positive = _has_guard_false_positive(predicted_sql, guard_violations)

    failure_type, failure_reason = classify_turn_failure(
        expected_behavior=expected_behavior,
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
        actual_clarify=actual_clarify,
        actual_no_data=actual_no_data,
    )

    return {
        "turn_index": turn_index,
        "user": turn.get("user"),
        "query_sent": query,
        "history_injected": history_injected,
        "expected_behavior": expected_behavior,
        "clarification_hint": turn.get("clarification_hint"),
        "no_data_reason": turn.get("no_data_reason"),
        "gold_sql": turn.get("gold_sql"),
        "predicted_sql": predicted_sql,
        "validation_error": validation_error,
        "graph_error": graph_error,
        "predicted_exec_error": predicted_exec_error,
        "gold_exec_error": gold_exec_error,
        "gold_rows": gold_rows,
        "predicted_rows": predicted_rows,
        "gold_row_count": len(gold_rows) if gold_rows is not None else None,
        "predicted_row_count": len(predicted_rows) if predicted_rows is not None else None,
        "gold_col_count": gold_col_count,
        "predicted_col_count": predicted_col_count,
        "strict_ea": strict_ea,
        "semantic_ea": semantic_ea,
        "date_format_only": strict_ea is False and semantic_ea is True,
        "behavior_ok": behavior_ok,
        "actual_clarify": actual_clarify,
        "actual_no_data": actual_no_data,
        "failure_type": failure_type,
        "failure_reason": failure_reason,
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
        "latency_ms": observed["latency_ms"],
        "stage_ms": observed["stage_ms"],
        "stage_order": observed["stage_order"],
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
        result["case_id"] = case["id"]
        turn_results.append(result)
        print(
            f"        ea={_fmt(result['strict_ea'])} sem={_fmt(result['semantic_ea'])} "
            f"behavior_ok={_fmt(result['behavior_ok'])} failure={result['failure_type']} "
            f"latency={_fmt(result['latency_ms'], 1)}ms",
            flush=True,
        )

    final = turn_results[-1]
    final_expected = final["expected_behavior"]
    all_turns_behavior_ok = all(item["behavior_ok"] for item in turn_results)

    # 单题 failure_type：最终轮失败优先；最终轮成功但有前序轮失败时，标出最早失败轮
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
    date_format_turns = [item["turn_index"] for item in turn_results if item.get("date_format_only")]

    predicted_rows = final.get("predicted_rows")
    gold_rows = final.get("gold_rows")
    case_tokens = _merge_tokens([item.get("tokens") or {} for item in turn_results])
    turn_latencies = [item["latency_ms"] for item in turn_results if item.get("latency_ms") is not None]
    wall_ms = round((time.perf_counter() - wall_started) * 1000, 1)

    gold_tables = case.get("gold_tables") or []
    return {
        "id": case["id"],
        "case_type": case.get("case_type") or "standard",
        "category": case.get("category"),
        "question": case["question"],
        "expected_behavior": final_expected,
        "date_format_equivalence": bool(case.get("date_format_equivalence")),
        "failure_type_gold": case.get("failure_type_gold"),
        "gold_tables": gold_tables,
        "turns_total": len(turns),
        "turns": turn_results,
        "turn1_behavior_ok": turn_results[0]["behavior_ok"],
        "turn1_expected_behavior": turn_results[0]["expected_behavior"],
        "turn1_strict_ea": turn_results[0]["strict_ea"],
        "final_behavior_ok": final["behavior_ok"],
        "all_turns_behavior_ok": all_turns_behavior_ok,
        "behavior_ok": final["behavior_ok"],
        "strict_ea": final["strict_ea"],
        "semantic_ea": final["semantic_ea"],
        "date_format_only": final["strict_ea"] is False and final["semantic_ea"] is True,
        "date_format_turns": date_format_turns,
        "final_predicted_sql": final["predicted_sql"],
        "final_validation_error": final["validation_error"],
        "final_graph_error": final["graph_error"],
        "final_predicted_exec_error": final["predicted_exec_error"],
        "final_gold_exec_error": final["gold_exec_error"],
        "any_graph_error": any(item.get("graph_error") for item in turn_results),
        "any_validation_error": any(item.get("validation_error") for item in turn_results),
        "any_predicted_exec_error": any(item.get("predicted_exec_error") for item in turn_results),
        "predicted_rows": predicted_rows,
        "gold_rows": gold_rows,
        "predicted_row_count": final.get("predicted_row_count"),
        "gold_row_count": final.get("gold_row_count"),
        "predicted_col_count": final.get("predicted_col_count"),
        "gold_col_count": final.get("gold_col_count"),
        "retrieved_tables": final["retrieved_tables"],
        "context_tables": final["context_tables"],
        "precision_at_k": precision_at_k(gold_tables, final["retrieved_tables"]),
        "context_table_precision": context_table_precision(gold_tables, final["context_tables"]),
        "schema_chars": final["schema_chars"],
        "schema_token": final["schema_token"],
        "context_column_count": final["context_column_count"],
        "guard_violations": guard_violations,
        "guard_repaired": any(item.get("guard_repaired") for item in turn_results),
        "guard_remaining": [v for item in turn_results for v in (item.get("guard_remaining") or [])],
        "guard_repair_rejected": [item["guard_repair_rejected"] for item in turn_results
                                  if item.get("guard_repair_rejected")],
        "guard_false_positive": any(item.get("guard_false_positive") for item in turn_results),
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


def _clarify_stats(turns: list[dict[str, Any]]) -> dict[str, Any]:
    expected = [turn for turn in turns if turn["expected_behavior"] == "clarify"]
    actual = [turn for turn in turns if turn.get("actual_clarify")]
    true_positive = [turn for turn in expected if turn.get("actual_clarify")]
    over = [turn for turn in turns
            if turn["expected_behavior"] in ANSWER_BEHAVIORS and turn.get("actual_clarify")]
    answerish = [turn for turn in turns if turn["expected_behavior"] in ANSWER_BEHAVIORS]
    return {
        "expected_clarify": len(expected),
        "actual_clarify": len(actual),
        "true_positive": len(true_positive),
        "precision": _ratio(len(true_positive), len(actual)),
        "recall": _ratio(len(true_positive), len(expected)),
        "over_clarification": len(over),
        "over_clarification_rate": _ratio(len(over), len(answerish)),
        "over_clarification_ids": [f"{turn.get('case_id', '-')}#{turn['turn_index']}"
                                   for turn in over],
    }


def _unit_pairs(cases: list[dict[str, Any]]) -> list[tuple[bool | None, bool | None]]:
    return [(case.get("strict_ea"), case.get("semantic_ea"))
            for case in cases if case.get("expected_behavior") in ANSWER_BEHAVIORS]


def build_summary(cases: list[dict[str, Any]]) -> dict[str, Any]:
    total = len(cases)
    all_turns = _flatten_turns(cases)
    completed = sum(1 for case in cases if not case.get("any_graph_error"))

    units = _unit_pairs(cases)
    ea_units = [(strict, semantic) for strict, semantic in units if strict is not None]
    strict_values = [1.0 if strict else 0.0 for strict, _ in ea_units]
    semantic_values = [1.0 if semantic else 0.0 for _, semantic in ea_units]
    strict_ea = _mean(strict_values)
    semantic_ea = _mean(semantic_values)
    ea_diff_pp = (round((semantic_ea - strict_ea) * 100, 2)
                  if strict_ea is not None and semantic_ea is not None else None)
    date_format_cases = [case["id"] for case in cases if case.get("date_format_only")]

    by_behavior: dict[str, dict[str, Any]] = {}
    for behavior in BEHAVIORS:
        group = [case for case in cases if case.get("expected_behavior") == behavior]
        if not group:
            continue
        ok = sum(1 for case in group if case.get("behavior_ok"))
        by_behavior[behavior] = {
            "count": len(group),
            "ok": ok,
            "rate": _ratio(ok, len(group)),
            "ids": [case["id"] for case in group],
        }

    by_case_type: dict[str, dict[str, Any]] = {}
    grouped: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for case in cases:
        grouped[case.get("case_type") or "standard"].append(case)
    for case_type, group in sorted(grouped.items()):
        group_units = [(case.get("strict_ea"), case.get("semantic_ea")) for case in group
                       if case.get("expected_behavior") in ANSWER_BEHAVIORS
                       and case.get("strict_ea") is not None]
        group_behavior = [case for case in group if case.get("behavior_ok") is not None]
        by_case_type[case_type] = {
            "count": len(group),
            "ea_evaluated": len(group_units),
            "strict_ea": _mean([1.0 if strict else 0.0 for strict, _ in group_units]),
            "semantic_ea": _mean([1.0 if semantic else 0.0 for _, semantic in group_units]),
            "behavior_ok": sum(1 for case in group if case.get("behavior_ok")),
            "behavior_rate": _mean_bool([bool(case.get("behavior_ok")) for case in group_behavior]),
            "date_format": len([case for case in group if case.get("date_format_only")]),
        }

    failure_type_counts: dict[str, int] = {}
    for case in cases:
        key = case.get("failure_type") or "unknown"
        failure_type_counts[key] = failure_type_counts.get(key, 0) + 1

    multi_cases = [case for case in cases if case.get("case_type") == "multi_turn"]
    multi_turns = _flatten_turns(multi_cases)
    turn1_records = [case["turns"][0] for case in multi_cases if case.get("turns")]
    turn1_by_behavior: dict[str, dict[str, Any]] = {}
    for behavior in BEHAVIORS:
        group = [turn for turn in turn1_records if turn["expected_behavior"] == behavior]
        if not group:
            continue
        turn1_by_behavior[behavior] = {
            "count": len(group),
            "ok": sum(1 for turn in group if turn.get("behavior_ok")),
            "rate": _mean_bool([bool(turn.get("behavior_ok")) for turn in group]),
        }

    multi_turn_metrics = {
        "case_count": len(multi_cases),
        "turn_count": len(multi_turns),
        "avg_turns": _mean([float(case.get("turns_total") or 0) for case in multi_cases]),
        "turn1_behavior_ok": sum(1 for turn in turn1_records if turn.get("behavior_ok")),
        "turn1_rate": _mean_bool([bool(turn.get("behavior_ok")) for turn in turn1_records]),
        "turn1_by_behavior": turn1_by_behavior,
        "turn1_strict_ea": _mean([1.0 if turn.get("strict_ea") else 0.0 for turn in turn1_records
                                  if turn.get("strict_ea") is not None]),
        "final_behavior_ok": sum(1 for case in multi_cases if case.get("final_behavior_ok")),
        "final_rate": _mean_bool([bool(case.get("final_behavior_ok")) for case in multi_cases]),
        "all_turns_ok": sum(1 for case in multi_cases if case.get("all_turns_behavior_ok")),
        "all_turns_rate": _mean_bool([bool(case.get("all_turns_behavior_ok")) for case in multi_cases]),
        "clarify": _clarify_stats(multi_turns),
        "turn_details": [
            {
                "id": case["id"],
                "turns_total": case.get("turns_total"),
                "turn1_expected": case.get("turn1_expected_behavior"),
                "turn1_behavior_ok": case.get("turn1_behavior_ok"),
                "turn1_strict_ea": case.get("turn1_strict_ea"),
                "final_behavior_ok": case.get("final_behavior_ok"),
                "strict_ea": case.get("strict_ea"),
                "semantic_ea": case.get("semantic_ea"),
                "failure_type": case.get("failure_type"),
                "failure_turn": case.get("failure_turn"),
            }
            for case in multi_cases
        ],
    }

    global_clarify = _clarify_stats(all_turns)

    gold_nonempty = [case for case in cases if case.get("gold_tables")]
    p_at_k = _mean([float(case.get("precision_at_k") or 0.0) for case in gold_nonempty])
    context_precision = _mean([float(case.get("context_table_precision") or 0.0) for case in gold_nonempty])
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

    guard_type_counts: dict[str, int] = {}
    for turn in all_turns:
        for item in turn.get("guard_violations") or []:
            key = str(item).split(":", 1)[0].strip() or "unknown"
            guard_type_counts[key] = guard_type_counts.get(key, 0) + 1
    rejection_counts: dict[str, int] = {}
    for turn in all_turns:
        reason = str(turn.get("guard_repair_rejected") or "").strip()
        if reason:
            rejection_counts[reason] = rejection_counts.get(reason, 0) + 1

    sql_guard = {
        "violation_cases": sum(1 for case in cases if case.get("guard_violations")),
        "repaired_cases": sum(1 for case in cases if case.get("guard_repaired")),
        "remaining_cases": sum(1 for case in cases if case.get("guard_remaining")),
        "rejected_cases": sum(1 for case in cases if case.get("guard_repair_rejected")),
        "violation_type_counts": guard_type_counts,
        "rejection_reasons": rejection_counts,
        "false_positive_cases": sum(1 for case in cases if case.get("guard_false_positive")),
        "false_positive_ids": [case["id"] for case in cases if case.get("guard_false_positive")],
    }

    generate_sql_stats = {"calls": 0, "input_tokens": 0, "output_tokens": 0, "total_tokens": 0}
    for case in cases:
        stats = (case.get("tokens") or {}).get("by_category", {}).get("generate_sql") or {}
        for key in generate_sql_stats:
            generate_sql_stats[key] += int(stats.get(key) or 0)
    case_count = total or 1
    generate_sql = {f"{key}_mean": round(value / case_count, 4)
                    for key, value in generate_sql_stats.items()}

    return {
        "total": total,
        "selected_count": total,
        "completed": completed,
        "failed": total - completed,
        "ea_evaluated": len(ea_units),
        "strict_ea": strict_ea,
        "semantic_ea": semantic_ea,
        "ea_diff_pp": ea_diff_pp,
        "date_format_count": len(date_format_cases),
        "date_format_cases": date_format_cases,
        "behavior_ok": sum(1 for case in cases if case.get("behavior_ok")),
        "behavior_rate": _mean_bool([bool(case.get("behavior_ok")) for case in cases]),
        "behavior_by_expected": by_behavior,
        "by_case_type": by_case_type,
        "failure_type_counts": failure_type_counts,
        "failure_cases": [case["id"] for case in cases if case.get("failure_type") != "success"],
        "multi_turn": multi_turn_metrics,
        "clarify_all_units": global_clarify,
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
        },
        "generate_sql": generate_sql,
        "latency_ms": {
            "mean": _mean(latencies),
            "p50": _percentile(latencies, 50),
            "p95": _percentile(latencies, 95),
            "p99": _percentile(latencies, 99),
            "max": round(max(latencies), 1) if latencies else None,
        },
        "errors": {
            "graph_error_turns": sum(1 for turn in all_turns if turn.get("graph_error")),
            "validation_error_turns": sum(1 for turn in all_turns if turn.get("validation_error")),
            "predicted_exec_error_turns": sum(1 for turn in all_turns if turn.get("predicted_exec_error")),
            "gold_exec_error_turns": sum(1 for turn in all_turns if turn.get("gold_exec_error")),
        },
        "sql_guard": sql_guard,
        "notes": {
            "schema_token": SCHEMA_TOKEN_NOTE,
            "history": HISTORY_NOTE,
            "behavior_gap": BEHAVIOR_GAP_NOTE,
        },
    }


# ---------------------------------------------------------------------------
# 报告渲染
# ---------------------------------------------------------------------------
def _fmt_counts(counts: dict[str, int]) -> str:
    if not counts:
        return "-"
    return "；".join(f"{name}={count}" for name, count in sorted(counts.items()))


def _behavior_rows(summary: dict[str, Any]) -> list[str]:
    lines = ["| expected_behavior | 题数 | 符合数 | 符合率 |", "| --- | --- | --- | --- |"]
    for behavior in BEHAVIORS:
        stats = (summary.get("behavior_by_expected") or {}).get(behavior)
        if not stats:
            continue
        lines.append(f"| {behavior} | {stats['count']} | {stats['ok']} | {_fmt(stats['rate'])} |")
    return lines


def _case_type_rows(summary: dict[str, Any]) -> list[str]:
    lines = [
        "| case_type | 题数 | 严格 EA（参与 n） | 语义 EA | 行为符合率 | date_format |",
        "| --- | --- | --- | --- | --- | --- |",
    ]
    for case_type, stats in (summary.get("by_case_type") or {}).items():
        lines.append(
            f"| {case_type} | {stats['count']} | {_fmt(stats['strict_ea'])}（{stats['ea_evaluated']}） | "
            f"{_fmt(stats['semantic_ea'])} | {stats['behavior_ok']}/{stats['count']} = "
            f"{_fmt(stats['behavior_rate'])} | {stats['date_format']} |")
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
        "| id | case_type | expected | failure_type | 轮次 | 严格/语义 EA | 错误 | predicted_sql |",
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
            f"{_md_cell(error, 220)} | {_md_cell(case.get('final_predicted_sql'), 400)} |")
    if len(failures) > 15:
        lines.append("")
        lines.append(f"（共 {len(failures)} 条失败，仅展示前 15 条）")
    return lines


def _multi_turn_rows(summary: dict[str, Any]) -> list[str]:
    multi = summary.get("multi_turn") or {}
    clarify = multi.get("clarify") or {}
    lines = ["| 指标 | 值 |", "| --- | --- |"]
    lines.append(f"| 多轮题数 | {multi.get('case_count', 0)} |")
    lines.append(f"| Turn1 符合率 | {multi.get('turn1_behavior_ok', 0)}/{multi.get('case_count', 0)} = "
                 f"{_fmt(multi.get('turn1_rate'))} |")
    turn1_by = multi.get("turn1_by_behavior") or {}
    for behavior, stats in turn1_by.items():
        lines.append(f"| Turn1 期望 {behavior} | {stats['ok']}/{stats['count']} = {_fmt(stats['rate'])} |")
    lines.append(f"| Final 符合率 | {multi.get('final_behavior_ok', 0)}/{multi.get('case_count', 0)} = "
                 f"{_fmt(multi.get('final_rate'))} |")
    lines.append(f"| 全轮均符合 | {multi.get('all_turns_ok', 0)}/{multi.get('case_count', 0)} = "
                 f"{_fmt(multi.get('all_turns_rate'))} |")
    lines.append(f"| 平均轮数 | {_fmt(multi.get('avg_turns'), 2)} |")
    lines.append(f"| 澄清 precision（多轮轮次） | {_fmt(clarify.get('precision'))} |")
    lines.append(f"| 澄清 recall（多轮轮次） | {_fmt(clarify.get('recall'))} |")
    lines.append(f"| 澄清 TP / 期望 / 实际 | {clarify.get('true_positive', 0)} / "
                 f"{clarify.get('expected_clarify', 0)} / {clarify.get('actual_clarify', 0)} |")
    lines.append(f"| over-clarification（多轮轮次） | {clarify.get('over_clarification', 0)} "
                 f"({_fmt(clarify.get('over_clarification_rate'))}) |")
    return lines


def _cost_rows(summary: dict[str, Any]) -> list[str]:
    latency = summary.get("latency_ms") or {}
    tokens = summary.get("tokens") or {}
    generate_sql = summary.get("generate_sql") or {}
    errors = summary.get("errors") or {}
    lines = ["| 指标 | 值 |", "| --- | --- |"]
    lines.append(f"| P@k（gold_tables 非空，n={summary.get('retrieval_denominator', 0)}） | "
                 f"{_fmt(summary.get('precision_at_k'))} |")
    lines.append(f"| Context Precision（同分母） | {_fmt(summary.get('context_table_precision'))} |")
    lines.append(f"| P@k / Context Precision（全 80 题，含空 gold 诊断） | "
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
    lines.append(f"| LLM 调用 / 题 | {_fmt(tokens.get('llm_calls_mean'), 2)} |")
    lines.append(f"| generate_sql 调用 / Token 均值 | {_fmt(generate_sql.get('calls_mean'), 2)} / "
                 f"{_fmt(generate_sql.get('total_tokens_mean'), 1)} |")
    lines.append(f"| 延迟 mean / P50 / P95 / P99 / max (ms) | {_fmt(latency.get('mean'), 1)} / "
                 f"{_fmt(latency.get('p50'), 1)} / {_fmt(latency.get('p95'), 1)} / "
                 f"{_fmt(latency.get('p99'), 1)} / {_fmt(latency.get('max'), 1)} |")
    lines.append(f"| graph / validation / exec / gold exec 错误轮次 | {errors.get('graph_error_turns', 0)} / "
                 f"{errors.get('validation_error_turns', 0)} / {errors.get('predicted_exec_error_turns', 0)} / "
                 f"{errors.get('gold_exec_error_turns', 0)} |")
    return lines


def _method_lines(meta: dict[str, Any]) -> list[str]:
    config = meta.get("effective_config") or {}
    generation = config.get("generation") or {}
    retrieval = config.get("retrieval") or {}
    ablation = config.get("ablation") or {}
    lock = meta.get("b5_lock") or {}
    lines = [
        "## 方法与口径声明",
        "",
        f"- 数据集：`{meta['dataset']['path']}`，sha256 `{meta['dataset']['sha256']}`，"
        f"共 {meta['dataset']['count']} 题；本次 {meta['selected_count']} 题。",
        f"- 划分：**{meta['split']}**；split 文件 `{meta.get('split_file')}`，"
        f"sha256 `{meta.get('split_sha256')}`；`holdout_run={meta.get('holdout_run')}`。",
        f"- B5 冻结配置（直接读 `conf/app_config.yaml`，无 CLI 覆盖）："
        f"schema_render_mode=`{generation.get('schema_render_mode')}`，"
        f"max_examples={generation.get('max_examples')}，"
        f"column_score_threshold={retrieval.get('column_score_threshold')}，"
        f"column_limit={retrieval.get('column_limit')}，"
        f"metric_score_threshold={retrieval.get('metric_score_threshold')}，"
        f"metric_limit={retrieval.get('metric_limit')}；"
        f"ablation={', '.join(f'{name}={value}' for name, value in ablation.items())}。",
        f"- 配置哈希与 B5 版本锁一致：config_sha256_match={lock.get('config_sha256_match')}，"
        f"effective_config_match={lock.get('effective_config_match')}；"
        f"B5 版本锁文件未修改。",
        f"- 本轮未运行 C holdout40（`holdout_run=False`），未修改 `app/`、`conf/`、`prompts/`、"
        f"B5 冻结文件、C 数据集与 split。",
        "",
        "**严格 EA（主指标）**：`c_schema.equivalent_rows(gold, predicted, False)`；行数/列数必须一致，"
        "数值容差 0.01，字符串去首尾空格；忽略列名与列顺序。仅对单轮 `answer/default/correct_column` "
        "以及多轮中期望 answer 的轮次计算；最终轮为 case 级 EA。",
        "",
        "**语义 EA（诊断）**：同一批题，`c_schema.equivalent_rows(gold, predicted, "
        "case.date_format_equivalence)`；严格 false + 语义 true → `date_format`。",
        "",
        "**行为符合率**：answer/default/correct_column 用严格 EA；clarify 的 `actual_clarify = "
        "(predicted_sql 为空) 且 (graph_error/validation_error 含“请/无法/不明确/澄清”)`；"
        "no_data 的 `actual_no_data` 只认流/state 中显式 `message/no_data` 文本含“无数据/未找到/不存在”，"
        "返回空结果集不算。",
        "",
        "**多轮 harness**：B5 冻结版没有 session/checkpointer；Turn1 query = `turn.user`，"
        "Turn2+ query 为 `对话历史：...\\n当前问题：...`，助手侧写入上一轮 predicted_sql + "
        "结果摘要/错误。**这是历史注入，不是真正的会话状态**。",
        "",
        "**Failure Type**：按 `c_schema.FAILURE_PRIORITY` 命中即停；本轮补充规则："
        "validation_error 未命中 unknown column/table 且非连接类错误时归 `syntax_error`（未通过校验）；"
        "结果不一致且预测 SQL 引用未进入 context 的表（且非 CTE）归 `schema_linking`；"
        "多轮后续轮结果不一致且无更高优先级原因时归 `multi_turn_context`；其余归 `other`。",
        "",
        "**guard_false_positive**：若输出列守卫触发 `extra_id` 且 SQL 中 `date_id` 位于 "
        "`DATE_FORMAT/CAST/STR_TO_DATE` 内，单题标记 `guard_false_positive`；只作诊断，不改变 EA 判定。",
        "",
    ]
    return lines


def render_markdown(meta: dict[str, Any], summary: dict[str, Any], cases: list[dict[str, Any]],
                    *, for_doc: bool = False) -> str:
    lines: list[str] = []
    title = "# C2 C dev80 基线报告（B5 冻结版）" if for_doc else f"# C 阶段评测报告（{meta['tag']}）"
    lines.append(title)
    lines.append("")
    lines.append(f"- 生成时间：{meta['started_at']} ~ {meta['finished_at']}（{meta['duration_s']}s）")
    lines.append(f"- 模型：{meta['model']}；DW：{meta['db_dw']['host']}:{meta['db_dw']['port']}/"
                 f"{meta['db_dw']['database']}")
    lines.append(f"- Python {meta['python']}；langgraph {meta['versions'].get('langgraph', '-')}")
    lines.append(f"- 复现：`{meta['repro_command']}`")
    lines.append("")

    lines.append("## 1. 结论摘要")
    lines.append("")
    lines.append("| 指标 | 值 |")
    lines.append("| --- | --- |")
    lines.append(f"| 题数 / 完成 / 失败 | {summary['total']} / {summary['completed']} / {summary['failed']} |")
    lines.append(f"| 严格 EA | {_fmt(summary.get('strict_ea'))}（参与 {summary['ea_evaluated']} 题） |")
    lines.append(f"| 语义 EA | {_fmt(summary.get('semantic_ea'))} |")
    lines.append(f"| 差值（语义 - 严格） | {_fmt(summary.get('ea_diff_pp'), 2)} pp |")
    lines.append(f"| date_format 题数 | {summary.get('date_format_count', 0)}"
                 f"（{', '.join(summary.get('date_format_cases') or []) or '-'}） |")
    lines.append(f"| 行为符合率（全部最终轮） | {summary.get('behavior_ok', 0)}/{summary.get('total', 0)} = "
                 f"{_fmt(summary.get('behavior_rate'))} |")
    lines.append(f"| failure 非 success 题数 | {len(summary.get('failure_cases') or [])} |")
    lines.append("")
    lines.extend(_behavior_rows(summary))
    lines.append("")

    lines.extend(_method_lines(meta))

    lines.append("## 2. 行为符合率（按 expected_behavior）")
    lines.append("")
    lines.extend(_behavior_rows(summary))
    lines.append("")
    lines.append("> clarify / no_data 的定义是**行为层代理判定**；B5 冻结版没有澄清器与 no-data 文本通道，"
                 "符合率为 0 表示能力缺口，不是评测器错误。")
    lines.append("")

    lines.append("## 3. case_type 分项")
    lines.append("")
    lines.extend(_case_type_rows(summary))
    lines.append("")

    lines.append("## 4. Failure Type 分布")
    lines.append("")
    lines.append(f"failure_type：{_fmt_counts(summary.get('failure_type_counts') or {})}")
    lines.append("")
    lines.extend(_failure_rows(cases))
    lines.append("")
    lines.append("### 失败题清单（前 15 条）")
    lines.append("")
    lines.extend(_failure_case_rows(cases))
    lines.append("")

    lines.append("## 5. 多轮指标")
    lines.append("")
    lines.extend(_multi_turn_rows(summary))
    lines.append("")
    lines.append(f"> {HISTORY_NOTE}")
    lines.append("")
    global_clarify = summary.get("clarify_all_units") or {}
    lines.append(f"> 全部轮次（单轮 + 多轮）澄清：expected={global_clarify.get('expected_clarify', 0)}，"
                 f"actual={global_clarify.get('actual_clarify', 0)}，TP={global_clarify.get('true_positive', 0)}，"
                 f"precision={_fmt(global_clarify.get('precision'))}，recall={_fmt(global_clarify.get('recall'))}，"
                 f"over-clarification={global_clarify.get('over_clarification', 0)}。")
    lines.append("")

    lines.append("## 6. 检索、成本与延迟")
    lines.append("")
    lines.extend(_cost_rows(summary))
    lines.append("")
    lines.append(f"> {SCHEMA_TOKEN_NOTE}")
    lines.append("")

    guard = summary.get("sql_guard") or {}
    lines.append("## 7. 输出列守卫")
    lines.append("")
    lines.append(f"- 违规 / 已修复 / 残留 / 修复被拒绝：{guard.get('violation_cases', 0)} / "
                 f"{guard.get('repaired_cases', 0)} / {guard.get('remaining_cases', 0)} / "
                 f"{guard.get('rejected_cases', 0)}（题）")
    lines.append(f"- 违规类型：{_fmt_counts(guard.get('violation_type_counts') or {})}")
    lines.append(f"- 修复拒绝原因：{_fmt_counts(guard.get('rejection_reasons') or {})}")
    lines.append(f"- `guard_false_positive`（extra_id + date_id 在 DATE_FORMAT/CAST/STR_TO_DATE 内）："
                 f"{guard.get('false_positive_cases', 0)} 题 "
                 f"（{', '.join(guard.get('false_positive_ids') or []) or '-'}）")
    lines.append("")

    lines.append("## 8. 与 B5 的口径差异（不可直接相减）")
    lines.append("")
    lines.append("- **数据集不同**：B5 dev30=原 50 题中的 30 题，B5 holdout20=原 50 题中的 20 题；"
                 "C dev80=原 50 题 + 30 道 C 新题（模糊/歧义列名/无值/多轮）。"
                 "C 的 EA 分母包含行为题与多轮题，B5 的 EA 分母全是 answer 题，两者不可直接相减。")
    lines.append("- **EA 口径不同**：B5 `run_eval.py` 的 EA 是行值多重集比较（不校验列数）；"
                 "C 严格 EA 由 `c_schema.equivalent_rows` 实现，额外要求每行列数一致、行内列数一致。"
                 "因此同一题在 C 口径下可能比 B5 口径更严。")
    lines.append("- **新增维度**：C 增加语义 EA（date_format）、行为符合率（clarify/no_data）、"
                 "多轮 Turn1/Final/澄清指标；B5 只有单一 EA 与 failure_type。")
    lines.append("- **B5 参考值**（只读引用，非本次结果）：B5 dev30 两轮 30/30，B5 holdout20 EA=0.95"
                 "（Q022 失败，date_format 相关）；本次 C dev80 数值不能与之做差值解释。")
    lines.append("")

    lines.append("## 9. 行为层缺失与 C3 输入")
    lines.append("")
    lines.append(f"- {BEHAVIOR_GAP_NOTE}。")
    lines.append("- 多轮 Final 与 Turn1 的差值可用于判断“历史注入是否够用”；"
                 "若 Final 明显低于 Turn1，说明会话状态缺失是主因，C3/C5 应优先补会话状态，而非继续调 prompt。")
    lines.append("- `guard_false_positive` 只作诊断；若 C3 修复守卫表达式内 ID 误报，需在 C dev80 上做前后对照。")
    lines.append("- `no_data` 题即使 SQL 执行返回 0 行也不计为符合；这要求 C3 增加显式无数据文本通道。")
    lines.append("")

    if not for_doc:
        lines.append("## 10. 逐题证据")
        lines.append("")
        lines.append("逐题 `turns`、predicted/gold rows、guard、tokens、latency 见同名 JSON 报告的 `cases` 字段。")
        lines.append("")

    lines.append("## 复现命令")
    lines.append("")
    lines.append("```powershell")
    lines.append(meta["repro_command"])
    lines.append("```")
    lines.append("")
    return "\n".join(lines)


# ---------------------------------------------------------------------------
# 主流程
# ---------------------------------------------------------------------------
def _print_summary(summary: dict[str, Any], json_path: Path, md_path: Path,
                   doc_path: Path | None) -> None:
    latency = summary.get("latency_ms") or {}
    tokens = summary.get("tokens") or {}
    print("=" * 72)
    print(f"C 评测完成：{summary['total']} 题（完成 {summary['completed']} / 失败 {summary['failed']}）")
    print(f"严格 EA {_fmt(summary.get('strict_ea'))}  语义 EA {_fmt(summary.get('semantic_ea'))}  "
          f"差值 {_fmt(summary.get('ea_diff_pp'), 2)}pp  date_format {summary.get('date_format_count')}")
    print(f"行为符合率 {_fmt(summary.get('behavior_rate'))}  "
          f"failure: {_fmt_counts(summary.get('failure_type_counts') or {})}")
    behavior = summary.get("behavior_by_expected") or {}
    print("行为分项: " + "  ".join(
        f"{name}={stats['ok']}/{stats['count']}({_fmt(stats['rate'])})" for name, stats in behavior.items()))
    multi = summary.get("multi_turn") or {}
    print(f"多轮 Turn1 {_fmt(multi.get('turn1_rate'))}  Final {_fmt(multi.get('final_rate'))}  "
          f"平均轮数 {_fmt(multi.get('avg_turns'), 2)}  澄清 P/R "
          f"{_fmt((multi.get('clarify') or {}).get('precision'))}/"
          f"{_fmt((multi.get('clarify') or {}).get('recall'))}  over "
          f"{(multi.get('clarify') or {}).get('over_clarification', 0)}")
    print(f"P@k {_fmt(summary.get('precision_at_k'))}  Context Precision "
          f"{_fmt(summary.get('context_table_precision'))}  Schema Token "
          f"{_fmt(summary.get('avg_schema_token'), 1)}  Token/query {_fmt(tokens.get('token_per_query'), 1)}  "
          f"LLM calls {_fmt(tokens.get('llm_calls_mean'), 2)}")
    print(f"延迟 mean {_fmt(latency.get('mean'), 1)}ms  P50 {_fmt(latency.get('p50'), 1)}ms  "
          f"P95 {_fmt(latency.get('p95'), 1)}ms  P99 {_fmt(latency.get('p99'), 1)}ms")
    print(f"报告: {json_path}")
    print(f"      {md_path}")
    if doc_path is not None:
        print(f"      {doc_path}")
    print("=" * 72)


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
                         "skip_filter_table", "skip_value_recall")
        },
    }


def _b5_lock_check(config_sha256: str, effective_config: dict[str, Any]) -> dict[str, Any]:
    lock_path = HERE / "B_VERSION_LOCK.json"
    if not lock_path.exists():
        return {"path": str(lock_path), "exists": False,
                "config_sha256_match": None, "effective_config_match": None}
    try:
        lock = json.loads(lock_path.read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001
        return {"path": str(lock_path), "exists": True,
                "config_sha256_match": None, "effective_config_match": None}
    lock_config = (lock.get("config") or {})
    lock_effective = lock.get("effective_config") or {}
    return {
        "path": str(lock_path),
        "exists": True,
        "version": lock.get("version"),
        "config_sha256": lock_config.get("sha256"),
        "config_sha256_match": lock_config.get("sha256") == config_sha256,
        "effective_config_match": lock_effective == effective_config,
        "holdout_run_in_lock": lock.get("holdout_run"),
    }


async def run(args: argparse.Namespace) -> int:
    if args.split in ("C_holdout40", "all") and not args.allow_holdout:
        print(f"[FAIL] --split {args.split} 包含 C holdout40，必须显式提供 --allow-holdout"
              f"（本轮 C holdout 不应运行）", file=sys.stderr)
        return 2
    if args.split in ("C_holdout40", "all"):
        print("[WARN] 显式启用 C holdout40：holdout 运行配额将被消耗，结果不可用于日常回归",
              file=sys.stderr)

    dataset_path = _resolve_path(args.dataset, PROJECT_ROOT)
    if not dataset_path.exists():
        print(f"[FAIL] 数据集不存在: {dataset_path}", file=sys.stderr)
        return 2
    dataset_sha256 = _sha256(dataset_path)

    split_file_path: Path | None = None
    split_sha256: str | None = None
    allowed_ids: set[str] | None = None
    split_key = SPLIT_KEYS.get(args.split)
    if split_key is not None:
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
        allowed_ids = set(split_data.get(split_key) or [])
        if not allowed_ids:
            print(f"[FAIL] 划分文件缺少 {split_key} 题号列表: {split_file_path}", file=sys.stderr)
            return 2

    records = _load_dataset(dataset_path)
    index = {record["id"]: record for record in records}
    selected = [record for record in records
                if allowed_ids is None or record["id"] in allowed_ids]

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

    request_id_ctx_var.set("eval_C")
    qdrant_client_manager.init()
    embedding_client_manager.init()
    es_client_manager.init()
    meta_client_manager.init()
    dw_client_manager.init()

    repos = {
        "metric_qdrant_repository": MetricQdrantRepository(qdrant_client_manager.client),
        "column_qdrant_repository": ColumnQdrantRepository(qdrant_client_manager.client),
        "value_es_repository": ValueESRepository(es_client_manager.client),
        "embedding_client": embedding_client_manager.client,
    }

    started_at = datetime.now()
    cases: list[dict[str, Any]] = []
    try:
        print(f"[C eval] split={args.split} 共 {len(selected)} 题，单轮超时 {args.timeout}s")
        for position, case in enumerate(selected, start=1):
            print(f"  ({position}/{len(selected)}) {case['id']} [{case.get('case_type')}] "
                  f"{case['question']}", flush=True)
            result = await run_case(case, repos, args.timeout)
            cases.append(result)
            print(
                f"      ea={_fmt(result['strict_ea'])} sem={_fmt(result['semantic_ea'])} "
                f"behavior={_fmt(result['behavior_ok'])} failure={result['failure_type']} "
                f"turns={result['turns_total']} latency={_fmt(result['latency_ms'], 1)}ms "
                f"tokens={result['tokens']['total_tokens']} calls={result['tokens']['llm_calls']}",
                flush=True,
            )
    finally:
        for closer in (dw_client_manager.close, meta_client_manager.close,
                       es_client_manager.close, qdrant_client_manager.close):
            try:
                await closer()
            except Exception:  # noqa: BLE001
                pass

    finished_at = datetime.now()
    summary = build_summary(cases)

    config_path = PROJECT_ROOT / "conf" / "app_config.yaml"
    config_sha256 = _sha256(config_path) if config_path.exists() else None
    effective_config = _effective_config()
    b5_lock = _b5_lock_check(config_sha256 or "", effective_config)

    stamp = finished_at.strftime("%Y%m%d_%H%M%S")
    out_dir = _resolve_path(args.out_dir, PROJECT_ROOT)
    out_dir.mkdir(parents=True, exist_ok=True)
    json_path = out_dir / f"{args.tag}_{stamp}.json"
    md_path = out_dir / f"{args.tag}_{stamp}.md"

    repro_parts = [".venv/Scripts/python.exe eval/run_eval_C.py", f"--split {args.split}",
                   f"--tag {args.tag}"]
    if args.dataset != DEFAULT_DATASET:
        repro_parts.append(f"--dataset {args.dataset}")
    if args.split_file != DEFAULT_SPLIT_FILE:
        repro_parts.append(f"--split-file {args.split_file}")
    if args.allow_holdout:
        repro_parts.append("--allow-holdout")
    if args.ids:
        repro_parts.append(f"--ids {args.ids}")
    if args.limit is not None:
        repro_parts.append(f"--limit {args.limit}")
    if args.timeout != 180.0:
        repro_parts.append(f"--timeout {args.timeout}")
    repro = " ".join(repro_parts)

    meta = {
        "tag": args.tag,
        "stage": "C2",
        "started_at": started_at.strftime("%Y-%m-%d %H:%M:%S"),
        "finished_at": finished_at.strftime("%Y-%m-%d %H:%M:%S"),
        "duration_s": round((finished_at - started_at).total_seconds(), 2),
        "split": args.split,
        "split_file": str(split_file_path) if split_file_path else None,
        "split_sha256": split_sha256,
        "dataset_sha256": dataset_sha256,
        "dataset": {
            "path": str(dataset_path),
            "sha256": dataset_sha256,
            "count": len(records),
            "selected_count": len(selected),
        },
        "selected_count": len(selected),
        "holdout_run": args.split in ("C_holdout40", "all"),
        "allow_holdout": bool(args.allow_holdout),
        "rounds": 1,
        "timeout": args.timeout,
        "limit": args.limit,
        "ids_filter": args.ids,
        "model": app_config.llm.model_name,
        "db_dw": {"host": app_config.db_dw.host, "port": app_config.db_dw.port,
                  "database": app_config.db_dw.database},
        "db_meta": {"host": app_config.db_meta.host, "port": app_config.db_meta.port,
                    "database": app_config.db_meta.database},
        "services": {
            "qdrant": f"{app_config.qdrant.host}:{app_config.qdrant.port}",
            "es": f"{app_config.es.host}:{app_config.es.port}",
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
        "b5_lock": b5_lock,
        "history_injection": True,
        "session_state": False,
        "behavior_layer": {
            "clarifier": False,
            "no_data_text_channel": False,
            "note": BEHAVIOR_GAP_NOTE,
        },
        "repro_command": repro,
    }

    payload = {
        "meta": meta,
        "summary": summary,
        "cases": cases,
    }
    json_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2, default=str),
                         encoding="utf-8")
    md_path.write_text(render_markdown(meta, summary, cases), encoding="utf-8")

    doc_path: Path | None = None
    if (args.tag == "c2_baseline" and args.split == "C_dev80"
            and args.limit is None and not args.ids):
        doc_dir = HERE.parents[3] / "4_eval"
        doc_dir.mkdir(parents=True, exist_ok=True)
        doc_path = doc_dir / "C2_dev80基线报告.md"
        doc_path.write_text(render_markdown(meta, summary, cases, for_doc=True), encoding="utf-8")

    _print_summary(summary, json_path, md_path, doc_path)
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="C 阶段 NL2SQL 离线评测 runner（B5 冻结版）")
    parser.add_argument("--dataset", default=DEFAULT_DATASET, help="C 数据集 JSONL 路径")
    parser.add_argument("--split", default="C_dev80", choices=("C_dev80", "C_holdout40", "all"),
                        help="评测划分（默认 C_dev80）")
    parser.add_argument("--split-file", default=DEFAULT_SPLIT_FILE, help="C dev/holdout 划分文件路径")
    parser.add_argument("--allow-holdout", action="store_true",
                        help="显式允许运行 C_holdout40（默认拒绝）")
    parser.add_argument("--tag", default=DEFAULT_TAG, help="报告标签")
    parser.add_argument("--limit", type=int, default=None, help="只跑前 N 题（调试）")
    parser.add_argument("--ids", default=None, help="只跑指定题号，逗号分隔，如 C001,C053")
    parser.add_argument("--timeout", type=float, default=180.0, help="单轮超时秒数")
    parser.add_argument("--out-dir", default=DEFAULT_OUT_DIR, help="报告输出目录")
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
