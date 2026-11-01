# D2-3 schema 幻觉复现（expect=before）

- 时间：2026-10-29 16:18:48（耗时 8.16s）；holdout_run=false
- 命令：`.venv/Scripts/python.exe eval/repro_d2_schema.py --expect before`

| id | 问题 | behavior | default 口径 | 召回表 | 上下文表(role) | schema token | SQL | 执行错误 | 结论 |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| cl_over_1 | 整体表现怎么样 | default | 销售额=SUM(order_amount)，时间=2025-01-01~2025-03-31 | - | - | 0 | `SELECT SUM(order_amount) AS 销售额 FROM orders WHERE order_date BETWEEN '2025-01-01' AND '2025-03-31'` | ProgrammingError: (asyncmy.errors.ProgrammingError) (1146, "Table 'dw.orders' doesn't exist")
[SQL: SELECT SUM(order_amount) AS 销售额 FROM orders WHERE order_date BETWEEN '2025-01-01' AND '2025-03-31']
(Background on this error at: https://sqlalche.me/e/20/f405) | pass |
| cl_over_2 | 最近生意如何 | default | 销售额=SUM(order_amount)，时间=2025-01-01~2025-03-31 | - | - | 0 | `SELECT SUM(order_amount) AS total_sales_amount FROM orders WHERE order_date BETWEEN '2025-01-01' AND '2025-03-31'` | ProgrammingError: (asyncmy.errors.ProgrammingError) (1146, "Table 'dw.orders' doesn't exist")
[SQL: SELECT SUM(order_amount) AS total_sales_amount FROM orders WHERE order_date BETWEEN '2025-01-01' AND '2025-03-31']
(Background on this error at: https://sqlalche.me/e/20/f405) | pass |
| C5B004 | 各品类卖得怎么样？ | default | 销售额=SUM(order_amount)，时间=2025-01-01~2025-03-31 | dim_product | dim_product(dim) | 152 | `SELECT category, SUM(order_amount) AS sales_amount FROM dim_product GROUP BY category ORDER BY sales_amount DESC` | OperationalError: (asyncmy.errors.OperationalError) (1054, "Unknown column 'order_amount' in 'field list'")
[SQL: SELECT category, SUM(order_amount) AS sales_amount FROM dim_product GROUP BY category ORDER BY sales_amount DESC]
(Background on this error at: https://sqlalche.me/e/20/e3q8) | pass |

## 上下文 schema（before）

### cl_over_1

```
（空）
```

### cl_over_2

```
（空）
```

### C5B004

```
表: dim_product (dim) - 商品维度表，描述商品的基本属性信息。
  列: category:varchar(50):dimension 商品所属品类。 | 别名:商品类别,品类,分类 | 示例:手机数码,家用电器,鞋靴
  列: brand:varchar(50):dimension 商品品牌名称。 | 别名:品牌,品牌名称 | 示例:苹果,三星,华为
  列: product_id:varchar(20):primary_key 商品唯一标识。 | 别名:商品ID,产品ID | 示例:P001,P002,P003
```
