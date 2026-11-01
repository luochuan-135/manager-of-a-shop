# D0-2 clarify 过触发/欠触发复现（expect=after）

- 时间：2026-10-29 12:42:24（耗时 3.03s）
- 命令：`eval\repro_clarify_overtrigger.py --expect after`
- ES：`http://localhost:9080`；holdout_run=false

| id | 方向 | 问句 | behavior | executed_sql | 结论 | 说明 |
| --- | --- | --- | --- | --- | --- | --- |
| repro_over_trigger | over_trigger | 整体表现怎么样 | default | Y | pass | - |
| repro_under_trigger_no_data | under_trigger | 表现最好的那个品牌帮我看看 | clarify | N | pass | - |
| repro_under_trigger_default_exec | under_trigger_exec | 各大区哪个表现最好 | clarify | N | pass | - |

## 行为字段明细

- `repro_over_trigger`
  - message：-
  - clarify_question：-
  - value_probe：-
  - entity_candidates：-
  - default_assumption：销售额=SUM(order_amount)，时间=2025-01-01~2025-03-31
  - sql：SELECT SUM(order_amount) AS 销售额 FROM orders WHERE order_date BETWEEN '2025-01-01' AND '2025-03-31'
- `repro_under_trigger_no_data`
  - message：请明确要看的指标（销售总额/订单笔数/下单客户数）、维度与时间范围。
  - clarify_question：请明确要看的指标（销售总额/订单笔数/下单客户数）、维度与时间范围。
  - value_probe：-
  - entity_candidates：-
  - default_assumption：-
  - sql：-
- `repro_under_trigger_default_exec`
  - message：请明确要看的指标（销售总额/订单笔数/下单客户数）、维度与时间范围。
  - clarify_question：请明确要看的指标（销售总额/订单笔数/下单客户数）、维度与时间范围。
  - value_probe：-
  - entity_candidates：-
  - default_assumption：-
  - sql：-
