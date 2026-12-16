from dataclasses import dataclass
from pathlib import Path

from app.config.config_loader import load_config


# 日志配置
@dataclass
class File:
    enable: bool
    level: str
    path: str
    rotation: str
    retention: str


@dataclass
class Console:
    enable: bool
    level: str


@dataclass
class LoggingConfig:
    file: File
    console: Console


# 数据库配置
@dataclass
class DBConfig:
    host: str
    port: int
    user: str
    password: str
    database: str


@dataclass
class QdrantConfig:
    host: str
    port: int
    embedding_size: int


@dataclass
class EmbeddingConfig:
    host: str
    port: int
    model: str


@dataclass
class ESConfig:
    host: str
    port: int
    index_name: str


@dataclass
class LLMConfig:
    model_name: str
    api_key: str


@dataclass
class RetrievalConfig:
    column_score_threshold: float  # 字段向量召回相似度阈值
    column_limit: int  # 单个关键词召回字段数上限
    metric_score_threshold: float  # 指标向量召回相似度阈值
    metric_limit: int  # 单个关键词召回指标数上限


@dataclass
class GenerationConfig:
    schema_render_mode: str  # verbose / compact
    max_examples: int  # 每列示例最大保留数


@dataclass
class AblationConfig:
    # B3 消融开关：默认全部 False，保证 B2 配置可回放
    skip_metric_recall: bool = False  # 跳过指标召回（不调 LLM、不检索）
    skip_filter_metric: bool = False  # 跳过指标筛选（metric_infos 置空）
    skip_keyword_extend: bool = False  # 跳过三路关键词扩展（仅用原始关键词检索）
    skip_filter_table: bool = False  # 跳过 LLM 筛表（召回表全量进入上下文）
    skip_value_recall: bool = False  # 跳过字段值召回
    skip_semantic_metric_context: bool = False  # T12：跳过默认语义指标上下文注入
    skip_prompt_examples: bool = False  # T18：跳过 generate_sql 示例组件（baseline A/B）


@dataclass
class AppConfig:
    logging: LoggingConfig
    db_meta: DBConfig
    db_dw: DBConfig
    qdrant: QdrantConfig
    embedding: EmbeddingConfig
    es: ESConfig
    llm: LLMConfig
    retrieval: RetrievalConfig
    generation: GenerationConfig
    ablation: AblationConfig


config_file = Path(__file__).parents[2] / 'conf' / 'app_config.yaml'
app_config: AppConfig = load_config(AppConfig, config_file)

if __name__ == '__main__':
    print(app_config.db_meta.port)
