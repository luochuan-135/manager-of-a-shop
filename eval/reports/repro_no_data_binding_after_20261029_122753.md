# D0-1 no_data 值绑定复现（expect=after）

- 时间：2026-10-29 12:27:53（耗时 0.08s）
- 命令：`eval\repro_no_data_binding.py --expect after`

| id | 模式 | 取值 | behavior | executed_sql | SQL 含取值 | 结果行数 | 全量聚合行数 | 结论 | 说明 |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| repro_brand_not_exist | 品牌不存在 | OPPO | no_data | N | N | None | 1 | pass | - |
| repro_region_not_exist | 大区不存在 | 西北 | no_data | N | N | None | 1 | pass | - |
| repro_product_not_exist | 商品不存在 | Mate 70 | no_data | N | N | None | 1 | pass | - |

## 执行 SQL

- `repro_brand_not_exist`：`-`
- `repro_region_not_exist`：`-`
- `repro_product_not_exist`：`-`
