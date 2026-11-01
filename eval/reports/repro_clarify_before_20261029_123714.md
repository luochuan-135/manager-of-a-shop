# D0-2 clarify 过触发/欠触发复现（expect=before）

- 时间：2026-10-29 12:37:14（耗时 0.05s）
- 命令：`eval\repro_clarify_overtrigger.py --expect before`
- ES：`http://localhost:9080`；holdout_run=false

| id | 方向 | 问句 | behavior | executed_sql | 结论 | 说明 |
| --- | --- | --- | --- | --- | --- | --- |
| repro_over_trigger | over_trigger | 整体表现怎么样 | clarify | N | pass | - |
| repro_under_trigger_no_data | under_trigger | 表现最好的那个品牌帮我看看 | no_data | N | pass | - |
| repro_under_trigger_default_exec | under_trigger_exec | 这几个品牌表现最好的是哪个 | no_data | N | fail | behavior 期望 default 实际 no_data；期望已执行 SQL（缺陷未复现） |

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
  - message：未在库中找到“这几个”（品牌），暂无法回答；请确认取值或换一个可用的值。
  - clarify_question：-
  - value_probe：{'column_hint': 'brand', 'value': '这几个'}
  - entity_candidates：-
  - default_assumption：-
  - sql：-
