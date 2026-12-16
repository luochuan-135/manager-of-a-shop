from dataclasses import dataclass, field
from pathlib import Path

from omegaconf import OmegaConf


@dataclass
class ColumnConfig:
    name: str
    role: str
    description: str
    alias: list[str]
    sync: bool


@dataclass
class TableConfig:
    name: str
    role: str
    description: str
    columns: list[ColumnConfig]


@dataclass
class MetricConfig:
    name: str
    description: str
    relevant_columns: list[str]
    alias: list[str]
    # T11 指标语义层字段（提供默认值兼容旧配置；新 seed 必须全部填写）
    definition: str = ""
    aggregation: str = ""
    default_time_range: str = ""
    dimension_constraints: list[str] = field(default_factory=list)
    synonyms: list[str] = field(default_factory=list)
    owner: str = ""
    external_evidence_status: str = ""


@dataclass
class MetaConfig:
    tables: list[TableConfig]
    metrics: list[MetricConfig]


config_file = Path(__file__).parents[2] / 'conf' / 'meta_config.yaml'

# 创建“结构化配置”
schema = OmegaConf.structured(MetaConfig)

# 加载 YAML
content = OmegaConf.load(config_file)

# 合并 + 校验
conf = OmegaConf.merge(schema, content)

meta_config: MetaConfig = OmegaConf.to_object(conf)

if __name__ == '__main__':
    print(meta_config.metrics[0].name)
