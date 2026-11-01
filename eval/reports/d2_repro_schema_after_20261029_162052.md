# D2-3 schema 幻觉复现（expect=after）

- 时间：2026-10-29 16:20:52（耗时 3.93s）；holdout_run=false
- 命令：`.venv/Scripts/python.exe eval/repro_d2_schema.py --expect after`

| id | 问题 | behavior | default 口径 | 召回表 | 上下文表(role) | schema token | SQL | 执行错误 | 结论 |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| cl_over_1 | 整体表现怎么样 | default | 销售额=SUM(order_amount)，时间=2025-01-01~2025-03-31 | - | fact_order(fact) | 91 | `SELECT SUM(order_amount) AS 销售额 FROM fact_order WHERE date_id BETWEEN 20250101 AND 20250331` | - | pass |
| cl_over_2 | 最近生意如何 | default | 销售额=SUM(order_amount)，时间=2025-01-01~2025-03-31 | - | fact_order(fact) | 91 | `SELECT SUM(order_amount) AS 销售额 FROM fact_order WHERE date_id BETWEEN 20250101 AND 20250331` | - | pass |
| C5B004 | 各品类卖得怎么样？ | default | 销售额=SUM(order_amount)，时间=2025-01-01~2025-03-31 | dim_product | dim_product(dim)/fact_order(fact) | 281 | `SELECT dp.category, SUM(fo.order_amount) AS sales_amount FROM fact_order fo JOIN dim_product dp ON fo.product_id = dp.product_id WHERE fo.date_id BETWEEN 20250101 AND 20250331 GROUP BY dp.category ORDER BY sales_amount DESC` | - | pass |

## 上下文 schema（after）

### cl_over_1

```
表: fact_order (fact) - 订单事实表，记录订单数量和金额等核心指标。
  列: date_id:int:foreign_key 关联时间维度的外键。 | 别名:日期,下单日期 | 示例:-
  列: order_amount:float:measure 订单金额。 | 别名:销售额,订单金额,收入 | 示例:-
```

### cl_over_2

```
表: fact_order (fact) - 订单事实表，记录订单数量和金额等核心指标。
  列: date_id:int:foreign_key 关联时间维度的外键。 | 别名:日期,下单日期 | 示例:-
  列: order_amount:float:measure 订单金额。 | 别名:销售额,订单金额,收入 | 示例:-
```

### C5B004

```
表: dim_product (dim) - 商品维度表，描述商品的基本属性信息。
  列: category:varchar(50):dimension 商品所属品类。 | 别名:商品类别,品类,分类 | 示例:手机数码,家用电器,鞋靴
  列: brand:varchar(50):dimension 商品品牌名称。 | 别名:品牌,品牌名称 | 示例:苹果,三星,华为
  列: product_id:varchar(20):primary_key 商品唯一标识。 | 别名:商品ID,产品ID | 示例:P001,P002,P003
表: fact_order (fact) - 订单事实表，记录订单数量和金额等核心指标。
  列: date_id:int:foreign_key 关联时间维度的外键。 | 别名:日期,下单日期 | 示例:-
  列: product_id:varchar(20):foreign_key 关联商品维度的外键。 | 别名:商品ID,产品ID | 示例:-
  列: order_amount:float:measure 订单金额。 | 别名:销售额,订单金额,收入 | 示例:-
```
