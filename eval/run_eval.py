"""NL2SQL 离线评测 runner（直连 LangGraph，不走 HTTP）。

用法（在 data-agent 目录下）：
    .venv/Scripts/python.exe eval/run_eval.py --split dev30 --ids Q001,Q005 --tag smoke
    .venv/Scripts/python.exe eval/run_eval.py --split dev30 --limit 10 --tag smoke10
    .venv/Scripts/python.exe eval/run_eval.py --split dev30 --rounds 2 --tag baseline_after_A2
    .venv/Scripts/python.exe eval/run_eval.py --split dev30 --ablate metric,keyword,filter_table --tag b3_final
    .venv/Scripts/python.exe eval/run_eval.py --split holdout20 --allow-holdout --tag holdout
    .venv/Scripts/python.exe eval/run_eval.py --split all --tag full50

输出：
    eval/reports/{tag}_{YYYYmmdd_HHMMSS}.json
    eval/reports/{tag}_{YYYYmmdd_HHMMSS}.md
"""

from __future__ import annotations

import argparse
import asyncio
import hashlib
import importlib.metadata
import json
import math
import sys
import time
import traceback
from collections import Counter, defaultdict
from datetime import date, datetime, time as dtime
from decimal import Decimal
from pathlib import Path
from typing import Any

HERE = Path(__file__).resolve().parent
PROJECT_ROOT = HERE.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from langchain_core.callbacks import BaseCallbackHandler  # noqa: E402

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

from eval.metrics_util import (  # noqa: E402
    classify_failure,
    context_column_count,
    context_table_precision,
    count_tokens,
    precision_at_k,
    result_col_count,
    schema_text_of,
)

DEFAULT_DATASET = "eval/dataset/nl2sql_dev_50.jsonl"
DEFAULT_OUT_DIR = "eval/reports"
DEFAULT_SPLIT_FILE = "eval/split_dev30_holdout20.json"
OLD_BASELINE_NOTE = ("阶段 A 旧基线 EA=0.94（50 题，旧数据集哈希 2666c09c...），"
                     "仅历史参考，不可与 dev30 直接相减")
SCHEMA_TOKEN_NOTE = "Schema Token 为 cl100k_base 代理口径，非 DeepSeek 计费 token，仅用于同数据集内的相对比较"
RECALL_SATURATION_NOTE = "Table Recall / Full Recall 已饱和（dev30 回归项），仅用于回归，不作优化目标"

PARALLEL_STAGES = (
    "召回字段信息",
    "召回字段值",
    "召回指标信息",
    "筛选表信息",
    "筛选指标信息",
)

# B3 消融：CLI 名称 → app_config.ablation 字段
ABLATION_FLAGS = (
    "skip_metric_recall",
    "skip_filter_metric",
    "skip_keyword_extend",
    "skip_filter_table",
    "skip_value_recall",
)
ABLATE_MAP: dict[str, tuple[str, ...]] = {
    "metric": ("skip_metric_recall", "skip_filter_metric"),
    "keyword": ("skip_keyword_extend",),
    "filter_table": ("skip_filter_table",),
    "value": ("skip_value_recall",),
}


# ---------------------------------------------------------------------------
# 结果比较：归一化 + 多重集比较
# ---------------------------------------------------------------------------
def _normalize_cell(value: Any) -> Any:
    """None→None；Decimal/float→round(float,2)；str→strip；bool/int 保留；
    日期→isoformat；bytes→utf-8。"""
    if value is None:
        return None
    if isinstance(value, bool):
        return value
    if isinstance(value, Decimal):
        return round(float(value), 2)
    if isinstance(value, int):
        return value
    if isinstance(value, float):
        return round(value, 2)
    if isinstance(value, str):
        return value.strip()
    if isinstance(value, (datetime, date, dtime)):
        return value.isoformat()
    if isinstance(value, (bytes, bytearray)):
        return bytes(value).decode("utf-8", errors="replace")
    return value


def _is_number(value: Any) -> bool:
    return isinstance(value, (int, float, Decimal)) and not isinstance(value, bool)


def _cell_equal(left: Any, right: Any) -> bool:
    if _is_number(left) and _is_number(right):
        return abs(float(left) - float(right)) <= 0.01
    return left == right


def _sort_key(value: Any) -> tuple:
    """让同一行内的值可以稳定排序（忽略列顺序）。"""
    if isinstance(value, bool):
        return (3, int(value), "")
    if _is_number(value):
        return (0, float(value), "")
    if isinstance(value, str):
        return (1, 0.0, value)
    if value is None:
        return (2, 0.0, "")
    return (4, 0.0, repr(value))


def _row_values(row: dict) -> list:
    """按 SQL 返回的列顺序取值（忽略列名）。"""
    return [_normalize_cell(v) for v in row.values()]


def _row_key(values: list) -> tuple:
    return tuple(sorted(values, key=_sort_key))


def _rows_equal_multiset(gold_rows: list[dict], pred_rows: list[dict]) -> bool:
    """忽略列名/列顺序，按行多重集比较；数值容差 0.01。"""
    if len(gold_rows) != len(pred_rows):
        return False
    gold_keys = Counter(_row_key(_row_values(r)) for r in gold_rows)
    pred_keys = Counter(_row_key(_row_values(r)) for r in pred_rows)
    if gold_keys == pred_keys:
        return True

    # 容差兜底：量化键不一致时退化为带容差的逐行匹配
    gold_vals = [_row_key(_row_values(r)) for r in gold_rows]
    pred_vals = [_row_key(_row_values(r)) for r in pred_rows]
    used = [False] * len(pred_vals)
    for gold_row in gold_vals:
        matched = False
        for idx, pred_row in enumerate(pred_vals):
            if used[idx] or len(gold_row) != len(pred_row):
                continue
            if all(_cell_equal(a, b) for a, b in zip(gold_row, pred_row)):
                used[idx] = True
                matched = True
                break
        if not matched:
            return False
    return True


def _rows_equal_ordered(gold_rows: list[dict], pred_rows: list[dict]) -> bool:
    """有序比较（仅 sorting 类做诊断）：行顺序需一致，忽略列名。"""
    if len(gold_rows) != len(pred_rows):
        return False
    for gold_row, pred_row in zip(gold_rows, pred_rows):
        gold_vals = _row_key(_row_values(gold_row))
        pred_vals = _row_key(_row_values(pred_row))
        if len(gold_vals) != len(pred_vals):
            return False
        if not all(_cell_equal(a, b) for a, b in zip(gold_vals, pred_vals)):
            return False
    return True


def _ratio(numerator: int, denominator: int) -> float | None:
    if not denominator:
        return None
    return round(numerator / denominator, 4)


def _table_metrics(gold_tables: list[str], tables: list[str]) -> tuple[float | None, bool | None]:
    gold = set(gold_tables or [])
    got = set(tables or [])
    if not gold:
        return None, None
    return _ratio(len(gold & got), len(gold)), gold.issubset(got)


# ---------------------------------------------------------------------------
# 统计工具
# ---------------------------------------------------------------------------
def _percentile(values: list[float], pct: float) -> float | None:
    """排序后线性插值分位数（pct 取 0~100）。"""
    if not values:
        return None
    ordered = sorted(values)
    if len(ordered) == 1:
        return round(ordered[0], 3)
    pos = (len(ordered) - 1) * pct / 100.0
    lower = math.floor(pos)
    upper = math.ceil(pos)
    if lower == upper:
        return round(ordered[int(pos)], 3)
    weight = pos - lower
    return round(ordered[lower] + (ordered[upper] - ordered[lower]) * weight, 3)


def _mean(values: list[float]) -> float | None:
    if not values:
        return None
    return round(sum(values) / len(values), 4)


