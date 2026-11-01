"""上下文节点：日期/DB 信息 + D2-3 星型模型核心补齐。

D2-3 背景：`skip_metric_recall/skip_filter_table` 生效时，模糊问句（default）常出现
“召回为空”或“只召回维表”，`generate_sql` 拿不到任何事实表结构，于是凭空编造
`orders`/在维表上聚合 `order_amount`（MySQL 1146/1054）。

修复规则（通用、与题号/探针 id 无关）：
1. 触发条件：上下文（filter 之后）没有任何 `role=fact` 表，且满足任一：
   - `table_infos` 为空（字段/取值/指标召回全空）→ 零召回兜底；
   - `default_assumption` 引用了事实级指标（金额/数量/订单/销售额等）→ 默认口径落不到维表。
   两个条件都不满足时**原样返回**（不改已有 answer 题的上下文）。
2. 补齐内容只覆盖“星型核心”，不做全量塞入：
   - 事实表：与已召回维表可连接的外键（外键名 = 维表主键名）+ `default_assumption`
     命中的度量列 + 默认口径含时间时的时间外键；
   - 已召回维表：只在缺主键时补主键列（保证 join 键存在，不补其它列）。
   列集合全部来自 meta 库（table_info/column_info），交给现有 `render_schema` 渲染。
"""

import copy
import re
from datetime import datetime

from langgraph.runtime import Runtime

from app.agent.context import DataAgentContext
from app.agent.state import DataAgentState, DateInfoState, DBInfoState, TableInfoState, ColumnInfoState
from app.core.logging import logger
from app.models.mysql.column_info_mysql import ColumnInfoMySQL
from app.models.mysql.table_info_mysql import TableInfoMySQL

# 事实级指标触发词：默认口径落到这些词上时，必须有事实表才能算
_FACT_TRIGGER_RE = re.compile(
    r"订单|销售额|销售总额|销售金额|金额|销量|件数|购买数量|数量|利润|收入"
    r"|order_amount|order_quantity|count\s*\(|sum\s*\(",
    re.I,
)
# 时间线索：默认口径带时间范围时，需要事实表的时间外键
_TIME_HINT_RE = re.compile(r"时间|日期|年|月|日|季度|date", re.I)
_TIME_COLUMN_RE = re.compile(r"date|日期|时间", re.I)


def has_fact_table(table_infos: list[TableInfoState] | None) -> bool:
    """上下文里是否已有事实表。"""
    return any(str((table or {}).get("role") or "") == "fact" for table in (table_infos or []))


def needs_fact_backfill(table_infos: list[TableInfoState] | None,
                        default_assumption: str | None) -> bool:
    """是否需要做星型核心补齐（纯规则，无 IO）。"""
    if has_fact_table(table_infos):
        return False
    if not table_infos:
        return True
    return bool(_FACT_TRIGGER_RE.search(default_assumption or ""))


def _column_text(column: ColumnInfoMySQL) -> str:
    parts = [str(column.name or ""), str(column.description or "")]
    parts.extend(str(item) for item in (column.alias or []))
    return " | ".join(parts).lower()


def _mentions(column: ColumnInfoMySQL, text: str) -> bool:
    """列名/描述/别名是否被默认口径文本引用（大小写不敏感）。"""
    lowered = (text or "").lower()
    if not lowered:
        return False
    if column.name and str(column.name).lower() in lowered:
        return True
    for alias in column.alias or []:
        if str(alias).lower() in lowered:
            return True
    return False


def _is_time_column(column: ColumnInfoMySQL) -> bool:
    return bool(_TIME_COLUMN_RE.search(_column_text(column)))


def _dim_primary_key_names(table_infos: list[TableInfoState] | None) -> set[str]:
    """已召回维表的主键列名集合：事实表外键名与之相同即可连接（星型模型约定）。"""
    names: set[str] = set()
    for table in table_infos or []:
        if str((table or {}).get("role") or "") != "dim":
            continue
        for column in table.get("columns") or []:
            if str((column or {}).get("role") or "") == "primary_key" and column.get("name"):
                names.add(str(column["name"]).lower())
    return names


def select_fact_columns(fact_columns: list[ColumnInfoMySQL],
                        table_infos: list[TableInfoState] | None,
                        default_assumption: str | None) -> list[ColumnInfoMySQL]:
    """挑选事实表要注入的“核心列”（纯函数）：外键 + 命中的度量列 + 时间外键。"""
    dim_pk_names = _dim_primary_key_names(table_infos)
    assumption = default_assumption or ""
    foreign_keys: list[ColumnInfoMySQL] = []
    measures: list[ColumnInfoMySQL] = []
    seen: set[tuple[str, str]] = set()

    for column in fact_columns:
        role = str(column.role or "")
        name = str(column.name or "")
        key = (role, name.lower())
        if role == "foreign_key":
            if name.lower() in dim_pk_names:
                if key not in seen:
                    foreign_keys.append(column)
                    seen.add(key)
            elif _TIME_HINT_RE.search(assumption) and _is_time_column(column):
                if key not in seen:
                    foreign_keys.append(column)
                    seen.add(key)
        elif role == "measure" and _mentions(column, assumption):
            if key not in seen:
                measures.append(column)
                seen.add(key)

    if not measures:  # 口径未点名度量时给全部度量（事实表度量集通常很小）
        for column in fact_columns:
            if str(column.role or "") == "measure" and (str(column.role or ""), str(column.name or "").lower()) not in seen:
                measures.append(column)
                seen.add((str(column.role or ""), str(column.name or "").lower()))
    return foreign_keys + measures


