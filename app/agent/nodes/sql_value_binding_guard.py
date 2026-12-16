"""D0-1 取值绑定守卫：SQL 必须把问题里的显式实体取值绑定进查询条件。

生成 SQL 后检查 `bound_values`（或 entity_candidates 中 must_bind 的值）是否出现在 SQL 中；
未出现则用 `repair_value_binding.prompt` 只修复一次；仍不通过 → behavior=no_data，绝不执行。
"""

import time

from langchain_core.output_parsers import StrOutputParser
from langchain_core.prompts import PromptTemplate
from langgraph.runtime import Runtime

from app.agent.context import DataAgentContext
from app.agent.entity_values import check_value_binding, render_binding_violation
from app.agent.history import render_history_block
from app.agent.nodes.sql_output_guard import normalize_sql_candidate
from app.agent.llm import llm
from app.agent.observability import elapsed_ms, emit, redact_text
from app.agent.state import DataAgentState
from app.core.logging import logger
from app.prompt.prompt_loader import load_prompt

_SELECT_START = ("SELECT", "WITH")


def _bound_values(state: DataAgentState) -> list[str]:
    bound = [str(value).strip() for value in (state.get("bound_values") or []) if str(value).strip()]
    if bound:
        return bound
    return [
        str(item.get("value") or "").strip()
        for item in (state.get("entity_candidates") or [])
        if isinstance(item, dict) and item.get("confidence") == "must_bind"
        and str(item.get("value") or "").strip()
    ]


async def repair_value_binding_once(query: str, sql: str, missing: list[str], table_infos) -> dict:
    """一次修复尝试：返回 {"accepted", "repaired_sql"}；结果非法或不通过绑定检查则不采纳。"""
    try:
        prompt = PromptTemplate(template=load_prompt("repair_value_binding"),
                                input_variables=["query", "sql", "missing_values", "table_infos"])
        chain = prompt | llm | StrOutputParser()
        raw = await chain.ainvoke({
            "query": query,
            "sql": sql,
            "missing_values": render_binding_violation(missing),
            "table_infos": table_infos,
        })
        repaired_sql = normalize_sql_candidate(raw)
        if not repaired_sql or not repaired_sql.lstrip().upper().startswith(_SELECT_START):
            logger.warning(f"取值绑定修复结果非法（非 SELECT/WITH）：{raw!r}")
            return {"accepted": False, "repaired_sql": None}
        if check_value_binding(repaired_sql, missing):
            logger.warning(f"取值绑定修复后仍未绑定：{missing}；SQL: {repaired_sql}")
            return {"accepted": False, "repaired_sql": repaired_sql}
        return {"accepted": True, "repaired_sql": repaired_sql}
    except Exception as e:  # noqa: BLE001
        logger.error(f"取值绑定修复调用失败：{e}")
        return {"accepted": False, "repaired_sql": None}


async def sql_value_binding_guard(state: DataAgentState, runtime: Runtime[DataAgentContext]):
    start = time.perf_counter()
    emit("node_start", step_id="value_guard", tool_name="sql_value_binding_guard",
         behavior=state.get("behavior"), output_guard_blocked=state.get("output_guard_blocked"))
    writer = runtime.stream_writer
    writer({"stage": "取值绑定守卫"})

    bound_values = _bound_values(state)
    if not bound_values:
        emit("node_end", step_id="value_guard", tool_name="sql_value_binding_guard",
             behavior=state.get("behavior"), output_guard_blocked=False,
             duration_ms=elapsed_ms(start), status="ok", bound_values=0, missing=0)
        return {"value_binding_missing": []}

    sql = str(state.get("sql") or "")
    missing = check_value_binding(sql, bound_values)
    if not missing:
        emit("node_end", step_id="value_guard", tool_name="sql_value_binding_guard",
             behavior=state.get("behavior"), output_guard_blocked=False,
             duration_ms=elapsed_ms(start), status="ok", bound_values=len(bound_values), missing=0)
        return {"value_binding_missing": []}

    logger.warning(f"取值绑定守卫：SQL 未绑定取值 {missing}，尝试一次修复；SQL: {sql}")
    repair_query = state.get("query") or ""
    if state.get("followup_carry"):
        history_block = render_history_block(state)
        if history_block:
            repair_query = f"{repair_query}\n{history_block}"
    outcome = await repair_value_binding_once(
        repair_query, sql, missing, state.get("table_infos") or [])
    if outcome["accepted"]:
        logger.info(f"取值绑定守卫：修复成功，SQL: {outcome['repaired_sql']}")
        emit("node_end", step_id="value_guard", tool_name="sql_value_binding_guard",
             behavior=state.get("behavior"), output_guard_blocked=False,
             duration_ms=elapsed_ms(start), status="ok", bound_values=len(bound_values),
             missing=len(missing), repaired=True)
        return {
            "sql": outcome["repaired_sql"],
            "value_binding_repaired": True,
            "value_binding_missing": missing,
        }

    message = (f"问题中的取值{'、'.join(f'「{value}」' for value in missing)}"
               f"未能在查询条件中绑定，为避免返回全量聚合结果，已停止执行；"
               f"请确认取值是否存在于库中或补充过滤条件。")
    logger.info(f"取值绑定守卫：修复失败，返回 no_data；missing={missing}")
    writer({"message": message})
    emit("node_end", step_id="value_guard", tool_name="sql_value_binding_guard",
         behavior="no_data", output_guard_blocked=False, duration_ms=elapsed_ms(start),
         status="blocked", error_code="guard_block", bound_values=len(bound_values),
         missing=len(missing), repaired=False, sql=redact_text(sql))
    return {
        "behavior": "no_data",
        "message": message,
        "no_data_reason": message,
        "sql": "",
        "intercept_reason": f"value_not_bound:{','.join(missing)}",
        "value_binding_missing": missing,
        "value_binding_rejected": "unbound_after_repair",
    }
