from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.mysql.column_info_mysql import ColumnInfoMySQL
from app.models.mysql.column_metric_mysql import ColumnMetricMySQL
from app.models.mysql.metric_info_mysql import MetricInfoMySQL
from app.models.mysql.table_info_mysql import TableInfoMySQL

# T11 指标语义列（迁移脚本与 build_meta_knowledge 共用；新增时保持幂等）
METRIC_SEMANTIC_COLUMNS: list[tuple[str, str]] = [
    ("definition", "TEXT NULL COMMENT '指标业务定义/计算口径'"),
    ("aggregation", "VARCHAR(255) NULL COMMENT '聚合方式'"),
    ("default_time_range", "VARCHAR(128) NULL COMMENT '默认时间范围'"),
    ("dimension_constraints", "JSON NULL COMMENT '维度约束'"),
    ("synonyms", "JSON NULL COMMENT '同义词'"),
    ("owner", "VARCHAR(128) NULL COMMENT '指标负责人'"),
    ("external_evidence_status", "VARCHAR(32) NULL COMMENT '外部证据状态(aligned/conflict/blocked/pending_review)'"),
]


class MetaMySQLRepository:
    def __init__(self, meta_session: AsyncSession):
        self.session = meta_session

    async def save_table_infos(self, table_infos: list[TableInfoMySQL]):
        self.session.add_all(table_infos)

    async def save_column_infos(self, column_infos: list[ColumnInfoMySQL]):
        self.session.add_all(column_infos)

    async def save_metric_infos(self, metric_infos: list[MetricInfoMySQL]):
        self.session.add_all(metric_infos)

    async def save_column_metrics(self, column_metrics: list[ColumnMetricMySQL]):
        self.session.add_all(column_metrics)

    async def ensure_metric_semantic_columns(self) -> list[str]:
        """幂等迁移：为 metric_info 补齐 T11 语义字段并修正 aggregation 长度，返回本次变更列名。"""
        rows = await self.session.execute(text("SHOW COLUMNS FROM metric_info"))
        existing = {str(row[0]): str(row[1]).lower() for row in rows.all()}
        await self.session.rollback()
        changed: list[str] = []
        missing = [(name, ddl) for name, ddl in METRIC_SEMANTIC_COLUMNS if name not in existing]
        for name, ddl in missing:
            await self.session.execute(text(f"ALTER TABLE metric_info ADD COLUMN {name} {ddl}"))
            changed.append(name)
        current_agg = existing.get("aggregation", "")
        if current_agg and "255" not in current_agg and "text" not in current_agg:
            await self.session.execute(
                text("ALTER TABLE metric_info MODIFY COLUMN aggregation VARCHAR(255) NULL COMMENT '聚合方式'")
            )
            changed.append("aggregation")
        if changed:
            await self.session.commit()
        return changed

    async def clear_all(self):
        async with self.session.begin():
            await self.session.execute(text("delete from column_metric"))
            await self.session.execute(text("delete from metric_info"))
            await self.session.execute(text("delete from column_info"))
            await self.session.execute(text("delete from table_info"))

    async def get_metric_infos(self) -> list[MetricInfoMySQL]:
        """T12：读取全部指标语义定义（供默认语义上下文注入，不依赖 Qdrant/LLM）。"""
        sql = text("""
                   select *
                   from metric_info
                   order by id
                   """)
        query = select(MetricInfoMySQL).from_statement(sql)
        result = await self.session.execute(query)
        return list(result.scalars().all())

    async def get_column_by_id(self, column_id: str) -> ColumnInfoMySQL | None:
        return await self.session.get(ColumnInfoMySQL, column_id)

    async def get_table_by_id(self, table_id) -> TableInfoMySQL | None:
        return await self.session.get(TableInfoMySQL, table_id)

    async def get_tables_by_role(self, role: str) -> list[TableInfoMySQL]:
        """按表角色读取（D2-3 星型核心补齐用：role=fact）。"""
        sql = text("""
                   select *
                   from table_info
                   where role = :role
                   order by id
                   """)
        query = select(TableInfoMySQL).from_statement(sql)
        result = await self.session.execute(query, {"role": role})
        return list(result.scalars().all())

    async def get_columns_by_table_id(self, table_id) -> list[ColumnInfoMySQL]:
        """读取某张表的全部列（D2-3 星型核心补齐用）。"""
        sql = text("""
                   select *
                   from column_info
                   where table_id = :table_id
                   order by role, name
                   """)
        query = select(ColumnInfoMySQL).from_statement(sql)
        result = await self.session.execute(query, {"table_id": table_id})
        return list(result.scalars().all())

    async def get_key_columns_by_table_id(self, table_id) -> list[ColumnInfoMySQL]:
        sql = text("""
                   select *
                   from column_info
                   where table_id = :table_id
                     and role in ('primary_key', 'foreign_key')
                   """)
        query = select(ColumnInfoMySQL).from_statement(sql)

        result = await self.session.execute(query, {"table_id": table_id})
        return result.scalars().all()
