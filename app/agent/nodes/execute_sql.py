import time

from langgraph.runtime import Runtime

from app.agent.context import DataAgentContext
from app.agent.state import DataAgentState
from app.agent.nodes.sql_output_guard import classify_sql_output, NON_SQL_MESSAGE
from app.agent.observability import classify_error, elapsed_ms, emit, redact_text
from app.core.logging import logger
from app.repositories.mysql.dw_mysql_repository import DWMySQLRepository

# D0R2-1 行为态禁执行白名单：只有 answer/default（或老链路未写行为）才允许执行。
EXECUTABLE_BEHAVIORS = ("answer", "default")
DEFAULT_BLOCK_MESSAGE = "当前问题未获准执行查询，请补充指标、时间或维度后再试。"
GUARD_SOURCE = "execute_entry"


async def execute_sql(state: DataAgentState, runtime: Runtime[DataAgentContext]):
    """唯一 SQL 执行入口：先做 SQL 结构守卫复核，再做行为态白名单硬校验。

    判定顺序（写死）：
    1) 调 `sql_output_guard.classify_sql_output`（与拓扑守卫同一实现，不另写第二套规则）；
       不可执行 → 拒绝执行（不写“执行SQL语句”阶段、不调 DB、不改 behavior）；
    2) 守卫通过后才走行为态白名单：仅 answer/default/空（老链路）允许执行。
    结构拦截不递增 `forbidden_execution_attempts`（该计数只统计行为态禁执行）；
    行为态禁执行仍只记 1 次，且与结构拦截不叠加。行为被拒时不产生“执行SQL语句”阶段，
    且不改 behavior、不清空 clarify_question / default_assumption。
    """
    behavior_raw = state.get("behavior")
    behavior = str(behavior_raw).strip() if behavior_raw is not None else ""
    raw_sql = str(state.get("sql") or "").strip()
    attempts = int(state.get("forbidden_execution_attempts") or 0)
    behavior_allowed = (not behavior) or behavior in EXECUTABLE_BEHAVIORS
    start = time.perf_counter()
    emit("node_start", step_id="execute_sql", tool_name="execute_sql",
         behavior=behavior or None, output_guard_blocked=state.get("output_guard_blocked"),
         forbidden_execution_attempts=attempts, sql=redact_text(raw_sql))

    # 幂等：守卫已拦过且 sql 已被置空时，重复进入入口不得改写原因/叠加计数/重复 message
    if not raw_sql and bool(state.get("output_guard_blocked")) and behavior_allowed:
        emit("node_end", step_id="execute_sql", tool_name="execute_sql",
             behavior=behavior or None, output_guard_blocked=True,
             duration_ms=elapsed_ms(start), status="blocked", error_code="guard_block",
             executed=False, idempotent=True)
        return {
            "sql": "",
            "forbidden_execution_attempts": attempts,
            "forbidden_execution_reason": str(
                state.get("forbidden_execution_reason") or "guard_block:non_select_text"),
            "output_guard_blocked": True,
            "output_guard_blocked_reason": str(
                state.get("output_guard_blocked_reason") or "non_select_text:execute_entry"),
            "message": (str(state.get("message") or "").strip() or NON_SQL_MESSAGE),
            "intercept_reason": str(
                state.get("intercept_reason") or "sql_output_guard[execute_entry]: non_select_text"),
        }

    verdict = classify_sql_output(raw_sql, source_hint=GUARD_SOURCE)
    if not verdict["ok"]:
        reason = str(verdict["reason"])
        if not behavior_allowed:
            # 行为态硬约束优先归类，保证 clarify/no_data/non_sql 仍被拒且只记一次
            hard_reason = f"behavior_forbidden:{behavior}"
            message = str(state.get("message") or "").strip() or DEFAULT_BLOCK_MESSAGE
            logger.warning(
                f"禁执行硬约束拒绝执行: reason={hard_reason}（结构守卫亦为 {reason}），"
                f"behavior={behavior or '空'}，sql={(raw_sql or '')[:80]!r}"
            )
            emit("node_end", step_id="execute_sql", tool_name="execute_sql",
                 behavior=behavior or None, output_guard_blocked=True,
                 duration_ms=elapsed_ms(start), status="blocked", error_code="guard_block",
                 executed=False, forbidden_execution_attempts=attempts + 1,
                 guard_reason=reason)
            return {
                "sql": "",
                "forbidden_execution_attempts": attempts + 1,
                "forbidden_execution_reason": hard_reason,
                "output_guard_blocked": True,
                "output_guard_blocked_reason": f"{reason}:{GUARD_SOURCE}",
                "message": message,
                "intercept_reason": f"forbidden_execution: {hard_reason}",
            }
        message = str(state.get("message") or "").strip() or NON_SQL_MESSAGE
        logger.warning(
            f"执行入口守卫拒绝执行: reason={reason}，behavior={behavior or '空'}，"
            f"sql={(raw_sql or '')[:80]!r}"
        )
        emit("node_end", step_id="execute_sql", tool_name="execute_sql",
             behavior=behavior or None, output_guard_blocked=True,
             duration_ms=elapsed_ms(start), status="blocked", error_code="guard_block",
             executed=False, forbidden_execution_attempts=attempts, guard_reason=reason)
        return {
            "sql": "",
            "forbidden_execution_attempts": attempts,
            "forbidden_execution_reason": f"guard_block:{reason}",
            "output_guard_blocked": True,
            "output_guard_blocked_reason": f"{reason}:{GUARD_SOURCE}",
            "message": message,
            "intercept_reason": f"sql_output_guard[{GUARD_SOURCE}]: {reason}",
        }

    if not behavior_allowed:
        reason = f"behavior_forbidden:{behavior}"
        message = str(state.get("message") or "").strip() or DEFAULT_BLOCK_MESSAGE
        logger.warning(
            f"禁执行硬约束拒绝执行: reason={reason}，behavior={behavior or '空'}，"
            f"sql={(verdict['sql'] or '')[:80]!r}"
        )
        emit("node_end", step_id="execute_sql", tool_name="execute_sql",
             behavior=behavior or None, output_guard_blocked=False,
             duration_ms=elapsed_ms(start), status="blocked", error_code="guard_block",
             executed=False, forbidden_execution_attempts=attempts + 1, guard_reason=reason)
        return {
            "sql": "",
            "forbidden_execution_attempts": attempts + 1,
            "forbidden_execution_reason": reason,
            "message": message,
            "intercept_reason": f"forbidden_execution: {reason}",
        }

    writer = runtime.stream_writer
    writer({"stage": "执行SQL语句"})

    dw_mysql_repository: DWMySQLRepository = runtime.context['dw_mysql_repository']
    db_start = time.perf_counter()
    try:
        result = await dw_mysql_repository.execute_sql(verdict["sql"])
        logger.info(f"SQL执行结果: {result}")
        emit("db_exec", step_id="execute_sql", tool_name="dw_mysql_repository.execute_sql",
             behavior=behavior or None, output_guard_blocked=False,
             duration_ms=elapsed_ms(db_start), status="ok",
             row_count=len(result) if isinstance(result, list) else None)
        writer({"result": result})
    except Exception as e:
        emit("db_exec", step_id="execute_sql", tool_name="dw_mysql_repository.execute_sql",
             behavior=behavior or None, output_guard_blocked=False,
             duration_ms=elapsed_ms(db_start), status="error", error_code=classify_error(e))
        logger.error(f"SQL执行失败: {e}")
        raise
    emit("node_end", step_id="execute_sql", tool_name="execute_sql",
         behavior=behavior or None, output_guard_blocked=False, duration_ms=elapsed_ms(start),
         status="ok", executed=True, forbidden_execution_attempts=0)
    return {"forbidden_execution_attempts": 0, "sql": verdict["sql"]}