# ---------------------------------------------------------------------------
# Token 统计 callback
# ---------------------------------------------------------------------------
# 按 prompt 特征识别调用类别（顺序敏感：filter_metric_info 的 prompt 也含“查询规划专家”）
PROMPT_SIGNATURES: tuple[tuple[str, tuple[str, ...]], ...] = (
    # repair_sql_columns.prompt 用“只重写 SELECT 列表 / 输出列守卫”识别，排除在 generate_sql 之外
    ("repair_sql_columns", ("只重写 SELECT 列表", "输出列守卫")),
    ("generate_sql", ("资深的数据库专家和数据分析师",)),
    ("filter_metric_info", ("指标筛选与查询规划专家",)),
    ("filter_table_info", ("查询规划专家",)),
    # correct_sql.prompt 实际用词是“纠正”，同时兼容任务约定的“校正/修正SQL”
    ("correct_sql", ("校正", "修正SQL", "纠正")),
    ("keyword_extend", ("关键词",)),
)
CATEGORIES = ("generate_sql", "repair_sql_columns", "filter_table_info", "filter_metric_info", "correct_sql",
              "keyword_extend", "other")


def _classify_prompt(text: str) -> str:
    for category, signatures in PROMPT_SIGNATURES:
        if any(signature in text for signature in signatures):
            return category
    return "other"


def _messages_to_text(messages: Any) -> str:
    """把 on_chat_model_start 的 list[list[BaseMessage]] 拼成纯文本。"""
    parts: list[str] = []
    if isinstance(messages, str):
        return messages
    for group in messages or []:
        if isinstance(group, str):
            parts.append(group)
            continue
        for message in group or []:
            content = getattr(message, "content", message)
            if isinstance(content, str):
                parts.append(content)
            elif isinstance(content, list):
                for block in content:
                    if isinstance(block, str):
                        parts.append(block)
                    elif isinstance(block, dict):
                        parts.append(str(block.get("text") or block.get("content") or ""))
                    else:
                        parts.append(str(block))
            elif content is not None:
                parts.append(str(content))
    return "\n".join(parts)


def _usage_of(response: Any) -> tuple[int, int, int]:
    """从 on_llm_end 的 response 中解析 (input, output, total)。"""
    input_tokens = output_tokens = total_tokens = 0
    try:
        generation = response.generations[0][0]
        message = getattr(generation, "message", None)
        usage = getattr(message, "usage_metadata", None)
    except (AttributeError, IndexError, TypeError):
        usage = None

    if usage:
        input_tokens = int(usage.get("input_tokens") or 0)
        output_tokens = int(usage.get("output_tokens") or 0)
        total = usage.get("total_tokens")
        total_tokens = int(total) if total else input_tokens + output_tokens
        return input_tokens, output_tokens, total_tokens

    llm_output = getattr(response, "llm_output", None) or {}
    token_usage = llm_output.get("token_usage") or llm_output.get("usage") or {}
    if token_usage:
        input_tokens = int(token_usage.get("prompt_tokens") or token_usage.get("input_tokens") or 0)
        output_tokens = int(token_usage.get("completion_tokens") or token_usage.get("output_tokens") or 0)
        total = token_usage.get("total_tokens")
        total_tokens = int(total) if total else input_tokens + output_tokens
    return input_tokens, output_tokens, total_tokens


class TokenUsageCallback(BaseCallbackHandler):
    """累计 LLM 调用次数与 token 用量，并按 prompt 类别分项统计。

    同一个调用可能同时触发 `on_chat_model_start` 与 `on_llm_start`，
    因此调用数与类别都以 `run_id` 去重，保证一只调用只计一次。
    """

    def __init__(self) -> None:
        super().__init__()
        self.llm_calls = 0
        self.input_tokens = 0
        self.output_tokens = 0
        self.total_tokens = 0
        self._pending: dict[str, str] = {}
        self.by_category: dict[str, dict[str, int]] = {
            category: {"calls": 0, "input_tokens": 0, "output_tokens": 0, "total_tokens": 0}
            for category in CATEGORIES
        }

    @staticmethod
    def _key(run_id: Any) -> str:
        return str(run_id) if run_id is not None else ""

    def _on_start(self, text: str, run_id: Any) -> None:
        key = self._key(run_id)
        if key and key in self._pending:
            return
        category = _classify_prompt(text)
        if key:
            self._pending[key] = category
        self.llm_calls += 1
        self.by_category[category]["calls"] += 1

    def on_chat_model_start(self, serialized: Any = None, messages: Any = None,
                            run_id: Any = None, **kwargs: Any) -> None:
        self._on_start(_messages_to_text(messages), run_id)

    def on_llm_start(self, serialized: Any = None, prompts: Any = None,
                     run_id: Any = None, **kwargs: Any) -> None:
        text = prompts if isinstance(prompts, str) else "\n".join(str(p) for p in (prompts or []))
        self._on_start(text, run_id)

    def on_llm_end(self, response: Any, run_id: Any = None, **kwargs: Any) -> None:
        input_tokens, output_tokens, total_tokens = _usage_of(response)
        self.input_tokens += input_tokens
        self.output_tokens += output_tokens
        self.total_tokens += total_tokens

        category = self._pending.pop(self._key(run_id), "other")
        bucket = self.by_category[category]
        bucket["input_tokens"] += input_tokens
        bucket["output_tokens"] += output_tokens
        bucket["total_tokens"] += total_tokens

    def snapshot(self) -> dict[str, Any]:
        return {
            "llm_calls": self.llm_calls,
            "input_tokens": self.input_tokens,
            "output_tokens": self.output_tokens,
            "total_tokens": self.total_tokens,
            "by_category": {category: dict(stats) for category, stats in self.by_category.items()},
        }


# ---------------------------------------------------------------------------
# 单题执行
# ---------------------------------------------------------------------------
def _parse_stream_item(item: Any) -> tuple[str, Any]:
    """兼容 stream_mode 列表的两种返回形态：(mode, chunk) / (namespace, mode, chunk)。"""
    if isinstance(item, tuple):
        if len(item) == 2:
            return item[0], item[1]
        if len(item) == 3:
            return item[1], item[2]
        return "custom", item
    return "custom", item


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


async def _run_graph(case: dict, context: DataAgentContext, handler: TokenUsageCallback,
                     timeout: float) -> dict:
    """执行单题，返回观测到的原始数据（耗时/state/custom chunk）。"""
    stage_events: list[tuple[str, float]] = []
    result_rows: list[dict] | None = None
    last_state: dict[str, Any] = {}
    graph_error: str | None = None

    started = time.perf_counter()
    try:
        async def _consume() -> None:
            nonlocal result_rows, last_state
            async for item in graph.astream(
                    input=DataAgentState(query=case["question"]),
                    context=context,
                    stream_mode=["custom", "values"],
                    config={"callbacks": [handler], "recursion_limit": 30},
            ):
                mode, payload = _parse_stream_item(item)
                if mode == "custom":
                    if isinstance(payload, dict):
                        if "stage" in payload:
                            stage_events.append((str(payload["stage"]), time.perf_counter()))
                        elif "result" in payload:
                            result_rows = payload["result"]
                elif mode == "values":
                    last_state = payload

        await asyncio.wait_for(_consume(), timeout)
    except asyncio.TimeoutError:
        graph_error = f"TimeoutError: 单题执行超过 {timeout}s"
    except Exception as exc:  # noqa: BLE001
        graph_error = f"{type(exc).__name__}: {exc}"
        print(f"    [graph error] {case['id']}: {graph_error.splitlines()[0]}", file=sys.stderr)

    end_ts = time.perf_counter()
    latency_ms = round((end_ts - started) * 1000, 1)
    stage_ms, stage_order = _build_stage_ms(stage_events, end_ts)

    return {
        "latency_ms": latency_ms,
        "stage_ms": stage_ms,
        "stage_order": stage_order,
        "state": last_state,
        "result_rows": result_rows,
        "graph_error": graph_error,
    }


async def _execute_sql(sql: str) -> tuple[list[dict] | None, str | None]:
    """用独立的 dw session 执行 SQL。"""
    try:
        async with dw_client_manager.session_factory() as dw_session:
            repository = DWMySQLRepository(dw_session)
            return await repository.execute_sql(sql), None
    except Exception as exc:  # noqa: BLE001
        return None, f"{type(exc).__name__}: {exc}"


