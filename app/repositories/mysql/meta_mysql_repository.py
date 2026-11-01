from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.mysql.column_info_mysql import ColumnInfoMySQL
from app.models.mysql.column_metric_mysql import ColumnMetricMySQL
from app.models.mysql.metric_info_mysql import MetricInfoMySQL
from app.models.mysql.table_info_mysql import TableInfoMySQL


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

    async def clear_all(self):
        async with self.session.begin():
            await self.session.execute(text("delete from column_metric"))
            await self.session.execute(text("delete from metric_info"))
            await self.session.execute(text("delete from column_info"))
            await self.session.execute(text("delete from table_info"))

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
