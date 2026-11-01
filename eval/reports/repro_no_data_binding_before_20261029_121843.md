# D0-1 no_data 值绑定复现（expect=before）

- 时间：2026-10-29 12:18:43（耗时 4.26s）
- 命令：`eval\repro_no_data_binding.py --expect before`

| id | 模式 | 取值 | behavior | executed_sql | SQL 含取值 | 结果行数 | 全量聚合行数 | 结论 | 说明 |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| repro_brand_not_exist | 品牌不存在 | OPPO | answer | Y | Y | 1 | 1 | fail | 期望 SQL 不含取值，实际已绑定（缺陷未复现） |
| repro_region_not_exist | 大区不存在 | 西北 | answer | Y | Y | 1 | 1 | fail | 期望 SQL 不含取值，实际已绑定（缺陷未复现） |
| repro_product_not_exist | 商品不存在 | Mate 70 | answer | Y | Y | 1 | 1 | fail | 期望 SQL 不含取值，实际已绑定（缺陷未复现） |

## 执行 SQL

- `repro_brand_not_exist`：`SELECT SUM(f.order_amount) AS 销售额 FROM fact_order f JOIN dim_product p ON f.product_id = p.product_id JOIN dim_date d ON f.date_id = d.date_id WHERE p.brand = 'OPPO' AND d.year = 2025 AND d.month = 1`
- `repro_region_not_exist`：`SELECT SUM(fo.order_amount) AS 销售额 FROM fact_order fo JOIN dim_region dr ON fo.region_id = dr.region_id WHERE dr.region_name = '西北' AND fo.date_id >= 20250101 AND fo.date_id <= 20250131`
- `repro_product_not_exist`：`SELECT SUM(order_quantity) AS 销量 FROM fact_order WHERE product_id IN (SELECT product_id FROM dim_product WHERE product_name = '华为 Mate 70')`
