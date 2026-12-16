"""T12：默认语义指标上下文注入（确定性、无 LLM/TEI 依赖）。

从 meta.metric_info（T11 语义表）读取指标定义，按“指标名/同义词/别名 是否出现在当前问题”
匹配相关指标，把 definition/aggregation/default_time_range/dimension_constraints/synonyms/owner
注入 state.metric_infos，供 generate_sql/correct_sql prompt 使用。
可通过 `app_config.ablation.skip_semantic_metric_context` 关闭做 on/off 消融。
"""
from __future__ import annotations

import time

from langgraph.runtime import Runtime

from app.agent.context import DataAgentContext
from app.agent.observability import elapsed_ms, emit
from app.agent.sql_column_guard import current_question
from app.agent.state import DataAgentState, MetricInfoState
from app.config.app_config import app_config
from app.core.logging import logger

SEMANTIC_FIELDS = (
    "definition",
    "aggregation",
    "default_time_range",
    "dimension_constraints",
    "synonyms",
    "owner",
)


def metric_row_to_state(row) -> dict:
    """把 MetricInfoMySQL/对象转为含完整语义字段的 MetricInfoState 字典。"""
    state: dict = {
        "name": getattr(row, "name", None) or getattr(row, "id", ""),
        "description": getattr(row, "description", None) or "",
        "alias": list(getattr(row, "alias", None) or []),
    }
    for field in SEMANTIC_FIELDS:
        value = getattr(row, field, None)
        if value is not None:
            state[field] = value
    return state


def select_semantic_metrics(query: str, rows) -> list[dict]:
    """确定性匹配：指标名/同义词/别名（长度>=2）是当前问题子串即命中；按行顺序稳定输出。"""
    text = str(query or "")
    if not text.strip():
        return []
    matched: list[dict] = []
    seen: set[str] = set()
    for row in rows:
        item = metric_row_to_state(row)
        name = str(item.get("name") or "")
        if not name or name in seen:
            continue
        terms = [name, *[str(x) for x in (item.get("synonyms") or [])],
                 *[str(x) for x in (item.get("alias") or [])]]
        if any(len(term.strip()) >= 2 and term.strip() in text for term in terms):
            matched.append(item)
            seen.add(name)
    return matched


async def semantic_metric_context(state: DataAgentState, runtime: Runtime[DataAgentContext]):
    start = time.perf_counter()
    writer = runtime.stream_writer
    writer({"stage": "注入指标语义上下文"})
    existing = [dict(metric) for metric in (state.get("metric_infos") or []) if isinstance(metric, dict)]
    if app_config.ablation.skip_semantic_metric_context:
        logger.info("消融开关生效：跳过语义指标上下文注入（skip_semantic_metric_context=True）")
        emit("node_end", step_id="semantic_metric_context", tool_name="semantic_metric_context",
             behavior=state.get("behavior"), output_guard_blocked=False,
             duration_ms=elapsed_ms(start), status="ok", skipped=True, injected=0)
        return {"metric_infos": existing}

    repo = runtime.context["meta_mysql_repository"]
    rows = await repo.get_metric_infos()
    query_text = current_question(state.get("query") or "")
    matched = select_semantic_metrics(query_text, rows)

    by_name: dict[str, dict] = {str(m.get("name")): m for m in existing if m.get("name")}
    injected = 0
    enriched = 0
    for item in matched:
        name = str(item["name"])
        if name in by_name:
            target = by_name[name]
            changed = False
            for field in SEMANTIC_FIELDS:
                value = item.get(field)
                if value not in (None, "", []) and target.get(field) in (None, "", []):
                    target[field] = value
                    changed = True
            if changed:
                enriched += 1
        else:
            by_name[name] = item
            injected += 1

    result: list[MetricInfoState] = list(by_name.values())
    logger.info(
        f"语义指标上下文注入：matched={[m['name'] for m in matched]} "
        f"injected={injected} enriched={enriched} total={len(result)}"
    )
    emit("node_end", step_id="semantic_metric_context", tool_name="semantic_metric_context",
         behavior=state.get("behavior"), output_guard_blocked=False,
         duration_ms=elapsed_ms(start), status="ok", skipped=False,
         matched=len(matched), injected=injected, enriched=enriched,
         total_metrics=len(result))
    return {"metric_infos": result}