_GENERATE_SQL_WARNED = False


async def run_case(case: dict, repos: dict[str, Any], timeout: float) -> dict:
    handler = TokenUsageCallback()
    tokens: dict[str, Any] = {
        "input_tokens": 0, "output_tokens": 0, "total_tokens": 0, "llm_calls": 0, "by_category": {},
    }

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
            observed = await _run_graph(case, context, handler, timeout)
    except Exception as exc:  # noqa: BLE001
        observed = {
            "latency_ms": None,
            "stage_ms": {},
            "stage_order": [],
            "state": {},
            "result_rows": None,
            "graph_error": f"{type(exc).__name__}: {exc}",
        }
        print(f"    [session error] {case['id']}: {exc}", file=sys.stderr)

    tokens = handler.snapshot()

    state = observed["state"] or {}
    predicted_sql = (state.get("sql") or "").strip()
    validation_error = state.get("error")
    graph_error = observed["graph_error"]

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

    gold_tables = case.get("gold_tables") or []
    table_recall, full_recall = _table_metrics(gold_tables, retrieved_tables)
    context_table_recall, context_full_recall = _table_metrics(gold_tables, context_tables)

    # schema_text 必须与 generate_sql prompt 中 {table_infos} 的渲染一致（PromptTemplate 用 str 渲染）
    table_infos = state.get("table_infos") or []
    schema_text = schema_text_of(table_infos)
    schema_chars = len(schema_text)
    schema_token = count_tokens(schema_text)

    gold_rows: list[dict] | None = None
    gold_exec_error: str | None = None
    if case.get("gold_sql"):
        gold_rows, gold_exec_error = await _execute_sql(case["gold_sql"])

    predicted_rows: list[dict] | None = None
    predicted_exec_error: str | None = None
    if predicted_sql:
        predicted_rows, predicted_exec_error = await _execute_sql(predicted_sql)

    ea: bool | None = None
    order_match: bool | None = None
    if gold_rows is not None and predicted_rows is not None:
        ea = _rows_equal_multiset(gold_rows, predicted_rows)
        if case.get("category") == "sorting":
            order_match = _rows_equal_ordered(gold_rows, predicted_rows)

    gold_col_count = result_col_count(gold_rows)
    predicted_col_count = result_col_count(predicted_rows)
    failure_type = classify_failure(
        ea=ea,
        graph_error=graph_error,
        validation_error=validation_error,
        exec_error=predicted_exec_error,
        gold_col_count=gold_col_count,
        predicted_col_count=predicted_col_count,
        sql=predicted_sql,
        question=case["question"],
    )

    generate_sql_tokens = (tokens.get("by_category") or {}).get("generate_sql") or {}
    generate_sql_input_tokens = int(generate_sql_tokens.get("input_tokens") or 0)
    global _GENERATE_SQL_WARNED
    if not _GENERATE_SQL_WARNED and (
            not generate_sql_tokens.get("calls") or not generate_sql_tokens.get("total_tokens")):
        _GENERATE_SQL_WARNED = True
        print("[WARN] generate_sql token 分项为 0：prompt 分类可能失败，详见 tokens.by_category 中的 other",
              file=sys.stderr)

    completed = graph_error is None and gold_exec_error is None

    return {
        "id": case["id"],
        "category": case.get("category"),
        "question": case["question"],
        "gold_tables": gold_tables,
        "completed": completed,
        "predicted_sql": predicted_sql,
        "retrieved_tables": retrieved_tables,
        "context_tables": context_tables,
        "table_recall": table_recall,
        "full_recall": full_recall,
        "context_table_recall": context_table_recall,
        "context_full_recall": context_full_recall,
        "precision_at_k": precision_at_k(gold_tables, retrieved_tables),
        "context_table_precision": context_table_precision(gold_tables, context_tables),
        "schema_chars": schema_chars,
        "schema_token": schema_token,
        "context_column_count": context_column_count(table_infos),
        "gold_col_count": gold_col_count,
        "predicted_col_count": predicted_col_count,
        "generate_sql_input_tokens": generate_sql_input_tokens,
        "failure_type": failure_type,
        "ea": ea,
        "order_match": order_match,
        "guard_violations": list(state.get("sql_guard_violations") or []),
        "guard_repaired": bool(state.get("sql_guard_repaired")),
        "guard_remaining": list(state.get("sql_guard_remaining") or []),
        "guard_repair_rejected": str(state.get("sql_guard_repair_rejected") or ""),
        "validation_error": validation_error,
        "predicted_exec_error": predicted_exec_error,
        "graph_error": graph_error,
        "gold_exec_error": gold_exec_error,
        "gold_row_count": len(gold_rows) if gold_rows is not None else None,
        "predicted_row_count": len(predicted_rows) if predicted_rows is not None else None,
        "graph_result_present": observed["result_rows"] is not None,
        "graph_result_row_count": len(observed["result_rows"]) if observed["result_rows"] is not None else None,
        "latency_ms": observed["latency_ms"],
        "stage_ms": observed["stage_ms"],
        "stage_order": observed["stage_order"],
        "tokens": tokens,
    }


