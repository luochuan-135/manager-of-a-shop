
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.constants import START, END
from langgraph.graph import StateGraph

from app.agent.context import DataAgentContext
from app.agent.nodes.add_context import add_context
from app.agent.nodes.behavior_router import behavior_router
from app.agent.nodes.column_recall import column_recall
from app.agent.nodes.correct_sql import correct_sql
from app.agent.nodes.execute_sql import execute_sql
from app.agent.nodes.extract_keywords import extract_keywords
from app.agent.nodes.filter_metric_info import filter_metric_info
from app.agent.nodes.filter_table_info import filter_table_info
from app.agent.nodes.generate_sql import generate_sql
from app.agent.nodes.merge_retrieved_info import merge_retrieved_info
from app.agent.nodes.metric_recall import metric_recall
from app.agent.nodes.no_data_check import no_data_check
from app.agent.nodes.semantic_metric_context import semantic_metric_context
from app.agent.nodes.sql_output_guard import sql_output_guard
from app.agent.nodes.sql_value_binding_guard import sql_value_binding_guard
from app.agent.nodes.validate_sql import validate_sql
from app.agent.nodes.value_recall import value_recall
from app.agent.observability import traced_node
from app.agent.state import DataAgentState
from app.clients.embedding_client import embedding_client_manager
from app.clients.es_client import es_client_manager
from app.clients.mysql_client import meta_client_manager, dw_client_manager
from app.clients.qdrant_client import qdrant_client_manager
from app.core.context import request_id_ctx_var
from app.repositories.es.value_es_repository import ValueESRepository
from app.repositories.mysql.dw_mysql_repository import DWMySQLRepository
from app.repositories.mysql.meta_mysql_repository import MetaMySQLRepository
from app.repositories.qdrant.column_repository_qdrant import ColumnQdrantRepository
from app.repositories.qdrant.metric_repository_qdrant import MetricQdrantRepository

graph_builder = StateGraph(state_schema=DataAgentState, context_schema=DataAgentContext)

MAX_CORRECTION_ATTEMPTS = 2


def _has_no_data_evidence(state: DataAgentState) -> bool:
    """N08-001: explicit no_data evidence is a hard stop, independent of behavior state."""
    return bool(str(state.get("no_data_reason") or "").strip())


def route_after_validate(state: DataAgentState) -> str:
    """B4 增量纠错路由：校验通过直接执行；失败且未超过 2 次则纠错，否则带错执行。"""
    if _has_no_data_evidence(state):
        return "execute_sql"  # 交给 execute_sql 的 no_data evidence invariant 拒绝并返回 no_data
    if state.get("error") is None:
        return "execute_sql"
    if state.get("correction_attempts", 0) < MAX_CORRECTION_ATTEMPTS:
        return "correct_sql"
    return "execute_sql"


def route_after_behavior(state: DataAgentState) -> str:
    """C5 行为路由：clarify/no_data/non_sql 直接结束；其余先做取值存在性探测再继续。

    answer/default 也走 no_data_check，保证问题里的显式实体取值被探测（探测通过后保持原行为）。
    """
    behavior = state.get("behavior")
    if behavior in ("clarify", "no_data", "non_sql") or _has_no_data_evidence(state):
        return END
    return "no_data_check"


def route_after_no_data_check(state: DataAgentState) -> str:
    return END if state.get("behavior") == "no_data" or _has_no_data_evidence(state) else "extract_keywords"


def route_after_sql_output_guard(state: DataAgentState) -> str:
    """D0R2-2 + D2-1 v3：守卫拦截后的路由。

    - 放行 → `value_binding_guard`；
    - 被拦且 `generate_sql` 路径、behavior ∈ {answer, default}、尚未重生成过
      （`output_guard_retries == 1` 且 `output_guard_retry_done` 未置位）→ 回 `generate_sql` 自愈 1 次；
    - 其余（第二次拦截 / correct_sql 来源 / clarify/no_data/non_sql）→ END，避免死循环。
    """
    if not state.get("output_guard_blocked"):
        return "value_binding_guard"
    behavior = state.get("behavior")
    retries = int(state.get("output_guard_retries") or 0)
    if (behavior in ("answer", "default") and retries == 1
            and not state.get("output_guard_retry_done")):
        return "generate_sql"
    return END


def route_after_correct_guard(state: DataAgentState) -> str:
    """D0R3-1：correct_sql 之后的守卫路由——拦截直接 END，放行回 validate_sql。

    不复用 `route_after_sql_output_guard`：后者出边是 value_binding_guard，会把校正后的 SQL
    再走一次取值绑定守卫，改变既有链路语义。
    """
    return END if state.get("output_guard_blocked") else "validate_sql"


def route_after_value_binding(state: DataAgentState) -> str:
    return END if state.get("behavior") == "no_data" or _has_no_data_evidence(state) else "validate_sql"


graph_builder.add_node("behavior_router", traced_node("behavior_router", behavior_router))
graph_builder.add_node("no_data_check", traced_node("no_data_check", no_data_check))
graph_builder.add_node("extract_keywords", traced_node("extract_keywords", extract_keywords, emits_own=False))
graph_builder.add_node("column_recall", traced_node("column_recall", column_recall, emits_own=False))
graph_builder.add_node("value_recall", traced_node("value_recall", value_recall, emits_own=False))
graph_builder.add_node("metric_recall", traced_node("metric_recall", metric_recall, emits_own=False))
graph_builder.add_node("merge_retrieved_info",
                       traced_node("merge_retrieved_info", merge_retrieved_info, emits_own=False))
