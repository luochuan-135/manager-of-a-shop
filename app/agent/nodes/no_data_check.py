"""D0-1 no_data_check：问题中的显式实体取值必须先在维表里确认存在。

候选来源优先 `state["entity_candidates"]`（behavior_router 召回），为空时回退旧的
`value_probe`（向后兼容）。任一取值不存在 → behavior=no_data，不生成/执行 SQL；
全部存在 → 记录 bound_values 继续 answer 流程；同维表组合为空只记录 value_combo_empty。
"""

import time

from langgraph.runtime import Runtime

from app.agent.context import DataAgentContext
from app.agent.observability import classify_error, elapsed_ms, emit
from app.agent.state import DataAgentState
from app.core.logging import logger
from app.repositories.mysql.dw_mysql_repository import DIMENSION_TARGETS

COLUMN_LABELS = {
    "brand": "品牌",
    "category": "商品品类",
    "product_name": "商品",
    "member_level": "会员等级",
    "customer_name": "客户",
    "gender": "性别",
    "province": "省份",
    "region_name": "大区",
}


def build_no_data_message(column_hint: str, value: str) -> str:
    label = COLUMN_LABELS.get(column_hint, "维度值")
    return f"未在库中找到“{value}”（{label}），暂无法回答；请确认取值或换一个可用的值。"


def _collect_candidates(state: DataAgentState) -> list[dict]:
    """候选优先取 entity_candidates；为空时回退旧 value_probe。"""
    candidates: list[dict] = []
    for item in state.get("entity_candidates") or []:
        if not isinstance(item, dict):
            continue
        value = str(item.get("value") or "").strip()
        if not value:
            continue
        candidates.append({
            "value": value,
            "column_hint": str(item.get("column_hint") or "").strip() or None,
        })
    if candidates:
        return candidates

    probe = state.get("value_probe") or {}
    value = str(probe.get("value") or "").strip()
    if value:
        candidates.append({
            "value": value,
            "column_hint": str(probe.get("column_hint") or "").strip() or None,
        })
    return candidates


def _continue_behavior(state: DataAgentState) -> str:
    """探测通过后保持原有行为：needs_value_check 归一为 answer，default 必须保留。"""
    incoming = state.get("behavior")
    return incoming if incoming in ("answer", "default") else "answer"


async def no_data_check(state: DataAgentState, runtime: Runtime[DataAgentContext]):
    start = time.perf_counter()
    emit("node_start", step_id="no_data_check", tool_name="no_data_check",
         behavior=state.get("behavior"), output_guard_blocked=state.get("output_guard_blocked"))
    writer = runtime.stream_writer
    writer({"stage": "维度值探测"})

    candidates = _collect_candidates(state)
    if not candidates:
        logger.info("no_data_check: 无 entity_candidates / value_probe，按 answer 继续")
        emit("node_end", step_id="no_data_check", tool_name="no_data_check",
             behavior=_continue_behavior(state), output_guard_blocked=False,
             duration_ms=elapsed_ms(start), status="ok", candidates=0, no_data=False)
        return {"behavior": _continue_behavior(state)}

    repository = runtime.context["dw_mysql_repository"]
    resolved: list[tuple[str, str]] = []
    try:
        for candidate in candidates:
            value = candidate["value"]
            hits = await repository.dimension_value_exists_any(value)
            if not hits:
                message = build_no_data_message(candidate.get("column_hint") or "", value)
                logger.info(f"no_data_check: 取值不存在 value={value}，返回 no_data")
                writer({"message": message})
                emit("node_end", step_id="no_data_check", tool_name="no_data_check",
                     behavior="no_data", output_guard_blocked=False,
                     duration_ms=elapsed_ms(start), status="blocked", error_code="no_data",
                     candidates=len(candidates), no_data=True, matched=False)
                return {
                    "behavior": "no_data",
                    "message": message,
                    "no_data_reason": message,
                    "sql": "",
                    "intercept_reason": f"no_data: value_not_found:{value}",
                }
            hint = candidate.get("column_hint")
            if hint not in DIMENSION_TARGETS:
                hint = hits[0]
            resolved.append((hint, value))
    except Exception as e:  # noqa: BLE001
        # 探测失败不阻断主流程：降级为 answer，并显式记录原因
        logger.warning(f"no_data_check 探测失败，降级 answer: {e}")
        emit("node_end", step_id="no_data_check", tool_name="no_data_check",
             behavior=_continue_behavior(state), output_guard_blocked=False,
             duration_ms=elapsed_ms(start), status="degraded",
             error_code=classify_error(e), candidates=len(candidates), no_data=False)
        return {"behavior": _continue_behavior(state),
                "probe_error": f"{type(e).__name__}: {e}"}

    value_combo_empty = False
    if len(resolved) >= 2:
        tables = {DIMENSION_TARGETS[hint][0] for hint, _value in resolved}
        if len(tables) == 1:
            try:
                combination_exists = await repository.dimension_combination_exists(resolved)
                if combination_exists is False:
                    value_combo_empty = True
                    logger.info(f"no_data_check: 单值存在但组合为空 {resolved}（不判 no_data）")
            except Exception as e:  # noqa: BLE001
                logger.warning(f"no_data_check 组合探测失败，降级 answer: {e}")
                emit("node_end", step_id="no_data_check", tool_name="no_data_check",
                     behavior=_continue_behavior(state), output_guard_blocked=False,
                     duration_ms=elapsed_ms(start), status="degraded",
                     error_code=classify_error(e), candidates=len(candidates), no_data=False)
                return {"behavior": _continue_behavior(state),
                        "probe_error": f"{type(e).__name__}: {e}"}

    previous_bound = [str(v) for v in (state.get("bound_values") or []) if str(v).strip()]
    bound_values = list(dict.fromkeys([*previous_bound, *[value for _hint, value in resolved]]))
    logger.info(f"no_data_check: 取值全部存在 bound_values={bound_values}，继续 "
                f"{_continue_behavior(state)}")
    emit("node_end", step_id="no_data_check", tool_name="no_data_check",
         behavior=_continue_behavior(state), output_guard_blocked=False,
         duration_ms=elapsed_ms(start), status="ok", candidates=len(candidates),
         no_data=False, bound_values=len(bound_values), combo_empty=value_combo_empty)
    return {
        "behavior": _continue_behavior(state),
        "bound_values": bound_values,
        "value_combo_empty": value_combo_empty,
    }
