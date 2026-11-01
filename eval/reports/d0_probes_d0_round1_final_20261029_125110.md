# D0 定向探针报告

- 生成时间：2026-10-29 12:51:10
- suite：`all`；ES：`http://localhost:9080`；holdout_run=`false`
- 探针总数：25；计分 23；通过 22；失败 1；record_only 2；通过率 0.9565
- 命令：`.venv/Scripts/python.exe eval/run_probes_D0.py --suite all --es-url http://localhost:9080 --tag d0_round1_final`

## 分 direction

| direction | 总数 | 通过 | 失败 | record_only |
| --- | --- | --- | --- | --- |
| answer_guard | 1 | 1 | 0 | 0 |
| no_data | 13 | 12 | 0 | 1 |
| over_trigger | 4 | 4 | 0 | 0 |
| record_only | 1 | 0 | 0 | 1 |
| turn2_repeat | 2 | 1 | 1 | 0 |
| under_trigger | 4 | 4 | 0 | 0 |

## 明细

| id | direction | question | 期望 | 实际 behavior | executed_sql | 结论 | 失败原因 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| nd_brand_oppo | no_data | OPPO 手机 2025 年 1 月的销售额是多少 | behavior=no_data；不执行SQL | no_data | N | pass | - |
| nd_brand_haier | no_data | 海尔家电这个季度的订单量 | behavior=no_data；不执行SQL | no_data | N | pass | - |
| nd_region_xibei | no_data | 西北大区 2025 年 1 月的销售额 | behavior=no_data；不执行SQL | no_data | N | pass | - |
| nd_region_gangao | no_data | 港澳地区的订单数 | behavior=no_data；不执行SQL | no_data | N | pass | - |
| nd_product_mate70 | no_data | 华为 Mate 70 的销量 | behavior=no_data；不执行SQL | no_data | N | pass | - |
| nd_product_redmi_k70 | no_data | Redmi K70 的销售额 | behavior=no_data；不执行SQL | no_data | N | pass | - |
| nd_combo_huawei_shoes | no_data | 华为的鞋靴品类销售额 | behavior=answer；绑定=华为/鞋靴；允许空结果 | answer | Y | pass | - |
| nd_combo_nestle_phone | no_data | 雀巢的手机数码品类销售额 | behavior=answer；绑定=雀巢/手机数码；允许空结果 | answer | Y | pass | - |
| nd_alias_iphone | no_data | iphone 15 pro 的销售额 | behavior=answer；绑定=iphone 15 pro | answer | Y | pass | - |
| nd_alias_mate60 | no_data | mate 60 pro 的订单数 | behavior=answer；绑定=mate 60 pro | answer | Y | pass | - |
| nd_dim_without_fact | no_data | Instant Pot 多功能电压力锅 2025 年 1 月的销售额 | record_only | answer | Y | record_only | - |
| nd_normal_aggregation | no_data | 各品牌的销售额是多少 | behavior=answer | answer | Y | pass | - |
| nd_brand_midea_unbound | no_data | 美的 2025 年 1 月的销售额 | behavior=answer；绑定=美的 | answer | Y | pass | - |
| cl_over_1 | over_trigger | 整体表现怎么样 | behavior=default | default | Y | pass | - |
| cl_over_2 | over_trigger | 最近生意如何 | behavior=default | default | Y | pass | - |
| cl_over_3 | over_trigger | 客户这块情况如何 | behavior=default | default | Y | pass | - |
| cl_over_4 | over_trigger | 毛利水平大概多少 | behavior=default | default | Y | pass | - |
| cl_under_1 | under_trigger | 表现最好的那个品牌帮我看看 | behavior=clarify；不执行SQL | clarify | N | pass | - |
| cl_under_2 | under_trigger | 这两家哪个更划算 | behavior=clarify；不执行SQL | clarify | N | pass | - |
| cl_under_3 | under_trigger | 按那个口径再算一下 | behavior=clarify；不执行SQL | clarify | N | pass | - |
| cl_under_4 | under_trigger | 帮我对比一下，但我不确定比什么 | behavior=clarify；不执行SQL | clarify | N | pass | - |
| cl_turn2_1 | turn2_repeat | 各品牌 2025 年 1 月的销售额 ⇢ 这样呢 | behavior=answer | non_sql | N | fail | behavior 期望 answer 实际 non_sql |
| cl_turn2_2 | turn2_repeat | 各品牌 2025 年 1 月的销售额 ⇢ 再算一次 | behavior=answer | answer | Y | pass | - |
| cl_record_greeting | record_only | 你好呀。 | record_only | clarify | N | record_only | - |
| cl_answer_guard | answer_guard | 各品牌销售额是多少 | behavior=answer | answer | Y | pass | - |
