# D0R2-3 寒暄误判复现（expect=after）

- 时间：2026-10-29 13:49:06（耗时 2.08s）
- 命令：`eval\repro_greeting.py --expect after`
- ES：`http://localhost:9080`；holdout_run=false

| id | 类型 | 问句 | behavior | non_sql_kind | executed_sql | 结论 | 说明 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| repro_greeting_hello | 寒暄（主证据） | 你好呀。 | non_sql | greeting | N | pass | - |
| repro_greeting_thanks | 致谢 | 谢谢！ | non_sql | greeting | N | pass | - |
| repro_greeting_bye | 告别 | 再见 | non_sql | greeting | N | pass | - |
| repro_greeting_who | 自我介绍 / 身份 | 你是谁呀 | non_sql | capability | N | pass | - |
| repro_rev_vague | 反向：模糊业务问句 | 最近怎么样 | clarify | - | N | pass | - |
| repro_rev_business | 反向：寒暄前缀 + 业务内容 | 你好，帮我查一下各品类销售额 | answer | - | Y | pass | - |

## 行为字段明细

- `repro_greeting_hello`（你好呀。）
  - behavior：non_sql
  - non_sql_kind：greeting
  - message：你好，我是数据查询助手，可以把自然语言问题转换成只读 SQL 并查询数据仓库，例如“各品类销售额是多少”。
  - sql：-
  - stage_order：行为路由
  - graph_error：-
- `repro_greeting_thanks`（谢谢！）
  - behavior：non_sql
  - non_sql_kind：greeting
  - message：你好，我是数据查询助手，可以把自然语言问题转换成只读 SQL 并查询数据仓库，例如“各品类销售额是多少”。
  - sql：-
  - stage_order：行为路由
  - graph_error：-
- `repro_greeting_bye`（再见）
  - behavior：non_sql
  - non_sql_kind：greeting
  - message：你好，我是数据查询助手，可以把自然语言问题转换成只读 SQL 并查询数据仓库，例如“各品类销售额是多少”。
  - sql：-
  - stage_order：行为路由
  - graph_error：-
- `repro_greeting_who`（你是谁呀）
  - behavior：non_sql
  - non_sql_kind：capability
  - message：我可以把自然语言问题转换成只读 SQL 并查询数据仓库，例如按品类/品牌/大区/会员等级统计销售额、订单数、客户数。
  - sql：-
  - stage_order：行为路由
  - graph_error：-
- `repro_rev_vague`（最近怎么样）
  - behavior：clarify
  - non_sql_kind：-
  - message：请明确要看的指标（销售总额/订单笔数/下单客户数）、维度与时间范围。
  - sql：-
  - stage_order：行为路由
  - graph_error：-
- `repro_rev_business`（你好，帮我查一下各品类销售额）
  - behavior：answer
  - non_sql_kind：-
  - message：-
  - sql：SELECT dp.category, SUM(fo.order_amount) AS 销售额 FROM fact_order fo JOIN dim_product dp ON fo.product_id = dp.product_id GROUP BY dp.category ORDER BY 销售额 DESC
  - stage_order：行为路由 → 维度值探测 → 抽取关键词 → 召回字段信息 → 召回指标信息 → 召回字段值 → 合并召回信息 → 筛选指标信息 → 筛选表信息 → 添加上下文信息 → 生成SQL → SQL输出守卫 → 取值绑定守卫 → 验证SQL语句 → 执行SQL语句
  - graph_error：-