# ---------------------------------------------------------------------------
# 汇总
# ---------------------------------------------------------------------------
def build_summary(cases: list[dict]) -> dict:
    total = len(cases)
    completed_cases = [c for c in cases if c.get("completed")]
    failed = total - len(completed_cases)

    # 失败/未产出 SQL 的题目按 0 计入分母，避免 EA 被“只统计成功题”抬高
    ea_values = [1.0 if c.get("ea") else 0.0 for c in cases]
    table_recalls = [c["table_recall"] if c.get("table_recall") is not None else 0.0 for c in cases]
    full_recalls = [1.0 if c.get("full_recall") else 0.0 for c in cases]
    ctx_table_recalls = [c["context_table_recall"] if c.get("context_table_recall") is not None else 0.0
                         for c in cases]
    ctx_full_recalls = [1.0 if c.get("context_full_recall") else 0.0 for c in cases]
    p_at_k = [float(c.get("precision_at_k") or 0.0) for c in cases]
    ctx_precision = [float(c.get("context_table_precision") or 0.0) for c in cases]
    recalled_counts = [float(len(c.get("retrieved_tables") or [])) for c in cases]
    context_counts = [float(len(c.get("context_tables") or [])) for c in cases]
    schema_chars = [float(c.get("schema_chars") or 0) for c in cases]
    schema_tokens = [float(c.get("schema_token") or 0) for c in cases]
    context_columns = [float(c.get("context_column_count") or 0) for c in cases]

    validation_errors = sum(1 for c in completed_cases if c.get("validation_error"))
    predicted_exec_errors = sum(1 for c in completed_cases if c.get("predicted_exec_error"))
    denom = len(completed_cases) or 1

    latencies = [c["latency_ms"] for c in cases if c.get("latency_ms") is not None]
    input_tokens = [c["tokens"]["input_tokens"] for c in cases]
    output_tokens = [c["tokens"]["output_tokens"] for c in cases]
    total_tokens = [c["tokens"]["total_tokens"] for c in cases]
    llm_calls = [c["tokens"]["llm_calls"] for c in cases]

    failure_type_counts: dict[str, int] = {}
    for case in cases:
        key = case.get("failure_type") or "unknown"
        failure_type_counts[key] = failure_type_counts.get(key, 0) + 1

    guard_type_counts: dict[str, int] = {}
    for case in cases:
        for item in case.get("guard_violations") or []:
            key = str(item).split(":", 1)[0].strip() or "unknown"
            guard_type_counts[key] = guard_type_counts.get(key, 0) + 1
    guard_rejection_counts: dict[str, int] = {}
    for case in cases:
        reason = str(case.get("guard_repair_rejected") or "").strip()
        if reason:
            guard_rejection_counts[reason] = guard_rejection_counts.get(reason, 0) + 1
    sql_guard = {
        "violation_cases": sum(1 for case in cases if case.get("guard_violations")),
        "repaired_cases": sum(1 for case in cases if case.get("guard_repaired")),
        "remaining_cases": sum(1 for case in cases if case.get("guard_remaining")),
        "rejected_cases": sum(1 for case in cases if case.get("guard_repair_rejected")),
        "violation_type_counts": guard_type_counts,
        "rejection_reasons": guard_rejection_counts,
    }

    category_tokens: dict[str, dict[str, float]] = {}
    for case in cases:
        for category, stats in (case["tokens"].get("by_category") or {}).items():
            bucket = category_tokens.setdefault(
                category, {"calls": 0.0, "input_tokens": 0.0, "output_tokens": 0.0, "total_tokens": 0.0})
            for key in bucket:
                bucket[key] += float(stats.get(key) or 0)
    case_count = total or 1
    tokens_by_category = {
        category: {
            "calls": int(stats["calls"]),
            "calls_mean": round(stats["calls"] / case_count, 4),
            "input_tokens": int(stats["input_tokens"]),
            "input_tokens_mean": round(stats["input_tokens"] / case_count, 4),
            "output_tokens": int(stats["output_tokens"]),
            "output_tokens_mean": round(stats["output_tokens"] / case_count, 4),
            "total_tokens": int(stats["total_tokens"]),
            "total_tokens_mean": round(stats["total_tokens"] / case_count, 4),
        }
        for category, stats in sorted(category_tokens.items())
    }
    generate_sql_tokens = tokens_by_category.get("generate_sql") or {}

    categories: dict[str, dict] = {}
    group_by_category: dict[str, list[dict]] = defaultdict(list)
    for case in cases:
        group_by_category[case.get("category") or "unknown"].append(case)
    for category, group in sorted(group_by_category.items()):
        group_ea = [1.0 if c.get("ea") else 0.0 for c in group]
        group_tr = [c["table_recall"] if c.get("table_recall") is not None else 0.0 for c in group]
        group_fr = [1.0 if c.get("full_recall") else 0.0 for c in group]
        group_pk = [float(c.get("precision_at_k") or 0.0) for c in group]
        group_cp = [float(c.get("context_table_precision") or 0.0) for c in group]
        categories[category] = {
            "count": len(group),
            "ea": _mean(group_ea),
            "table_recall": _mean(group_tr),
            "full_recall": _mean(group_fr),
            "precision_at_k": _mean(group_pk),
            "context_table_precision": _mean(group_cp),
        }

    return {
        "total": total,
        "completed": len(completed_cases),
        "failed": failed,
        "ea_evaluated": len(ea_values),
        "ea": _mean(ea_values),
        "table_recall": _mean(table_recalls),
        "full_recall": _mean(full_recalls),
        "context_table_recall": _mean(ctx_table_recalls),
        "context_full_recall": _mean(ctx_full_recalls),
        "precision_at_k": _mean(p_at_k),
        "context_table_precision": _mean(ctx_precision),
        "avg_recalled_tables": _mean(recalled_counts),
        "avg_context_tables": _mean(context_counts),
        "avg_schema_chars": _mean(schema_chars),
        "avg_schema_token": _mean(schema_tokens),
        "avg_context_columns": _mean(context_columns),
        "failure_type_counts": failure_type_counts,
        "sql_validation_error_count": validation_errors,
        "sql_validation_error_rate": round(validation_errors / denom, 4),
        "predicted_exec_error_count": predicted_exec_errors,
        "predicted_exec_error_rate": round(predicted_exec_errors / denom, 4),
        "gold_exec_error_count": sum(1 for c in cases if c.get("gold_exec_error")),
        "latency_ms": {
            "mean": _mean(latencies),
            "p50": _percentile(latencies, 50),
            "p95": _percentile(latencies, 95),
            "p99": _percentile(latencies, 99),
            "max": round(max(latencies), 1) if latencies else None,
        },
        "tokens": {
            "input_mean": _mean([float(v) for v in input_tokens]),
            "output_mean": _mean([float(v) for v in output_tokens]),
            "total_mean": _mean([float(v) for v in total_tokens]),
            "llm_calls_mean": _mean([float(v) for v in llm_calls]),
            "input_total": sum(input_tokens),
            "output_total": sum(output_tokens),
            "total_total": sum(total_tokens),
            "by_category": tokens_by_category,
        },
        "generate_sql": {
            "calls_mean": generate_sql_tokens.get("calls_mean"),
            "input_tokens_mean": generate_sql_tokens.get("input_tokens_mean"),
            "output_tokens_mean": generate_sql_tokens.get("output_tokens_mean"),
            "total_tokens_mean": generate_sql_tokens.get("total_tokens_mean"),
        },
        "sql_guard": sql_guard,
        "categories": categories,
    }


def build_stage_summary(cases: list[dict]) -> dict[str, dict]:
    stage_values: dict[str, list[float]] = defaultdict(list)
    for case in cases:
        for label, ms in (case.get("stage_ms") or {}).items():
            base = label.split("#")[0]
            stage_values[base].append(ms)
    summary: dict[str, dict] = {}
    for label, values in sorted(stage_values.items(), key=lambda kv: -len(kv[1])):
        summary[label] = {
            "count": len(values),
            "mean_ms": _mean(values),
            "p95_ms": _percentile(values, 95),
        }
    return summary


def compare_rounds(first: dict, second: dict) -> dict:
    first_summary = first["summary"]
    second_summary = second["summary"]
    ea_diff = None
    full_diff = None
    pk_diff = None
    cp_diff = None
    schema_token_diff = None
    if first_summary["ea"] is not None and second_summary["ea"] is not None:
        ea_diff = round((second_summary["ea"] - first_summary["ea"]) * 100, 2)
    if first_summary["full_recall"] is not None and second_summary["full_recall"] is not None:
        full_diff = round((second_summary["full_recall"] - first_summary["full_recall"]) * 100, 2)
    if first_summary.get("precision_at_k") is not None and second_summary.get("precision_at_k") is not None:
        pk_diff = round((second_summary["precision_at_k"] - first_summary["precision_at_k"]) * 100, 2)
    if (first_summary.get("context_table_precision") is not None
            and second_summary.get("context_table_precision") is not None):
        cp_diff = round(
            (second_summary["context_table_precision"] - first_summary["context_table_precision"]) * 100, 2)
    if first_summary.get("avg_schema_token") is not None and second_summary.get("avg_schema_token") is not None:
        schema_token_diff = round(
            (second_summary["avg_schema_token"] - first_summary["avg_schema_token"])
            / (first_summary["avg_schema_token"] or 1) * 100, 2)
    p95_first = first_summary["latency_ms"]["p95"]
    p95_second = second_summary["latency_ms"]["p95"]
    p95_diff = round(p95_second - p95_first, 1) if p95_first is not None and p95_second is not None else None

    first_cases = {c["id"]: c for c in first["cases"]}
    second_cases = {c["id"]: c for c in second["cases"]}
    changed: list[dict] = []
    for case_id in first_cases:
        if case_id not in second_cases:
            continue
        a = first_cases[case_id]
        b = second_cases[case_id]
        ea_changed = a.get("ea") != b.get("ea")
        tables_changed = set(a.get("retrieved_tables") or []) != set(b.get("retrieved_tables") or [])
        if ea_changed or tables_changed:
            changed.append({
                "id": case_id,
                "ea": [a.get("ea"), b.get("ea")],
                "failure_type": [a.get("failure_type"), b.get("failure_type")],
                "retrieved_tables": [a.get("retrieved_tables"), b.get("retrieved_tables")],
            })

    unstable = any(v is not None and abs(v) > 4.0 for v in (ea_diff, full_diff, pk_diff, cp_diff))
    return {
        "ea_diff_pp": ea_diff,
        "full_recall_diff_pp": full_diff,
        "precision_at_k_diff_pp": pk_diff,
        "context_table_precision_diff_pp": cp_diff,
        "schema_token_diff_pct": schema_token_diff,
        "p95_latency_diff_ms": p95_diff,
        "unstable": unstable,
        "changed_cases": changed,
    }


