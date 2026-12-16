from typing import Any, NotRequired, TypedDict

import yaml

from app.models.es.value_info_es import ValueInfoES
from app.models.qdrant.column_info_qdrant import ColumnInfoQdrant
from app.models.qdrant.metric_info_qdrant import MetricInfoQdrant


class MetricInfoState(TypedDict):
    name: str  # 指标名称
    description: str  # 指标描述
    alias: list[str]  # 指标别名
    definition: NotRequired[str]  # 业务定义/计算口径
    aggregation: NotRequired[str]  # 聚合方式
    default_time_range: NotRequired[str]  # 默认时间范围
    dimension_constraints: NotRequired[list[str]]  # 维度约束
    synonyms: NotRequired[list[str]]  # 同义词
    owner: NotRequired[str]  # 指标负责人
    external_evidence_status: NotRequired[str]  # 外部证据状态 aligned/conflict/blocked


class ColumnInfoState(TypedDict):
    name: str  # 字段名称
    type: str  # 字段类型
    role: str  # 字段角色（primary_key/foreign_key/dimension/measure）
    description: str  # 字段描述
    alias: list[str]  # 字段别名
    examples: list[Any]  # 字段示例


class TableInfoState(TypedDict):
    name: str  # 表名称
    role: str  # 表角色（fact/dim）
    description: str  # 表描述
    columns: list[ColumnInfoState]  # 字段信息


class DateInfoState(TypedDict):
    date: str  # 日期
    weekday: str  # 星期
    quarter: str  # 季度


class DBInfoState(TypedDict):
    dialect: str  # 数据库方言
    version: str  # 数据库版本


class DataAgentState(TypedDict):
    query: str  # 查询

    keywords: list[str]  # 关键词列表，由query分词和LLM生成得到，用于召回信息
    retrieved_metrics: list[MetricInfoQdrant]  # 召回的指标信息
    retrieved_columns: list[ColumnInfoQdrant]  # 召回的字段信息
    retrieved_values: list[ValueInfoES]  # 召回的字段值信息

    table_infos: list[TableInfoState]  # 合并的表信息
    metric_infos: list[MetricInfoState]  # 召回的指标信息

    date_info: DateInfoState  # 当前的日期信息
    db_info: DBInfoState  # 数据库信息

    sql: str  # 生成的SQL语句
    error: str  # 校验SQL语句的错误信息

    # C5 行为层：路由结果与行为输出
    behavior: NotRequired[str]  # answer/clarify/default/no_data/non_sql（needs_value_check 为内部态）
    message: NotRequired[str]  # 面向用户的行为文本（clarify/no_data/non_sql）
    no_data_reason: NotRequired[str]  # N08-001: 明确的 no_data 证据（有则禁止执行 SQL，返回 no_data）
    clarify_question: NotRequired[str]  # clarify 时返回的追问
    default_assumption: NotRequired[str]  # default 时追加到生成 prompt 的默认口径
    behavior_context: NotRequired[dict]  # 行为上下文（behavior/default_assumption 等）
    value_probe: NotRequired[dict]  # needs_value_check 时待探测的维度值 {column_hint,value}
    intercept_reason: NotRequired[str]  # 非 SQL 拦截原因
    behavior_raw: NotRequired[dict]  # 路由原始结果（规则来源或 LLM 原文），便于归因

    # D0-1 取值绑定：问题中的显式实体取值、已确认存在的取值、组合为空与探测异常
    entity_candidates: NotRequired[list[dict]]  # [{value,column_hint,source,confidence}]
    bound_values: NotRequired[list[str]]  # no_data_check 确认存在、必须绑定进 SQL 的取值
    value_combo_empty: NotRequired[bool]  # 单值存在但同维表组合为空（不判 no_data）
    probe_error: NotRequired[str]  # 维表探测异常（降级 answer 时保留原因）
    value_binding_missing: NotRequired[list[str]]  # SQL 未绑定的取值
    value_binding_repaired: NotRequired[bool]  # 是否通过一次修复完成绑定
    value_binding_rejected: NotRequired[str]  # 修复未被采纳的原因

    # B4 增量纠错：已纠错次数（最多 2 次）与每次纠错前的 DBMS 错误历史
    correction_attempts: int
    correction_history: list[str]

    # D0R2-1 禁执行硬约束：唯一执行入口拒绝执行时的计数与原因
    forbidden_execution_attempts: NotRequired[int]  # 被硬约束拒绝执行的次数（同一轮至多 1 次）
    forbidden_execution_reason: NotRequired[str]  # behavior_forbidden:<behavior> / empty_sql

    # D0R2-2 SQL 输出守卫：只标记「是否不可执行」，不改行为态
    output_guard_blocked: NotRequired[bool]  # 守卫判为非 SELECT/WITH 文本并终止
    output_guard_blocked_reason: NotRequired[str]  # non_select_text

    # D2-1 v3 失败自愈：generate_sql 路径首次被守卫拦截时允许重生成 1 次
    output_guard_retries: NotRequired[int]  # 已触发的重生成次数（≤1）
    output_guard_retry_done: NotRequired[bool]  # 本次已执行过重生成（防止死循环）

    # 输出列守卫（B1）：违规、是否已修复、修复后残留违规（仅记录，不再修复）
    sql_guard_violations: NotRequired[list[str]]
    sql_guard_repaired: NotRequired[bool]
    sql_guard_remaining: NotRequired[list[str]]
    sql_guard_repair_rejected: NotRequired[str]  # 拒绝原因：order_by_changed / invalid_sql

    # T06 多轮会话：由 checkpointer 按 thread_id 持久化，messages 为裁剪后的已完成轮次摘要
    messages: NotRequired[list[dict]]
    history_summary: NotRequired[str]
    turn_count: NotRequired[int]
    previous_query: NotRequired[str]
    previous_sql: NotRequired[str]
    previous_behavior: NotRequired[str]
    previous_bound_values: NotRequired[list[str]]
    previous_table_infos: NotRequired[list[TableInfoState]]
    previous_metric_infos: NotRequired[list[MetricInfoState]]
    previous_default_assumption: NotRequired[str]
    followup_carry: NotRequired[bool]

    # 执行结果摘要（只存行数/列名/截断标记，不存结果明细）
    result_row_count: NotRequired[int]
    result_columns: NotRequired[list[str]]
    result_truncated: NotRequired[bool]


if __name__ == '__main__':
    columns = [
        ColumnInfoState(
            name="id",
            type="int",
            role="primary_key",
            description="编号",
            alias=["编号"],
            examples=["1", "2", "3"]
        ),
        ColumnInfoState(
            name="name",
            type="varchar",
            role="dimension",
            description="名称",
            alias=["名称"],
            examples=["张三", "李四", "王五"]
        ),
        ColumnInfoState(
            name="age",
            type="int",
            role="measure",
            description="年龄",
            alias=["年龄"],
            examples=["18", "19", "20"]
        )
    ]
    table = TableInfoState(
        name="user",
        role="fact",
        description="用户信息",
        columns=columns
    )

    print(yaml.safe_dump(table, allow_unicode=True, sort_keys=False))
