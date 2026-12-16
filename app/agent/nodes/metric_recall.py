from langchain_core.output_parsers import JsonOutputParser
from langchain_core.prompts import PromptTemplate
from langgraph.runtime import Runtime

from app.agent.context import DataAgentContext
from app.agent.llm import llm
from app.agent.state import DataAgentState
from app.config.app_config import app_config
from app.core.logging import logger
from app.models.qdrant.metric_info_qdrant import MetricInfoQdrant
from app.prompt.prompt_loader import load_prompt
from app.repositories.qdrant.metric_repository_qdrant import MetricQdrantRepository


async def metric_recall(state: DataAgentState, runtime: Runtime[DataAgentContext]):
    """
    召回指标信息
    """
    writer = runtime.stream_writer
    writer({"stage": "召回指标信息"})

    if app_config.ablation.skip_metric_recall:
        logger.info("消融开关生效：跳过指标召回（skip_metric_recall=True），不扩展关键词、不检索，retrieved_metrics=[]")
        return {"retrieved_metrics": []}

    keywords = state["keywords"]
    query = state["query"]
    embedding_client = runtime.context['embedding_client']
    metric_qdrant_repository: MetricQdrantRepository = runtime.context['metric_qdrant_repository']

    try:
        if app_config.ablation.skip_keyword_extend:
            logger.info("消融开关生效：跳过指标召回关键词扩展（skip_keyword_extend=True），仅用原始关键词检索")
        else:
            prompt = PromptTemplate(template=load_prompt("extend_keywords_for_metric_recall"), input_variables=["query"])
            output_parser = JsonOutputParser()
            chain = prompt | llm | output_parser

            result = await chain.ainvoke(input={"query": query})
            keywords = list(set(keywords + result))

        metrics_map: dict[str, MetricInfoQdrant] = {}
        score_threshold = app_config.retrieval.metric_score_threshold
        limit = app_config.retrieval.metric_limit
        for keyword in keywords:
            embedding = await embedding_client.aembed_query(keyword)
            metrics = await metric_qdrant_repository.search(embedding, score_threshold=score_threshold, limit=limit)
            for metric in metrics:
                if metric['id'] not in metrics_map:
                    metrics_map[metric['id']] = metric

        retrieved_metrics = list(metrics_map.values())

        logger.info(f"召回指标信息: {metrics_map.keys()}")
        return {"retrieved_metrics": retrieved_metrics}
    except Exception as e:
        logger.error(f"召回指标信息失败: {str(e)}")
        raise