# ---------------------------------------------------------------------------
# 报告渲染
# ---------------------------------------------------------------------------
def _fmt(value: Any, digits: int = 4) -> str:
    if value is None:
        return "-"
    if isinstance(value, bool):
        return "是" if value else "否"
    if isinstance(value, float):
        return f"{value:.{digits}f}"
    return str(value)


def _md_cell(value: Any, limit: int = 300) -> str:
    text = "" if value is None else str(value)
    text = text.replace("\r", " ").replace("\n", " ").replace("|", "\\|").strip()
    if len(text) > limit:
        text = text[:limit] + "..."
    return text


def _failure_reason(case: dict) -> str:
    for key in ("graph_error", "gold_exec_error", "validation_error", "predicted_exec_error"):
        if case.get(key):
            return f"{key}: {case[key]}"
    if case.get("ea") is False:
        return "结果与 gold 不一致（EA=0）"
    return "-"


def render_markdown(meta: dict, rounds: list[dict], comparison: dict | None, repro: str) -> str:
    lines: list[str] = []
    dataset = meta["dataset"]
    first_summary = rounds[0]["summary"]
    split = meta.get("split") or "all"

    lines.append(f"# NL2SQL 离线评测报告（{meta['tag']}）")
    lines.append("")
    lines.append(f"- 生成时间：{meta['started_at']} ~ {meta['finished_at']}")
    lines.append(f"- 数据集：`{dataset['path']}`（sha256 `{dataset['sha256'][:16]}...`，共 {dataset['count']} 题，本次 {dataset['selected_count']} 题）")
    if meta.get("split_sha256"):
        lines.append(f"- 划分：**split={split}**；划分文件 `{meta.get('split_file')}`（sha256 `{meta['split_sha256'][:16]}...`）；数据集 sha256 `{meta.get('dataset_sha256', dataset['sha256'])[:16]}...`")
    else:
        lines.append(f"- 划分：**split={split}**（未按划分文件过滤）")
    lines.append(f"- 历史参考：{OLD_BASELINE_NOTE}")
    lines.append(f"- 模型：{meta['model']}；数据库：{meta['db_dw']['host']}:{meta['db_dw']['port']}/{meta['db_dw']['database']}")
    lines.append(f"- 轮次：{meta['rounds']}；单题超时：{meta['timeout']}s；Python {meta['python']}；langgraph {meta['versions'].get('langgraph', '-')}")
    if meta.get("allow_holdout"):
        lines.append("- ⚠ 本次显式启用了 `--allow-holdout`（holdout 运行配额被消耗）")
    effective = meta.get("effective_config") or {}
    if effective:
        generation = effective.get("generation") or {}
        retrieval = effective.get("retrieval") or {}
        lines.append(f"- Schema 渲染：mode=`{generation.get('schema_render_mode')}`，"
                     f"max_examples={generation.get('max_examples')}；"
                     f"字段召回：threshold={retrieval.get('column_score_threshold')}，"
                     f"limit={retrieval.get('column_limit')}")
        if meta.get("overrides"):
            lines.append(f"- CLI 覆盖：{meta['overrides']}")
    ablation = meta.get("ablation") or {}
    active_ablation = [name for name, value in ablation.items() if value]
    if active_ablation:
        lines.append(f"- ⚠ 消融：`--ablate {','.join(meta.get('ablate') or [])}` → "
                     f"{', '.join(f'{name}=True' for name in active_ablation)}")
    else:
        lines.append("- 消融：无（ablation 全 false，等价 B2 编排）")
    if meta.get("limit") is not None or meta.get("ids_filter"):
        debug_parts = []
        if meta.get("limit") is not None:
            debug_parts.append(f"limit={meta['limit']}")
        if meta.get("ids_filter"):
            debug_parts.append(f"ids={meta['ids_filter']}")
        lines.append(f"- 调试参数：{'；'.join(debug_parts)}")
    lines.append("")

    lines.append("## 1. 汇总")
    lines.append("")
    lines.append("| 指标 | 值 |")
    lines.append("| --- | --- |")
    lines.append(f"| 总题数 | {first_summary['total']} |")
    lines.append(f"| 完成数 | {first_summary['completed']} |")
    lines.append(f"| 失败数 | {first_summary['failed']} |")
    lines.append(f"| EA（执行准确率） | {_fmt(first_summary['ea'])}（参与 {first_summary['ea_evaluated']} 题） |")
    lines.append(f"| Precision@k（recalled） | {_fmt(first_summary['precision_at_k'])} |")
    lines.append(f"| Context Table Precision | {_fmt(first_summary['context_table_precision'])} |")
    lines.append(f"| Table Recall（均值） | {_fmt(first_summary['table_recall'])} |")
    lines.append(f"| Full Recall | {_fmt(first_summary['full_recall'])} |")
    lines.append(f"| Context Table Recall（诊断） | {_fmt(first_summary['context_table_recall'])} |")
    lines.append(f"| Context Full Recall（诊断） | {_fmt(first_summary['context_full_recall'])} |")
    lines.append(f"| Avg Recalled Tables | {_fmt(first_summary['avg_recalled_tables'], 2)} |")
    lines.append(f"| Avg Context Tables | {_fmt(first_summary['avg_context_tables'], 2)} |")
    lines.append(f"| Avg Schema Chars | {_fmt(first_summary['avg_schema_chars'], 1)} |")
    lines.append(f"| Avg Schema Token（cl100k_base 代理） | {_fmt(first_summary['avg_schema_token'], 1)} |")
    lines.append(f"| Avg Context Columns | {_fmt(first_summary['avg_context_columns'], 1)} |")
    lines.append(f"| SQL 校验错误率 | {_fmt(first_summary['sql_validation_error_rate'])}（{first_summary['sql_validation_error_count']} 题） |")
    lines.append(f"| 预测执行错误率 | {_fmt(first_summary['predicted_exec_error_rate'])}（{first_summary['predicted_exec_error_count']} 题） |")
    lines.append(f"| gold 执行错误数 | {first_summary['gold_exec_error_count']} |")
    latency = first_summary["latency_ms"]
    lines.append(f"| 延迟 mean / P50 / P95 / P99 / max (ms) | {_fmt(latency['mean'], 1)} / {_fmt(latency['p50'], 1)} / {_fmt(latency['p95'], 1)} / {_fmt(latency['p99'], 1)} / {_fmt(latency['max'], 1)} |")
    tokens = first_summary["tokens"]
    lines.append(f"| Token 均值 in / out / total | {_fmt(tokens['input_mean'], 1)} / {_fmt(tokens['output_mean'], 1)} / {_fmt(tokens['total_mean'], 1)} |")
    lines.append(f"| Token 合计 in / out / total | {tokens['input_total']} / {tokens['output_total']} / {tokens['total_total']} |")
    lines.append(f"| LLM 调用均值 | {_fmt(tokens['llm_calls_mean'], 2)} |")
    generate_sql = first_summary.get("generate_sql") or {}
    lines.append(f"| generate_sql 调用均值 | {_fmt(generate_sql.get('calls_mean'), 2)} |")
    lines.append(f"| generate_sql Token 均值 in / out / total | {_fmt(generate_sql.get('input_tokens_mean'), 1)} / {_fmt(generate_sql.get('output_tokens_mean'), 1)} / {_fmt(generate_sql.get('total_tokens_mean'), 1)} |")
    lines.append(f"| failure_type 分布 | {_fmt_failure_counts(first_summary.get('failure_type_counts') or {})} |")
    guard = first_summary.get("sql_guard") or {}
    lines.append(f"| 输出列守卫 违规/已修复/残留（题） | {guard.get('violation_cases', 0)} / "
                 f"{guard.get('repaired_cases', 0)} / {guard.get('remaining_cases', 0)} |")
    lines.append(f"| 输出列守卫违规类型 | {_fmt_failure_counts(guard.get('violation_type_counts') or {})} |")
    lines.append(f"| 输出列守卫修复被拒绝（题） | {guard.get('rejected_cases', 0)}（"
                 f"{_fmt_failure_counts(guard.get('rejection_reasons') or {})}） |")
    lines.append("")
    lines.append(f"> {RECALL_SATURATION_NOTE}")
    lines.append(f"> {SCHEMA_TOKEN_NOTE}")
    lines.append("")

    lines.append("## 2. 分 category")
    lines.append("")
    lines.append("| category | count | EA | Precision@k | Context Precision | Table Recall | Full Recall |")
    lines.append("| --- | --- | --- | --- | --- | --- | --- |")
    for category, stats in first_summary["categories"].items():
        lines.append(
            f"| {category} | {stats['count']} | {_fmt(stats['ea'])} | {_fmt(stats.get('precision_at_k'))} | "
            f"{_fmt(stats.get('context_table_precision'))} | {_fmt(stats['table_recall'])} | {_fmt(stats['full_recall'])} |")
    lines.append("")

    lines.append("## 3. 失败类型分布")
    lines.append("")
    lines.append("| failure_type | 题数 | 题号 |")
    lines.append("| --- | --- | --- |")
    per_type: dict[str, list[str]] = defaultdict(list)
    for case in rounds[0]["cases"]:
        per_type[case.get("failure_type") or "unknown"].append(case["id"])
    for failure_type, ids in sorted(per_type.items()):
        lines.append(f"| {failure_type} | {len(ids)} | {', '.join(ids)} |")
    lines.append("")

    lines.append("## 4. 失败题清单（前 15 条）")
    lines.append("")
    failures = [c for c in rounds[0]["cases"]
                if c.get("ea") is not True or c.get("graph_error") or c.get("gold_exec_error")
                or c.get("predicted_exec_error") or c.get("validation_error")]
    if not failures:
        lines.append("无失败题。")
    else:
        lines.append("| id | category | failure_type | 列数 pred/gold | 召回表 | 问题 | 错误 | predicted_sql |")
        lines.append("| --- | --- | --- | --- | --- | --- | --- | --- |")
        for case in failures[:15]:
            lines.append(
                f"| {case['id']} | {case.get('category')} | {case.get('failure_type')} | "
                f"{_fmt(case.get('predicted_col_count'))}/{_fmt(case.get('gold_col_count'))} | "
                f"{_md_cell(case.get('retrieved_tables'), 120)} | {_md_cell(case['question'], 100)} | "
                f"{_md_cell(_failure_reason(case), 200)} | {_md_cell(case.get('predicted_sql'), 400)} |")
        if len(failures) > 15:
            lines.append("")
            lines.append(f"（共 {len(failures)} 条失败，仅展示前 15 条）")
    lines.append("")

    lines.append("## 5. Token 分项（按调用类别）")
    lines.append("")
    lines.append("| 调用类别 | 调用数均值 | input 均值 | output 均值 | total 均值 |")
    lines.append("| --- | --- | --- | --- | --- |")
    for category, stats in (tokens.get("by_category") or {}).items():
        lines.append(
            f"| {category} | {_fmt(stats.get('calls_mean'), 2)} | {_fmt(stats.get('input_tokens_mean'), 1)} | "
            f"{_fmt(stats.get('output_tokens_mean'), 1)} | {_fmt(stats.get('total_tokens_mean'), 1)} |")
    lines.append("")
    lines.append("> 说明：调用类别按 prompt 特征识别（generate_sql / repair_sql_columns / "
                 "filter_table_info / filter_metric_info / correct_sql / keyword_extend / other），同一调用按 run_id 去重。")
    lines.append("")

    lines.append("## 6. 阶段耗时（单位 ms）")
    lines.append("")
    lines.append("| 阶段 | 出现次数 | mean | P95 |")
    lines.append("| --- | --- | --- | --- |")
    stage_summary = rounds[0].get("stage_summary") or {}
    for stage, stats in stage_summary.items():
        note = "（并行）" if stage in PARALLEL_STAGES else ""
        lines.append(f"| {stage}{note} | {stats['count']} | {_fmt(stats['mean_ms'], 1)} | {_fmt(stats['p95_ms'], 1)} |")
    lines.append("")
    lines.append("> 说明：custom chunk 的 `{\"stage\": label}` 视为节点开始时刻，相邻 stage 的时间差为上一阶段的观测耗时，最后一阶段到结束为自身耗时。")
    lines.append("> 三路召回（召回字段信息 / 召回字段值 / 召回指标信息）与两路筛选（筛选表信息 / 筛选指标信息）为并行分支，其阶段耗时按实际到达顺序观测，为观测值而非独占耗时。")
    lines.append("")

    if len(rounds) > 1 and comparison:
        lines.append("## 7. 两轮对比")
        lines.append("")
        if comparison["unstable"]:
            lines.append("**⚠ 不稳定（EA / Recall / Precision 差值 > 4pp）**")
            lines.append("")
        lines.append("| 指标 | 差值 |")
        lines.append("| --- | --- |")
        lines.append(f"| EA | {_fmt(comparison['ea_diff_pp'], 2)} pp |")
        lines.append(f"| Precision@k | {_fmt(comparison.get('precision_at_k_diff_pp'), 2)} pp |")
        lines.append(f"| Context Table Precision | {_fmt(comparison.get('context_table_precision_diff_pp'), 2)} pp |")
        lines.append(f"| Full Recall | {_fmt(comparison['full_recall_diff_pp'], 2)} pp |")
        lines.append(f"| Schema Token | {_fmt(comparison.get('schema_token_diff_pct'), 2)} % |")
        lines.append(f"| P95 延迟 | {_fmt(comparison['p95_latency_diff_ms'], 1)} ms |")
        lines.append("")
        lines.append(f"变化题号（EA 或 retrieved_tables 变化）：{len(comparison['changed_cases'])} 题")
        lines.append("")
        if comparison["changed_cases"]:
            lines.append("| id | EA（第1轮 → 第2轮） | failure_type（第1轮 → 第2轮） | retrieved_tables（第1轮 → 第2轮） |")
            lines.append("| --- | --- | --- | --- |")
            for item in comparison["changed_cases"]:
                lines.append(
                    f"| {item['id']} | {_fmt(item['ea'][0])} → {_fmt(item['ea'][1])} | "
                    f"{item.get('failure_type', ['-', '-'])[0]} → {item.get('failure_type', ['-', '-'])[1]} | "
                    f"{_md_cell(item['retrieved_tables'][0], 200)} → {_md_cell(item['retrieved_tables'][1], 200)} |")
        else:
            lines.append("两轮之间 EA 与 retrieved_tables 均无变化。")
        lines.append("")

    lines.append("## 复现命令")
    lines.append("")
    lines.append("```powershell")
    lines.append(repro)
    lines.append("```")
    lines.append("")
    return "\n".join(lines)


