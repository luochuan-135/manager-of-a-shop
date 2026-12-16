from typing import NotRequired, TypedDict


class MetricInfoQdrant(TypedDict):
    id: str
    name: str
    description: str
    relevant_columns: list[str]
    alias: list[str]
    # T11 指标语义层（Qdrant payload / state / prompt 原样传递）
    definition: NotRequired[str]
    aggregation: NotRequired[str]
    default_time_range: NotRequired[str]
    dimension_constraints: NotRequired[list[str]]
    synonyms: NotRequired[list[str]]
    owner: NotRequired[str]
    external_evidence_status: NotRequired[str]