def build_fact_table_info(table: TableInfoMySQL,
                          columns: list[ColumnInfoMySQL]) -> TableInfoState:
    """把 meta 行转成 TableInfoState。

    注入列不携带 examples；外键/主键列不携带别名（`关联XX维度的外键` 描述已足够写 join），
    度量列保留别名（用于把“销售额/销量”等自然语言映射到事实列）。二者共同把
    schema 增量压在 ≤ +120 token（cl100k 代理口径）。
    """
    column_states: list[ColumnInfoState] = [
        ColumnInfoState(
            name=str(column.name or ""),
            type=str(column.type or ""),
            role=str(column.role or ""),
            description=str(column.description or ""),
            alias=list(column.alias or []) if str(column.role or "") == "measure" else [],
            examples=[],
        )
        for column in columns
    ]
    return TableInfoState(
        name=str(table.name or table.id or ""),
        role=str(table.role or ""),
        description=str(table.description or ""),
        columns=column_states,
    )


async def ensure_fact_core(table_infos: list[TableInfoState] | None,
                           default_assumption: str | None,
                           meta_mysql_repository) -> tuple[list[TableInfoState], dict]:
    """星型核心补齐：仅在需要时补主事实表核心列与已召回维表的主键列。

    返回 ``(新的 table_infos, 补齐信息)``；未触发时原样返回，补齐信息为空 dict。
    """
    table_infos = list(table_infos or [])
    if not needs_fact_backfill(table_infos, default_assumption):
        return table_infos, {}

    fact_tables: list[TableInfoMySQL] = await meta_mysql_repository.get_tables_by_role("fact")
    if not fact_tables:
        logger.warning("星型核心补齐跳过：meta 库无 role=fact 表")
        return table_infos, {}

    assumption = default_assumption or ""
    best_table: TableInfoMySQL | None = None
    best_columns: list[ColumnInfoMySQL] = []
    best_score = -1
    for fact_table in fact_tables:
        columns: list[ColumnInfoMySQL] = await meta_mysql_repository.get_columns_by_table_id(fact_table.id)
        score = sum(1 for column in columns
                    if str(column.role or "") == "measure" and _mentions(column, assumption))
        if score > best_score:
            best_table, best_columns, best_score = fact_table, columns, score

    if best_table is None:
        return table_infos, {}
    selected = select_fact_columns(best_columns, table_infos, assumption)
    if not selected:
        logger.warning(f"星型核心补齐跳过：fact={best_table.name} 没有可注入的核心列")
        return table_infos, {}

    new_table_infos = copy.deepcopy(table_infos)
    added_dim_keys: dict[str, str] = {}
    for table in new_table_infos:
        if str((table or {}).get("role") or "") != "dim":
            continue
        if any(str((column or {}).get("role") or "") == "primary_key"
               for column in table.get("columns") or []):
            continue
        key_columns: list[ColumnInfoMySQL] = await meta_mysql_repository.get_key_columns_by_table_id(
            table.get("name"))
        primary = next((column for column in key_columns
                        if str(column.role or "") == "primary_key"), None)
        if primary is None:
            continue
        table.setdefault("columns", []).append(ColumnInfoState(
            name=str(primary.name or ""),
            type=str(primary.type or ""),
            role=str(primary.role or ""),
            description=str(primary.description or ""),
            alias=list(primary.alias or []),
            examples=list(primary.examples or []),
        ))
        added_dim_keys[str(table.get("name"))] = str(primary.name or "")

    new_table_infos.append(build_fact_table_info(best_table, selected))
    info = {
        "reason": "empty_recall" if not table_infos else "default_assumption_fact_metric",
        "fact_table": str(best_table.name or best_table.id),
        "fact_columns": [str(column.name or "") for column in selected],
        "dim_key_columns": added_dim_keys,
    }
    logger.info(f"星型核心补齐: {info}")
    return new_table_infos, info


async def add_context(state: DataAgentState, runtime: Runtime[DataAgentContext]):
    writer = runtime.stream_writer
    writer({"stage": "添加上下文信息"})
    today = datetime.today()

    quarter = f"Q{(today.month - 1) // 3 + 1}"
    date_info = DateInfoState(
        date=today.strftime("%Y-%m-%d"),
        weekday=today.strftime("%A"),
        quarter=quarter,
    )

    db_info = DBInfoState(**await runtime.context['dw_mysql_repository'].get_db_info())
    table_infos, fact_core = await ensure_fact_core(
        state.get("table_infos"), state.get("default_assumption"),
        runtime.context['meta_mysql_repository'])
    logger.info(f'添加上下文信息-date_info:{date_info},db_info:{db_info}')
    patch = {
        "date_info": date_info,
        "db_info": db_info,
    }
    if fact_core:
        patch["table_infos"] = table_infos
    return patch