def _fmt_failure_counts(counts: dict[str, int]) -> str:
    if not counts:
        return "-"
    return "；".join(f"{name}={count}" for name, count in sorted(counts.items()))


def _guard_brief(case: dict) -> str:
    """单题输出列守卫摘要：`触发类型>接受/拒绝`，无违规为 `-`。"""
    violations = case.get("guard_violations") or []
    if not violations:
        return "-"
    types = [str(item).split(":", 1)[0].strip() for item in violations]
    brief = "+".join(types)
    if case.get("guard_repaired"):
        brief += "->repaired"
        remaining = [str(item).split(":", 1)[0].strip() for item in (case.get("guard_remaining") or [])]
        brief += "+".join(remaining) if remaining else "（clean）"
    elif case.get("guard_repair_rejected"):
        brief += f"->rejected({case['guard_repair_rejected']})"
    return brief


# ---------------------------------------------------------------------------
# 主流程
# ---------------------------------------------------------------------------
def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


def _load_dataset(path: Path) -> list[dict]:
    records: list[dict] = []
    with path.open("r", encoding="utf-8-sig") as handle:
        for line in handle:
            line = line.strip()
            if line:
                records.append(json.loads(line))
    return records


def _resolve_path(raw: str, fallback_root: Path) -> Path:
    candidate = Path(raw)
    if candidate.is_absolute():
        return candidate.resolve()
    if candidate.exists():
        return candidate.resolve()
    return (fallback_root / candidate).resolve()


