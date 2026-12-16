import copy

from langgraph.runtime import Runtime

from app.agent.context import DataAgentContext
from app.agent.state import DataAgentState, TableInfoState, ColumnInfoState, MetricInfoState
from app.core.logging import logger
from app.models.mysql.column_info_mysql import ColumnInfoMySQL
from app.models.mysql.table_info_mysql import TableInfoMySQL
from app.models.qdrant.column_info_qdrant import ColumnInfoQdrant


async def merge_retrieved_info(state: DataAgentState, runtime: Runtime[DataAgentContext]):
    writer = runtime.stream_writer
    writer({"stage": "合并召回信息"})
    retrieved_columns = state["retrieved_columns"]
    retrieved_values = state["retrieved_values"]
    retrieved_metrics = state["retrieved_metrics"]
    query = state["query"]
    meta_mysql_repository = runtime.context['meta_mysql_repository']

    table_infos: list[TableInfoState] = []
    metric_infos: list[MetricInfoState] = []

    id_to_column_map: dict[str, ColumnInfoQdrant] = {value['id']: value for value in retrieved_columns}

    # 指标关联列先入图，使“已有表”判定覆盖字段召回 + 指标关联列
    for retrieved_metric in retrieved_metrics:
        relevant_columns = retrieved_metric['relevant_columns']
        for column_id in relevant_columns:
            if column_id not in id_to_column_map:
                column_info: ColumnInfoMySQL = await meta_mysql_repository.get_column_by_id(column_id)
                id_to_column_map[column_id] = _convert_column_info_from_mysql_to_qdrant(column_info)

    existing_table_ids: set[str] = {column['table_id'] for column in id_to_column_map.values()}
    skipped_tables: set[str] = set()

    for retrieved_value in retrieved_values:
        column_id = retrieved_value['column_id']
        value = retrieved_value['value']
        if column_id in id_to_column_map:
            if value not in id_to_column_map[column_id]['examples']:
                id_to_column_map[column_id]['examples'].append(value)
            continue

        table_id = retrieved_value.get('table_id')
        if table_id and table_id not in existing_table_ids:
            table_name = str(retrieved_value.get('table_name') or '').lower()
            if not _value_table_allowed(table_name, query):
                skipped_tables.add(table_name or table_id)
                continue
            existing_table_ids.add(table_id)

        column_info: ColumnInfoMySQL = await meta_mysql_repository.get_column_by_id(column_id)
        if value not in column_info.examples:
            column_info.examples.append(value)
        id_to_column_map[column_id] = _convert_column_info_from_mysql_to_qdrant(column_info)

    if skipped_tables:
        logger.info(f"value_recall 维表噪声门控：跳过 {sorted(skipped_tables)}（问题关键词不要求该维表）")

    table_to_columns_map: dict[str, list[ColumnInfoQdrant]] = {}
    for column in id_to_column_map.values():
        if column['table_id'] not in table_to_columns_map:
            table_to_columns_map[column['table_id']] = []
        table_to_columns_map[column['table_id']].append(column)

    for table_id, columns in table_to_columns_map.items():
        table_info: TableInfoMySQL = await meta_mysql_repository.get_table_by_id(table_id)
        column_states: list[ColumnInfoState] = []
        column_state_ids: list[str] = []
        for column in columns:
            column_state = _convert_column_info_from_qdrant_to_state(column)
            column_state_ids.append(column['id'])
            column_states.append(column_state)

        key_columns = await meta_mysql_repository.get_key_columns_by_table_id(table_id)
        for key_column in key_columns:
            if key_column.id not in column_state_ids:
                key_column_state = _convert_column_info_from_mysql_to_state(key_column)
                column_states.append(key_column_state)

        table_info_state = TableInfoState(
            name=table_info.name,
            role=table_info.role,
            description=table_info.description,
            columns=column_states
        )
        table_infos.append(table_info_state)

    for metric in retrieved_metrics:
        metric_info_state = MetricInfoState(
            name=metric['name'],
            description=metric.get('description') or '',
            alias=list(metric.get('alias') or [])
        )
        # T12：保留 Qdrant payload 中的 6 个语义字段，避免召回链路丢弃指标定义
        for field in ("definition", "aggregation", "default_time_range",
                      "dimension_constraints", "synonyms", "owner"):
            if metric.get(field) not in (None, "", []):
                metric_info_state[field] = metric[field]
        metric_infos.append(metric_info_state)

    if state.get("followup_carry"):
        table_infos = _carry_previous_tables(table_infos, state.get("previous_table_infos"))
        metric_infos = _carry_previous_metrics(metric_infos, state.get("previous_metric_infos"))

    logger.info("召回信息合并成功")
    return {"table_infos": table_infos, "metric_infos": metric_infos}


