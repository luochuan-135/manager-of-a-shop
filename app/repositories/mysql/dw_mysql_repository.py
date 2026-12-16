from typing import Any

import logging
import os

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

logger = logging.getLogger(__name__)

# 安全的默认值：默认 5 秒语句超时（MySQL MAX_EXECUTION_TIME，毫秒），2000 行消费上限。
DEFAULT_SQL_TIMEOUT_MS = 5000
DEFAULT_SQL_MAX_ROWS = 2000

# C5 行为层：value_probe 的列名 -> 维表/列（白名单，禁止把用户输入拼进 SQL 标识符）
DIMENSION_TARGETS: dict[str, tuple[str, str]] = {
    "brand": ("dim_product", "brand"),
    "category": ("dim_product", "category"),
    "product_name": ("dim_product", "product_name"),
    "member_level": ("dim_customer", "member_level"),
    "customer_name": ("dim_customer", "customer_name"),
    "gender": ("dim_customer", "gender"),
    "province": ("dim_region", "province"),
    "region_name": ("dim_region", "region_name"),
}

# 行为路由目录覆盖的维度列（取自任务约定，gender 不进目录）
CATALOG_COLUMNS: tuple[str, ...] = (
    "brand",
    "category",
    "member_level",
    "province",
    "region_name",
    "customer_name",
    "product_name",
)


