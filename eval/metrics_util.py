"""评测指标工具：Precision@k / Context Table Precision / Schema Token / Failure Type。

说明：
- `schema_token` 使用 `cl100k_base` 估算，属于**代理口径**，不是 DeepSeek 实际计费 token，
  仅用于同一数据集内的相对比较。
- Precision@k 中 k = recalled 表数（即召回集合规模），recalled 为空时记 0。
"""

from __future__ import annotations

from functools import lru_cache
from typing import Any, Iterable

from app.agent.schema_renderer import render_schema
from app.agent.sql_column_guard import check_sql
from app.config.app_config import app_config

ENCODING_NAME = "cl100k_base"


@lru_cache(maxsize=1)
def _encoding():
    import tiktoken

    return tiktoken.get_encoding(ENCODING_NAME)


def count_tokens(text: str) -> int:
    if not text:
        return 0
    return len(_encoding().encode(text))


def schema_text_of(table_infos: Iterable[dict] | None) -> str:
    """与 generate_sql prompt 中 `{table_infos}` 的渲染口径保持一致（同一个 renderer + 当前 config）。"""
    return render_schema(table_infos, mode=app_config.generation.schema_render_mode,
                         max_examples=app_config.generation.max_examples)


def ratio(numerator: int, denominator: int, *, empty_value: float | None = 0.0) -> float | None:
    if not denominator:
        return empty_value
    return round(numerator / denominator, 4)


def precision_at_k(gold_tables: list[str] | None, recalled_tables: list[str] | None) -> float:
    """|gold ∩ recalled| / |recalled|，recalled 为空记 0。"""
    gold = set(gold_tables or [])
    recalled = set(recalled_tables or [])
    return ratio(len(gold & recalled), len(recalled), empty_value=0.0) or 0.0


def context_table_precision(gold_tables: list[str] | None, context_tables: list[str] | None) -> float:
    """|gold ∩ context| / |context|，context 为空记 0。"""
    gold = set(gold_tables or [])
    context = set(context_tables or [])
    return ratio(len(gold & context), len(context), empty_value=0.0) or 0.0


def context_column_count(table_infos: Iterable[dict] | None) -> int:
    total = 0
    for table_info in table_infos or []:
        if isinstance(table_info, dict):
            total += len(table_info.get("columns") or [])
    return total


def result_col_count(rows: list[dict] | None) -> int | None:
    """结果列数（取首行的 key 数）；无结果行时无法判定，返回 None。"""
    if not rows:
        return None
    first = rows[0]
    if isinstance(first, dict):
        return len(first)
    return None


def _guard_violation_types(question: str, sql: str) -> set[str]:
    """用确定性守卫判定违规类型，替代按 SQL 文本形态猜测的宽松正则。"""
    return {item.get("type") for item in check_sql(question or "", sql or "")}


def classify_failure(
        *,
        ea: bool | None,
        graph_error: str | None,
        validation_error: str | None,
        exec_error: str | None,
        gold_col_count: int | None,
        predicted_col_count: int | None,
        sql: str,
        question: str = "",
) -> str:
    """按优先级输出 failure_type：
    timeout → graph_error → validation_error → exec_error → success
    → group_granularity（由输出列守卫判定）→ output_shape → result_mismatch
    """
    if graph_error:
        if "timeout" in graph_error.lower():
            return "timeout"
        return "graph_error"
    if validation_error:
        return "validation_error"
    if exec_error:
        return "exec_error"
    if ea is True:
        return "success"
    if "group_granularity" in _guard_violation_types(question, sql):
        return "group_granularity"
    if (gold_col_count is not None and predicted_col_count is not None
            and predicted_col_count != gold_col_count):
        return "output_shape"
    return "result_mismatch"
