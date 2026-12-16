import uuid
from typing import Any

from langchain_huggingface import HuggingFaceEndpointEmbeddings
from langgraph.graph.state import CompiledStateGraph

from app.agent.context import DataAgentContext
from app.agent.history import build_turn_input, make_turn_record, trim_history
from app.agent.metrics_registry import MetricsCallback, runtime_metrics
from app.agent.observability import span_scope
from app.agent.session_registry import touch_session
from app.core.logging import logger
from app.repositories.es.value_es_repository import ValueESRepository
from app.repositories.mysql.dw_mysql_repository import DWMySQLRepository
from app.repositories.mysql.meta_mysql_repository import MetaMySQLRepository
from app.repositories.qdrant.column_repository_qdrant import ColumnQdrantRepository
from app.repositories.qdrant.metric_repository_qdrant import MetricQdrantRepository


class ChatService:
    def __init__(self, graph: CompiledStateGraph,
                 embedding_client: HuggingFaceEndpointEmbeddings,
                 meta_mysql_repository: MetaMySQLRepository,
                 dw_mysql_repository: DWMySQLRepository,
                 column_qdrant_repository: ColumnQdrantRepository,
                 value_es_repository: ValueESRepository,
                 metric_qdrant_repository: MetricQdrantRepository,
                 ):
        self.graph = graph
        self.embedding_client = embedding_client
        self.meta_mysql_repository = meta_mysql_repository
        self.dw_mysql_repository = dw_mysql_repository
        self.column_qdrant_repository = column_qdrant_repository
        self.value_es_repository = value_es_repository
        self.metric_qdrant_repository = metric_qdrant_repository

    async def stream_chat(self, query: str, thread_id: str | None = None,
                          callbacks: list[Any] | None = None):
        thread_id = (thread_id or "").strip() or uuid.uuid4().hex
        runtime_metrics.record_query_start()
        config: dict[str, Any] = {"configurable": {"thread_id": thread_id}, "recursion_limit": 30}
        callback_list = list(callbacks or [])
        callback_list.append(MetricsCallback())
        config["callbacks"] = callback_list
        evicted = touch_session(thread_id, getattr(self.graph, "checkpointer", None))
        if evicted:
            logger.info(f"会话上限触发 LRU 淘汰: {evicted}")
        previous_state: dict[str, Any] = {}
        try:
            snapshot = await self.graph.aget_state(config)
            previous_state = dict(getattr(snapshot, "values", None) or {})
        except Exception as e:  # noqa: BLE001 - 读会话失败时降级为新一轮
            logger.warning(f"读取会话状态失败，按新会话处理: {type(e).__name__}")

        state = build_turn_input(query, previous_state)
        context = DataAgentContext(
            metric_qdrant_repository=self.metric_qdrant_repository,
            value_es_repository=self.value_es_repository,
            column_qdrant_repository=self.column_qdrant_repository,
            embedding_client=self.embedding_client,
            meta_mysql_repository=self.meta_mysql_repository,
            dw_mysql_repository=self.dw_mysql_repository)
        with span_scope("query", "chat_service.stream_chat"):
            async for chunk in self.graph.astream(input=state, context=context, config=config,
                                                  stream_mode="custom"):
                yield chunk

        try:
            snapshot = await self.graph.aget_state(config)
            final_state = dict(getattr(snapshot, "values", None) or {})
            if final_state:
                messages = list(final_state.get("messages") or [])
                current_query = str(final_state.get("query") or "").strip()
                last_query = (
                    str(messages[-1].get("query") or "")
                    if messages and isinstance(messages[-1], dict) else None
                )
                if current_query and last_query != current_query:
                    messages.append(make_turn_record(final_state))
                kept, summary = trim_history(messages)
                await self.graph.aupdate_state(config, {"messages": kept, "history_summary": summary})
        except Exception as e:  # noqa: BLE001 - 历史写入失败不影响已返回结果
            logger.warning(f"写入会话历史失败: {type(e).__name__}")