graph_builder.add_node("filter_table_info",
                       traced_node("filter_table_info", filter_table_info, emits_own=False))
graph_builder.add_node("filter_metric_info",
                       traced_node("filter_metric_info", filter_metric_info, emits_own=False))
graph_builder.add_node("semantic_metric_context",
                       traced_node("semantic_metric_context", semantic_metric_context))
graph_builder.add_node("add_context", traced_node("add_context", add_context, emits_own=False))
graph_builder.add_node("generate_sql", traced_node("generate_sql", generate_sql))
graph_builder.add_node("sql_output_guard", traced_node("sql_output_guard", sql_output_guard))
# D0R3-1：复用同一实现
graph_builder.add_node("correct_sql_guard", traced_node("correct_sql_guard", sql_output_guard))
graph_builder.add_node("value_binding_guard",
                       traced_node("value_binding_guard", sql_value_binding_guard))
graph_builder.add_node("validate_sql", traced_node("validate_sql", validate_sql))
graph_builder.add_node("correct_sql", traced_node("correct_sql", correct_sql))
graph_builder.add_node("execute_sql", traced_node("execute_sql", execute_sql))

graph_builder.add_edge(START, "behavior_router")
graph_builder.add_conditional_edges("behavior_router", route_after_behavior,
                                    {END: END, "no_data_check": "no_data_check",
                                     "extract_keywords": "extract_keywords"})
graph_builder.add_conditional_edges("no_data_check", route_after_no_data_check,
                                    {END: END, "extract_keywords": "extract_keywords"})
graph_builder.add_edge("extract_keywords", "column_recall")
graph_builder.add_edge("extract_keywords", "value_recall")
graph_builder.add_edge("extract_keywords", "metric_recall")
graph_builder.add_edge("value_recall", "merge_retrieved_info")
graph_builder.add_edge("column_recall", "merge_retrieved_info")
graph_builder.add_edge("metric_recall", "merge_retrieved_info")
graph_builder.add_edge("merge_retrieved_info", "filter_table_info")
graph_builder.add_edge("merge_retrieved_info", "filter_metric_info")
graph_builder.add_edge("filter_table_info", "add_context")
graph_builder.add_edge("filter_metric_info", "add_context")
graph_builder.add_edge("add_context", "semantic_metric_context")
graph_builder.add_edge("semantic_metric_context", "generate_sql")
graph_builder.add_edge("generate_sql", "sql_output_guard")
graph_builder.add_conditional_edges("sql_output_guard", route_after_sql_output_guard,
                                    {END: END, "value_binding_guard": "value_binding_guard",
                                     "generate_sql": "generate_sql"})
graph_builder.add_conditional_edges("value_binding_guard", route_after_value_binding,
                                    {END: END, "validate_sql": "validate_sql"})
graph_builder.add_conditional_edges("validate_sql", route_after_validate,
                                    {"execute_sql": "execute_sql", "correct_sql": "correct_sql"})
graph_builder.add_edge("correct_sql", "correct_sql_guard")
graph_builder.add_conditional_edges("correct_sql_guard", route_after_correct_guard,
                                    {END: END, "validate_sql": "validate_sql"})
graph_builder.add_edge("execute_sql", END)
# 评测/离线脚本继续使用无状态 graph（兼容冻结 C5 文本历史注入协议）；
# API 会话使用带 InMemorySaver 的 session_graph（按 thread_id 持久化多轮状态）。
graph = graph_builder.compile()
session_checkpointer = InMemorySaver()
session_graph = graph_builder.compile(checkpointer=session_checkpointer)


async def main():
    request_id_ctx_var.set("1")
    state = DataAgentState(query="统计一下2025年1月份各品类的销售额占比")

    qdrant_client_manager.init()
    column_qdrant_repository = ColumnQdrantRepository(qdrant_client_manager.client)
    metric_qdrant_repository = MetricQdrantRepository(qdrant_client_manager.client)

    embedding_client_manager.init()
    embedding_client = embedding_client_manager.client

    es_client_manager.init()
    value_es_repository = ValueESRepository(es_client_manager.client)

    meta_client_manager.init()
    dw_client_manager.init()
    async with (meta_client_manager.session_factory() as meta_session,
                dw_client_manager.session_factory() as dw_session):
        meta_mysql_repository = MetaMySQLRepository(meta_session)
        dw_mysql_repository = DWMySQLRepository(dw_session)
        context = DataAgentContext(
            metric_qdrant_repository=metric_qdrant_repository,
            value_es_repository=value_es_repository,
            column_qdrant_repository=column_qdrant_repository,
            embedding_client=embedding_client,
            meta_mysql_repository=meta_mysql_repository,
            dw_mysql_repository=dw_mysql_repository)

        async for chunk in graph.astream(input=state, context=context, stream_mode="custom"):
            print(chunk)


if __name__ == "__main__":
    print(graph.get_graph().draw_mermaid())