def _carry_previous_tables(table_infos: list[TableInfoState],
                           previous_tables: list[dict] | None) -> list[TableInfoState]:
    """T06 followup：把上一轮召回的表/列补回当前上下文（按表名/列名去重，deepcopy 防污染）。"""
    by_name = {str(t.get("name")): t for t in table_infos if isinstance(t, dict)}
    for prev in previous_tables or []:
        if not isinstance(prev, dict) or not prev.get("name"):
            continue
        name = str(prev["name"])
        existing = by_name.get(name)
        if existing is None:
            copied = copy.deepcopy(prev)
            table_infos.append(copied)
            by_name[name] = copied
            continue
        existing_cols = {str(c.get("name")) for c in (existing.get("columns") or []) if isinstance(c, dict)}
        for column in prev.get("columns") or []:
            if isinstance(column, dict) and str(column.get("name")) not in existing_cols:
                existing.setdefault("columns", []).append(copy.deepcopy(column))
                existing_cols.add(str(column.get("name")))
    return table_infos


def _carry_previous_metrics(metric_infos: list[MetricInfoState],
                            previous_metrics: list[dict] | None) -> list[MetricInfoState]:
    existing = {str(m.get("name")) for m in metric_infos if isinstance(m, dict)}
    for prev in previous_metrics or []:
        if isinstance(prev, dict) and prev.get("name") and str(prev["name"]) not in existing:
            metric_infos.append(copy.deepcopy(prev))
            existing.add(str(prev["name"]))
    return metric_infos


# value_recall 新增维表的关键词门控：仅当该维表尚未出现在上下文中时生效。
# 已有表/已有列不受影响；未列出的表默认允许。
_VALUE_TABLE_KEYWORDS: dict[str, tuple[str, ...]] = {
    "dim_date": ("按月", "每月", "每个月", "各月", "月度", "季度", "按季",
                 "年度", "按年", "年份", "趋势", "日期分布"),
    "dim_customer": ("姓名", "名称", "性别", "会员", "等级", "客户名称", "客户信息"),
    "dim_product": ("商品名称", "产品名称", "品牌", "品类", "分类"),
    "dim_region": ("省份", "大区", "地区", "区域", "城市", "省"),
}


def _value_table_allowed(table_name: str, query: str) -> bool:
    """问题是否要求新增该维表；未配置关键词的表默认允许。"""
    keywords = _VALUE_TABLE_KEYWORDS.get(table_name)
    if not keywords:
        return True
    return any(keyword in (query or "") for keyword in keywords)


def _convert_column_info_from_mysql_to_qdrant(column_info: ColumnInfoMySQL) -> ColumnInfoQdrant:
    return ColumnInfoQdrant(
        id=column_info.id,
        name=column_info.name,
        type=column_info.type,
        role=column_info.role,
        examples=column_info.examples,
        description=column_info.description,
        alias=column_info.alias,
        table_id=column_info.table_id
    )


def _convert_column_info_from_qdrant_to_state(column_info: ColumnInfoQdrant) -> ColumnInfoState:
    return ColumnInfoState(
        name=column_info['name'],
        type=column_info['type'],
        role=column_info['role'],
        description=column_info['description'],
        alias=column_info['alias'],
        examples=column_info['examples']
    )


def _convert_column_info_from_mysql_to_state(column_info: ColumnInfoMySQL) -> ColumnInfoState:
    return ColumnInfoState(
        name=column_info.name,
        type=column_info.type,
        role=column_info.role,
        description=column_info.description,
        alias=column_info.alias,
        examples=column_info.examples
    )
