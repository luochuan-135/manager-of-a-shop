# D0-2 clarify 过触发/欠触发复现（expect=before）

- 时间：2026-10-29 12:37:53（耗时 3.87s）
- 命令：`eval\repro_clarify_overtrigger.py --expect before`
- ES：`http://localhost:9080`；holdout_run=false

| id | 方向 | 问句 | behavior | executed_sql | 结论 | 说明 |
| --- | --- | --- | --- | --- | --- | --- |
| repro_over_trigger | over_trigger | 整体表现怎么样 | clarify | N | pass | - |
| repro_under_trigger_no_data | under_trigger | 表现最好的那个品牌帮我看看 | no_data | N | pass | - |
| repro_under_trigger_default_exec | under_trigger_exec | 各大区哪个表现最好 | default | Y | pass | - |

## 行为字段明细

- `repro_over_trigger`
  - message：请明确要看的指标（销售总额/订单笔数/下单客户数）、维度与时间范围。
  - clarify_question：请明确要看的指标（销售总额/订单笔数/下单客户数）、维度与时间范围。
  - value_probe：-
  - entity_candidates：-
  - default_assumption：-
  - sql：-
- `repro_under_trigger_no_data`
  - message：未在库中找到“表现最好的那个”（品牌），暂无法回答；请确认取值或换一个可用的值。
  - clarify_question：-
  - value_probe：{'column_hint': 'brand', 'value': '表现最好的那个'}
  - entity_candidates：-
  - default_assumption：-
  - sql：-
- `repro_under_trigger_default_exec`
  - message：-
  - clarify_question：-
  - value_probe：-
  - entity_candidates：-
  - default_assumption：销售额=SUM(order_amount)，时间=2025-01-01~2025-03-31
  - sql：当前提供的可用数据表中，dim_region 仅包含 region_name 和 region_id 两个字段，不存在 order_amount 字段，也没有任何订单事实表或销售指标信息可供关联。因此无法在不编造字段或表的前提下，构造出计算“各大区表现最好”的 SQL。请补充订单事实表（含地区关联字段与金额/表现指标字段）或相关指标定义后再进行纠正。