def _version_of(package: str) -> str | None:
    try:
        return importlib.metadata.version(package)
    except importlib.metadata.PackageNotFoundError:
        return None


def _print_summary(tag: str, summary: dict, json_path: Path, md_path: Path) -> None:
    latency = summary["latency_ms"]
    tokens = summary["tokens"]
    generate_sql = summary.get("generate_sql") or {}
    print("=" * 68)
    print(f"评测完成 tag={tag}  题目 {summary['total']}（完成 {summary['completed']} / 失败 {summary['failed']}）")
    print(f"EA {_fmt(summary['ea'])}  P@k {_fmt(summary['precision_at_k'])}  "
          f"Context Precision {_fmt(summary['context_table_precision'])}  "
          f"Table Recall {_fmt(summary['table_recall'])}  Full Recall {_fmt(summary['full_recall'])}")
    print(f"Avg Recalled/Context Tables {_fmt(summary['avg_recalled_tables'], 2)}/"
          f"{_fmt(summary['avg_context_tables'], 2)}  "
          f"Schema Token {_fmt(summary['avg_schema_token'], 1)}（cl100k_base 代理）  "
          f"Context Columns {_fmt(summary['avg_context_columns'], 1)}")
    print(f"failure_type: {_fmt_failure_counts(summary.get('failure_type_counts') or {})}")
    guard = summary.get("sql_guard") or {}
    print(f"输出列守卫 违规/已修复/残留（题）: {guard.get('violation_cases', 0)} / "
          f"{guard.get('repaired_cases', 0)} / {guard.get('remaining_cases', 0)}; "
          f"违规类型: {_fmt_failure_counts(guard.get('violation_type_counts') or {})}")
    print(f"输出列守卫 修复被拒绝（题）: {guard.get('rejected_cases', 0)} "
          f"({_fmt_failure_counts(guard.get('rejection_reasons') or {})})")
    print(f"校验错误率 {_fmt(summary['sql_validation_error_rate'])}  执行错误率 {_fmt(summary['predicted_exec_error_rate'])}")
    print(f"延迟 mean {_fmt(latency['mean'], 1)}ms  P50 {_fmt(latency['p50'], 1)}ms  "
          f"P95 {_fmt(latency['p95'], 1)}ms  P99 {_fmt(latency['p99'], 1)}ms  max {_fmt(latency['max'], 1)}ms")
    print(f"Token 均值 in/out/total {_fmt(tokens['input_mean'], 1)}/{_fmt(tokens['output_mean'], 1)}/"
          f"{_fmt(tokens['total_mean'], 1)}  LLM 调用均值 {_fmt(tokens['llm_calls_mean'], 2)}")
    print(f"generate_sql 调用/Token in/out/total 均值 {_fmt(generate_sql.get('calls_mean'), 2)} / "
          f"{_fmt(generate_sql.get('input_tokens_mean'), 1)} / {_fmt(generate_sql.get('output_tokens_mean'), 1)} / "
          f"{_fmt(generate_sql.get('total_tokens_mean'), 1)}")
    print(f"报告: {json_path}")
    print(f"      {md_path}")
    print("=" * 68)