class DWMySQLRepository:
    def __init__(self, dw_session: AsyncSession):
        self.dw_session = dw_session
        # 上一次 execute_sql 是否触达行数上限（由节点层写入日志/埋点，不静默截断）
        self.last_truncated = False

    async def get_column_types(self, table_name: str) -> dict[str, str]:
        """
        获取表中各字段类型
        :param table_name:表名称
        :return: 各字段类型字典
        """
        sql = text(f"show columns from {table_name}")
        result = await self.dw_session.execute(sql)
        return {row.Field: row.Type for row in result.fetchall()}

    async def get_column_values(self, table_name: str, column_name: str, limit: int) -> list[Any]:
        sql = text(f"""
            select
                {column_name} as column_value
            from {table_name}
            group by {column_name}
            limit {limit}
        """)
        result = await self.dw_session.execute(sql)
        return [row.column_value for row in result.fetchall()]

    async def get_dimension_catalog(self, limit: int = 30) -> dict[str, list[str]]:
        """读取行为路由用的维度值目录：各维表文本列的去重值（最多 limit 个）。"""
        catalog: dict[str, list[str]] = {}
        for column_hint in CATALOG_COLUMNS:
            table_name, column_name = DIMENSION_TARGETS[column_hint]
            values = await self.get_column_values(table_name, column_name, limit)
            catalog[column_hint] = [str(value) for value in values if value is not None]
        return catalog

    async def dimension_value_exists(self, column_hint: str, value: str) -> bool:
        """检查维表文本列是否存在给定值；表/列取自白名单，值走参数化绑定。"""
        target = DIMENSION_TARGETS.get(column_hint)
        if target is None:
            raise ValueError(f"unsupported dimension column_hint: {column_hint}")
        table_name, column_name = target
        sql = text(f"select 1 from {table_name} where {column_name} = :value limit 1")
        result = await self.dw_session.execute(sql, {"value": value})
        return result.first() is not None

    async def dimension_value_exists_any(self, value: str) -> list[str]:
        """在全部维表文本列中逐列做参数化精确匹配（大小写不敏感），返回命中的 column_hint。"""
        hits: list[str] = []
        for column_hint, (table_name, column_name) in DIMENSION_TARGETS.items():
            sql = text(
                f"select 1 from {table_name} where lower({column_name}) = lower(:value) limit 1")
            result = await self.dw_session.execute(sql, {"value": value})
            if result.first() is not None:
                hits.append(column_hint)
        return hits

    async def dimension_combination_exists(self, pairs: list[tuple[str, str]]) -> bool | None:
        """检查多个 (column_hint, value) 是否在同一维表中同时存在。

        仅当所有 column_hint 都命中同一张维表时执行参数化查询；跨表或无法判定返回 None。
        """
        if len(pairs) < 2:
            return None
        targets: dict[str, tuple[str, str]] = {}
        for column_hint, _value in pairs:
            target = DIMENSION_TARGETS.get(column_hint)
            if target is None:
                return None
            targets[column_hint] = target
        tables = {target[0] for target in targets.values()}
        if len(tables) != 1:
            return None
        table_name = next(iter(tables))
        conditions: list[str] = []
        params: dict[str, str] = {}
        for index, (column_hint, value) in enumerate(pairs):
            params[f"v{index}"] = value
            conditions.append(f"{targets[column_hint][1]} = :v{index}")
        sql = text(f"select 1 from {table_name} where {' and '.join(conditions)} limit 1")
        result = await self.dw_session.execute(sql, params)
        return result.first() is not None

    async def get_db_info(self) -> dict[str, str]:
        """
        获取数据仓库信息
        :return: 数据仓库信息
        """
        dialect = self.dw_session.get_bind().dialect.name

        sql = text("select version() as version")
        result = await self.dw_session.execute(sql)
        version = result.scalar()
        return {"dialect": dialect, "version": version}

    async def get_date_info(self) -> dict[str, str]:
        """
        获取日期信息
        :return: 日期信息
        """
        sql = text("select now() as now")
        result = await self.dw_session.execute(sql)
        now = result.scalar()
        return {"date": now.strftime("%Y-%m-%d"), "weekday": now.strftime("%A"), "quarter": now.strftime("%Q")}

    async def validate_sql(self, query):
        await self.dw_session.execute(text(f"explain {query}"))

    async def execute_sql(self, sql):
        """执行只读查询。

        防御性上限（沙箱式，与 AST 守卫互为 defense-in-depth）：
        - 每条查询先 `SET SESSION TRANSACTION READ ONLY`：即使 SQL 守卫被绕过，MySQL 8 也会以 1792 拒绝 DML/DDL。
        - `DW_SQL_MAX_ROWS`（默认 2000）：结果集只取前 N 行，防止一条
          `select * from 大表` 把全部行拉进内存再序列化给前端/模型；
          截断会记录 `last_truncated=True` 并在节点层写日志（不静默）。
        - `DW_SQL_TIMEOUT_MS`（默认 5000ms）：MySQL 8 下设置会话级
          `MAX_EXECUTION_TIME`，超时由数据库侧终止；非 MySQL 8 忽略。
        """
        timeout_ms = int(os.getenv("DW_SQL_TIMEOUT_MS", str(DEFAULT_SQL_TIMEOUT_MS)) or str(DEFAULT_SQL_TIMEOUT_MS))
        if timeout_ms > 0:
            try:
                await self.dw_session.execute(text(f"SET SESSION MAX_EXECUTION_TIME={timeout_ms}"))
            except Exception:  # noqa: BLE001 - 非 MySQL8 方言不支持时不阻断查询
                logger.warning("当前数据库不支持会话级 MAX_EXECUTION_TIME，已跳过超时设置")
        # Session-level read only (MySQL 8)。不吞异常：不能确认只读就 fail-closed，不继续查询。
        await self.dw_session.execute(text("SET SESSION TRANSACTION READ ONLY"))
        max_rows = int(os.getenv("DW_SQL_MAX_ROWS", str(DEFAULT_SQL_MAX_ROWS)) or str(DEFAULT_SQL_MAX_ROWS))
        result = await self.dw_session.execute(text(sql))
        # 多取 1 行才能判定“是否被截断”：恰好返回 max_rows 行不是截断（旧实现 >= 会误报）
        rows = [dict(row) for row in result.mappings().fetchmany(max_rows + 1)]
        self.last_truncated = len(rows) > max_rows
        return rows[:max_rows]
