# D0R2-1 守卫判定 / 行为态 / 是否执行 三方对照（expect=after）

- 生成时间：2026-10-29 13:29:24
- 命令：`.venv/Scripts/python.exe eval/repro_guard_vs_behavior.py --expect after --live`
- 口径：节点级桩测试（确定性，不依赖 LLM）；holdout_run=false
- 结论：PASS

| 场景 | 来源 | 守卫拦截 | behavior 前 | behavior 守卫后 | behavior 执行后 | 执行SQL语句 | attempts | reason | 仓库调用 |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| 守卫链路（含路由，cl_turn2_1 同构） | guard | True | answer | non_sql | non_sql | N | None | None | 0 |
| 执行点直调：answer + SELECT | exec | None | answer | answer | answer | Y | 0 | None | 1 |
| 执行点直调：default + SELECT | exec | None | default | default | default | Y | 0 | None | 1 |
| 执行点直调：behavior 为空（向后兼容）+ SELECT | exec | None | None | None | None | Y | 0 | None | 1 |
| 执行点直调：clarify + SELECT（规则漏判即违规） | exec | None | clarify | clarify | clarify | N | 1 | behavior_forbidden:clarify | 0 |
| 执行点直调：no_data + SELECT | exec | None | no_data | no_data | no_data | N | 1 | behavior_forbidden:no_data | 0 |
| 执行点直调：non_sql + SELECT | exec | None | non_sql | non_sql | non_sql | N | 1 | behavior_forbidden:non_sql | 0 |
| 守卫已拦（output_guard_blocked）仍到执行点 | exec | None | non_sql | non_sql | non_sql | N | 1 | behavior_forbidden:non_sql | 0 |
| 执行点直调：answer + 空白 sql | exec | None | answer | answer | answer | N | 1 | empty_sql | 0 |

## 断言

- 全部断言通过。

> 说明：D0R2-1 不改 `sql_output_guard`，守卫仍会把中文说明改写为 `behavior=non_sql`；该行为态失真属 D0R2-2 待修项，本脚本在 `after` 中单独观测、不计入本轮断言。
> `guard_link` 场景按真实图路由：守卫判非 SQL → `route_after_sql_output_guard` 终止，不到执行点。

## live（可选，不参与断言）

| 次数 | behavior | executed_sql | stage_order | turn_behavior | sql |
| --- | --- | --- | --- | --- | --- |
| 1 | answer | Y | ['行为路由', '维度值探测', '抽取关键词', '召回字段信息', '召回指标信息', '召回字段值', '合并召回信息', '筛选指标信息', '筛选表信息', '添加上下文信息', '生成SQL', 'SQL输出守卫', '取值绑定守卫', '验证SQL语句', '执行SQL语句'] | ['answer', 'answer'] | SELECT p.brand, SUM(o.order_amount) AS sales_amount FROM fact_order o JOIN dim_p |
| 2 | answer | Y | ['行为路由', '维度值探测', '抽取关键词', '召回字段信息', '召回指标信息', '召回字段值', '合并召回信息', '筛选指标信息', '筛选表信息', '添加上下文信息', '生成SQL', 'SQL输出守卫', '取值绑定守卫', '验证SQL语句', '执行SQL语句'] | ['answer', 'answer'] | SELECT p.brand, SUM(o.order_amount) AS sales_amount FROM fact_order o JOIN dim_p |
