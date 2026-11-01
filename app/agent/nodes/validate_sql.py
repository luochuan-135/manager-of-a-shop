import time

from langgraph.runtime import Runtime

from app.agent.context import DataAgentContext
from app.agent.observability import classify_error, elapsed_ms, emit
from app.agent.state import DataAgentState
from app.core.logging import logger
from app.repositories.mysql.dw_mysql_repository import DWMySQLRepository


async def validate_sql(state: DataAgentState, runtime: Runtime[DataAgentContext]):
    start = time.perf_counter()
    emit("node_start", step_id="validate_sql", tool_name="validate_sql",
         behavior=state.get("behavior"), output_guard_blocked=state.get("output_guard_blocked"))
    writer = runtime.stream_writer
    writer({"stage": "验证SQL语句"})
    sql = state["sql"]
    dw_mysql_repository: DWMySQLRepository = runtime.context['dw_mysql_repository']

    try:
        await dw_mysql_repository.validate_sql(sql)
        logger.info("SQL校验通过")
        emit("node_end", step_id="validate_sql", tool_name="validate_sql",
             behavior=state.get("behavior"), output_guard_blocked=False,
             duration_ms=elapsed_ms(start), status="ok")
        return {"error": None}
    except Exception as e:
        logger.error(f"SQL校验失败: {e}")
        emit("node_end", step_id="validate_sql", tool_name="validate_sql",
             behavior=state.get("behavior"), output_guard_blocked=False,
             duration_ms=elapsed_ms(start), status="error", error_code=classify_error(e))
        return {"error": str(e)}
