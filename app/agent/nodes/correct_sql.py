import time

from langchain_core.output_parsers import StrOutputParser
from langchain_core.prompts import PromptTemplate
from langgraph.runtime import Runtime

from app.agent.context import DataAgentContext
from app.agent.history import render_history_block
from app.agent.llm import llm
from app.agent.observability import classify_error, elapsed_ms, emit, redact_text
from app.agent.state import DataAgentState
from app.core.logging import logger
from app.prompt.prompt_loader import load_prompt


async def correct_sql(state: DataAgentState, runtime: Runtime[DataAgentContext]):
    start = time.perf_counter()
    emit("node_start", step_id="correct_sql", tool_name="correct_sql",
         behavior=state.get("behavior"), output_guard_blocked=state.get("output_guard_blocked"),
         correction_attempts=int(state.get("correction_attempts") or 0))
    writer = runtime.stream_writer
    writer({"stage": "校正SQL"})

    query = state["query"]
    history_block = render_history_block(state) if state.get("followup_carry") else ""
    prompt_query = f"{query}\n{history_block}" if history_block else query
    sql = state["sql"]
    error = state["error"]
    table_infos = state["table_infos"]
    metric_infos = state["metric_infos"]
    date_info = state["date_info"]
    db_info = state["db_info"]
    attempts = state.get("correction_attempts", 0)
    history = list(state.get("correction_history") or [])

    try:
        prompt = PromptTemplate(template=load_prompt("correct_sql"),
                                input_variables=["query", "sql", "error", "table_infos", "metric_infos", "date_info",
                                                 "db_info"])
        output_parser = StrOutputParser()
        chain = prompt | llm | output_parser

        result = await chain.ainvoke(
            {"query": prompt_query, "sql": sql, "error": error, "table_infos": table_infos, "metric_infos": metric_infos,
             "date_info": date_info, "db_info": db_info})
        logger.info(f'校正SQL结果（第 {attempts + 1} 次）：{result}')
        emit("node_end", step_id="correct_sql", tool_name="correct_sql",
             behavior=state.get("behavior"), output_guard_blocked=state.get("output_guard_blocked"),
             duration_ms=elapsed_ms(start), status="ok", attempt=attempts + 1,
             sql=redact_text(result), error_code=classify_error(error))
        return {
            "sql": result,
            "correction_attempts": attempts + 1,
            "correction_history": history + [str(error)],
        }
    except Exception as e:
        emit("node_end", step_id="correct_sql", tool_name="correct_sql",
             behavior=state.get("behavior"), output_guard_blocked=state.get("output_guard_blocked"),
             duration_ms=elapsed_ms(start), status="error", error_code=classify_error(e))
        logger.error(f'校正SQL失败：{e}')
        raise
