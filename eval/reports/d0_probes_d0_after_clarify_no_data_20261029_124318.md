# D0 定向探针报告

- 生成时间：2026-10-29 12:43:18
- suite：`no_data`；ES：`http://localhost:9080`；holdout_run=`false`
- 探针总数：13；计分 12；通过 12；失败 0；record_only 1；通过率 1.0
- 命令：`.venv/Scripts/python.exe eval/run_probes_D0.py --suite no_data --tag d0_after_clarify_no_data`

## 分 direction

| direction | 总数 | 通过 | 失败 | record_only |
| --- | --- | --- | --- | --- |
| no_data | 13 | 12 | 0 | 1 |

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
