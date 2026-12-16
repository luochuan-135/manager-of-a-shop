from sqlalchemy import String, Text
from sqlalchemy.types import JSON
from sqlalchemy.orm import Mapped, mapped_column

from app.models.mysql.base import Base


class MetricInfoMySQL(Base):
    __tablename__ = "metric_info"

    id: Mapped[str] = mapped_column(
        String(64),
        primary_key=True,
        comment="指标编码"
    )
    name: Mapped[str | None] = mapped_column(
        String(128),
        comment="指标名称"
    )
    description: Mapped[str | None] = mapped_column(
        Text,
        comment="指标描述"
    )
    relevant_columns: Mapped[dict | list | None] = mapped_column(
        JSON,
        comment="关联字段"
    )
    alias: Mapped[dict | list | None] = mapped_column(
        JSON,
        comment="指标别名"
    )
    # T11 指标语义层
    definition: Mapped[str | None] = mapped_column(
        Text,
        comment="指标业务定义/计算口径"
    )
    aggregation: Mapped[str | None] = mapped_column(
        String(64),
        comment="聚合方式"
    )
    default_time_range: Mapped[str | None] = mapped_column(
        String(128),
        comment="默认时间范围"
    )
    dimension_constraints: Mapped[dict | list | None] = mapped_column(
        JSON,
        comment="维度约束"
    )
    synonyms: Mapped[dict | list | None] = mapped_column(
        JSON,
        comment="同义词"
    )
    owner: Mapped[str | None] = mapped_column(
        String(128),
        comment="指标负责人"
    )
    external_evidence_status: Mapped[str | None] = mapped_column(
        String(32),
        comment="外部证据状态(aligned/conflict/blocked/pending_review)"
    )