async def run(args: argparse.Namespace) -> int:
    if args.split == "holdout20" and not args.allow_holdout:
        print("[FAIL] --split holdout20 必须显式提供 --allow-holdout（holdout 本轮不应运行）", file=sys.stderr)
        return 2
    if args.split == "holdout20":
        print("[WARN] 显式启用 holdout20：holdout 运行配额将被消耗，结果不可用于日常回归", file=sys.stderr)

    dataset_path = _resolve_path(args.dataset, PROJECT_ROOT)
    if not dataset_path.exists():
        print(f"[FAIL] 数据集不存在: {dataset_path}", file=sys.stderr)
        return 2
    dataset_sha256 = _sha256(dataset_path)

    split_file_path: Path | None = None
    split_sha256: str | None = None
    allowed_ids: set[str] | None = None
    if args.split != "all":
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
        split_key = "dev" if args.split == "dev30" else "holdout"
        allowed_ids = set(split_data.get(split_key) or [])
        if not allowed_ids:
            print(f"[FAIL] 划分文件缺少 {split_key} 题号列表: {split_file_path}", file=sys.stderr)
            return 2

    records = _load_dataset(dataset_path)
    index = {record["id"]: record for record in records}
    # 按 split 过滤时保持原数据集顺序
    selected = [record for record in records if allowed_ids is None or record["id"] in allowed_ids]
    if args.ids:
        wanted = [item.strip() for item in args.ids.split(",") if item.strip()]
        missing = [item for item in wanted if item not in index]
        if missing:
            print(f"[FAIL] 数据集中不存在题号: {missing}", file=sys.stderr)
            return 2
        out_of_split = [item for item in wanted if item not in {record["id"] for record in selected}]
        if out_of_split:
            print(f"[WARN] 题号不在 split={args.split} 范围内，已跳过: {out_of_split}", file=sys.stderr)
        selected = [index[item] for item in wanted if item in index and item not in out_of_split]
    if args.limit is not None:
        selected = selected[:args.limit]
    if not selected:
        print(f"[FAIL] split={args.split} 过滤后没有可评测题目", file=sys.stderr)
        return 2

    request_id_ctx_var.set("eval")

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
    rounds: list[dict] = []
    try:
        for round_index in range(1, args.rounds + 1):
            print(f"\n[round {round_index}/{args.rounds}] 开始，共 {len(selected)} 题")
            cases: list[dict] = []
            for position, case in enumerate(selected, start=1):
                print(f"  ({position}/{len(selected)}) {case['id']} {case['question']}", flush=True)
                result = await run_case(case, repos, args.timeout)
                cases.append(result)
                print(
                    f"      ea={_fmt(result['ea'])} tr={_fmt(result['table_recall'])} "
                    f"full={_fmt(result['full_recall'])} p@k={_fmt(result['precision_at_k'])} "
                    f"ctxP={_fmt(result['context_table_precision'])} schema_tok={result['schema_token']} "
                    f"failure={result['failure_type']} latency={_fmt(result['latency_ms'], 1)}ms "
                    f"tokens={result['tokens']['total_tokens']} calls={result['tokens']['llm_calls']} "
                    f"gen_sql_in={result['generate_sql_input_tokens']} "
                    f"guard={_guard_brief(result)}",
                    flush=True,
                )
            rounds.append({
                "round": round_index,
                "summary": build_summary(cases),
                "stage_summary": build_stage_summary(cases),
                "cases": cases,
            })
    finally:
        for closer in (dw_client_manager.close, meta_client_manager.close,
                       es_client_manager.close, qdrant_client_manager.close):
            try:
                await closer()
            except Exception:  # noqa: BLE001
                pass

    finished_at = datetime.now()
    comparison = compare_rounds(rounds[0], rounds[1]) if len(rounds) > 1 else None

    stamp = finished_at.strftime("%Y%m%d_%H%M%S")
    out_dir = _resolve_path(args.out_dir, PROJECT_ROOT)
    out_dir.mkdir(parents=True, exist_ok=True)
    json_path = out_dir / f"{args.tag}_{stamp}.json"
    md_path = out_dir / f"{args.tag}_{stamp}.md"

    repro_parts = [".venv/Scripts/python.exe eval/run_eval.py", f"--tag {args.tag}",
                   f"--split {args.split}"]
    ablate_names = list(getattr(args, "ablate_names", []) or [])
    ablation_flags = dict(getattr(args, "ablation_flags", None)
                          or {flag: False for flag in ABLATION_FLAGS})
    if ablate_names:
        repro_parts.append(f"--ablate {','.join(ablate_names)}")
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
    if args.rounds != 1:
        repro_parts.append(f"--rounds {args.rounds}")
    if args.timeout != 180.0:
        repro_parts.append(f"--timeout {args.timeout}")
    if args.schema_render is not None:
        repro_parts.append(f"--schema-render {args.schema_render}")
    if args.max_examples is not None:
        repro_parts.append(f"--max-examples {args.max_examples}")
    if args.column_threshold is not None:
        repro_parts.append(f"--column-threshold {args.column_threshold}")
    if args.column_limit is not None:
        repro_parts.append(f"--column-limit {args.column_limit}")
    repro = " ".join(repro_parts)

    effective_config = {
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
        "ablation": ablation_flags,
    }
    overrides = {
        key: value for key, value in {
            "schema_render_mode": args.schema_render,
            "max_examples": args.max_examples,
            "column_score_threshold": args.column_threshold,
            "column_limit": args.column_limit,
        }.items() if value is not None
    }

    meta = {
        "tag": args.tag,
        "started_at": started_at.strftime("%Y-%m-%d %H:%M:%S"),
        "finished_at": finished_at.strftime("%Y-%m-%d %H:%M:%S"),
        "duration_s": round((finished_at - started_at).total_seconds(), 2),
        "split": args.split,
        "split_file": str(split_file_path) if split_file_path else None,
        "split_sha256": split_sha256,
        "dataset_sha256": dataset_sha256,
        "selected_count": len(selected),
        "holdout_run": args.split == "holdout20",
        "allow_holdout": bool(args.allow_holdout),
        "dataset": {
            "path": str(dataset_path),
            "sha256": dataset_sha256,
            "count": len(records),
            "selected_count": len(selected),
        },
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
        "image": None,
        "rounds": args.rounds,
        "timeout": args.timeout,
        "limit": args.limit,
        "ids_filter": args.ids,
        "effective_config": effective_config,
        "overrides": overrides,
        "ablate": ablate_names,
        "ablation": ablation_flags,
        "repro_command": repro,
    }

    payload = {
        "meta": meta,
        "rounds": rounds,
    }
    if comparison is not None:
        payload["comparison"] = comparison

    json_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    md_path.write_text(render_markdown(meta, rounds, comparison, repro), encoding="utf-8")

    _print_summary(args.tag, rounds[0]["summary"], json_path, md_path)
    if comparison is not None:
        print(f"两轮对比: EA Δ {_fmt(comparison['ea_diff_pp'], 2)}pp  "
              f"P@k Δ {_fmt(comparison.get('precision_at_k_diff_pp'), 2)}pp  "
              f"Context Precision Δ {_fmt(comparison.get('context_table_precision_diff_pp'), 2)}pp  "
              f"Full Recall Δ {_fmt(comparison['full_recall_diff_pp'], 2)}pp  "
              f"Schema Token Δ {_fmt(comparison.get('schema_token_diff_pct'), 2)}%  "
              f"P95 Δ {_fmt(comparison['p95_latency_diff_ms'], 1)}ms  "
              f"不稳定={comparison['unstable']}  变化题 {len(comparison['changed_cases'])}")
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="NL2SQL 离线评测 runner（直连 LangGraph）")
    parser.add_argument("--dataset", default=DEFAULT_DATASET, help="数据集 JSONL 路径")
    parser.add_argument("--tag", default="baseline", help="报告标签")
    parser.add_argument("--rounds", type=int, default=1, choices=(1, 2), help="评测轮次（1 或 2）")
    parser.add_argument("--limit", type=int, default=None, help="只跑前 N 题（调试）")
    parser.add_argument("--ids", default=None, help="只跑指定题号，逗号分隔，如 Q001,Q005")
    parser.add_argument("--split", default="dev30", choices=("dev30", "holdout20", "all"),
                        help="评测划分（默认 dev30）")
    parser.add_argument("--split-file", default=DEFAULT_SPLIT_FILE, help="dev/holdout 划分文件路径")
    parser.add_argument("--allow-holdout", action="store_true",
                        help="显式允许运行 holdout20（默认拒绝）")
    parser.add_argument("--out-dir", default=DEFAULT_OUT_DIR, help="报告输出目录")
    parser.add_argument("--timeout", type=float, default=180.0, help="单题超时秒数")
    parser.add_argument("--schema-render", default=None, choices=("verbose", "compact"),
                        help="覆盖 generation.schema_render_mode（默认用 conf/app_config.yaml）")
    parser.add_argument("--max-examples", type=int, default=None,
                        help="覆盖 generation.max_examples（默认用 conf/app_config.yaml）")
    parser.add_argument("--column-threshold", type=float, default=None,
                        help="覆盖 retrieval.column_score_threshold（默认用 conf/app_config.yaml）")
    parser.add_argument("--column-limit", type=int, default=None,
                        help="覆盖 retrieval.column_limit（默认用 conf/app_config.yaml）")
    parser.add_argument("--ablate", default=None,
                        help="B3 消融：绝对语义（从全 false 起算并覆盖 conf 的 ablation），"
                             "逗号列表，支持 metric,keyword,filter_table,value")
    return parser


def parse_ablate(raw: str | None) -> tuple[list[str], dict[str, bool]]:
    """把 --ablate 解析为 (CLI 名称列表, 全部 5 个开关的实际取值)。"""
    names = [item.strip() for item in (raw or "").split(",") if item.strip()]
    unknown = [name for name in names if name not in ABLATE_MAP]
    if unknown:
        raise SystemExit(f"[FAIL] 未知的消融项: {unknown}（可选 {sorted(ABLATE_MAP)}）")
    flags = {flag: False for flag in ABLATION_FLAGS}
    for name in dict.fromkeys(names):
        for flag in ABLATE_MAP[name]:
            flags[flag] = True
    return list(dict.fromkeys(names)), flags


def apply_ablation(args: argparse.Namespace) -> None:
    """把 --ablate 写入全局 app_config.ablation（只影响本次进程）。

    未提供 --ablate 时以 conf/app_config.yaml 为准，仅记录实际取值。
    """
    if args.ablate is None:
        flags = {flag: bool(getattr(app_config.ablation, flag)) for flag in ABLATION_FLAGS}
        names = [name for name, mapped in ABLATE_MAP.items() if all(flags[flag] for flag in mapped)]
        args.ablate_names = names
        args.ablation_flags = flags
        if any(flags.values()):
            active = ", ".join(f"{flag}=True" for flag, value in flags.items() if value)
            print(f"[ablation] 读取 conf/app_config.yaml 的 ablation: {active}", file=sys.stderr)
        return

    names, flags = parse_ablate(args.ablate)
    for flag, value in flags.items():
        setattr(app_config.ablation, flag, value)
    args.ablate_names = names
    args.ablation_flags = flags
    if names:
        active = ", ".join(f"{flag}=True" for flag, value in flags.items() if value)
        print(f"[ablation] --ablate {','.join(names)} 生效: {active}", file=sys.stderr)


def apply_overrides(args: argparse.Namespace) -> None:
    """把 CLI 覆盖写入全局 app_config（只影响本次进程，默认不覆盖）。"""
    if args.schema_render is not None:
        app_config.generation.schema_render_mode = args.schema_render
    if args.max_examples is not None:
        if args.max_examples < 1:
            raise ValueError("--max-examples 必须 >= 1")
        app_config.generation.max_examples = args.max_examples
    if args.column_threshold is not None:
        app_config.retrieval.column_score_threshold = args.column_threshold
    if args.column_limit is not None:
        if args.column_limit < 1:
            raise ValueError("--column-limit 必须 >= 1")
        app_config.retrieval.column_limit = args.column_limit
    if args.schema_render or args.max_examples is not None or args.column_threshold is not None \
            or args.column_limit is not None:
        print(f"[config] 生效值: schema_render_mode={app_config.generation.schema_render_mode}, "
              f"max_examples={app_config.generation.max_examples}, "
              f"column_score_threshold={app_config.retrieval.column_score_threshold}, "
              f"column_limit={app_config.retrieval.column_limit}", file=sys.stderr)


def main() -> int:
    args = build_parser().parse_args()
    apply_overrides(args)
    apply_ablation(args)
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
