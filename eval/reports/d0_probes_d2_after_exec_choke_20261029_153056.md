# D0 定向探针报告

- 生成时间：2026-10-29 15:30:56
- suite：`all`；ES：`http://localhost:9080`；holdout_run=`false`；repeat=2
- 探针总数：43；计分 41；通过 33；失败 8；record_only 2；通过率（新口径）0.8049；通过率（旧口径）1.0
- 稳定性（新口径）：stable_pass 33；stable_fail 6；flaky 2；稳定通过率 0.8462；flaky_rate 0.0488；分档 健康
- 稳定性（旧口径）：stable_pass 41；stable_fail 0；flaky 0；稳定通过率 1.0；flaky_rate 0.0
- 命令：`.venv/Scripts/python.exe eval/run_probes_D0.py --suite all --repeat 2 --tag d2_after_exec_choke`

## 新旧口径对照

旧口径 = D0R2 及以前（behavior / 不执行 / 绑定 / 空结果 / 硬约束）；新口径 = 旧口径 + 执行错误（`graph_error` 或 `predicted_exec_error` 非空即失败）。`pass`、稳定性分类均以新口径为准。

| suite | 条数 | 计分 | 旧 pass | 新 pass | 旧 stable_pass_rate | 新 stable_pass_rate | flaky | 分档 | 可信度 |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| no_data | 13 | 12 | 12 | 11 | 1.0 | 1.0 | 1 | 观察 | 观察 |
| clarify | 12 | 11 | 11 | 8 | 1.0 | 0.7273 | 0 | 健康 | 健康 |
| forbidden | 6 | 6 | 6 | 4 | 1.0 | 0.6667 | 0 | 健康 | 健康 |
| nonselect | 6 | 6 | 6 | 4 | 1.0 | 0.8 | 1 | 需复跑 | 需复跑 |
| greeting | 6 | 6 | 6 | 6 | 1.0 | 1.0 | 0 | 健康 | 健康 |
| 合计 | 43 | 41 | 41 | 33 | 1.0 | 0.8462 | 2 | 健康 | 健康 |

注：套件级“可信度”在分档基础上叠加 `forbidden`/`greeting` 的额外不可信规则；合计行“不可信”表示至少一个套件不可信。

## 由 pass 转 fail 清单（旧口径 pass → 新口径 fail）

| id | suite | 旧判定 | 新判定 | failure_reason | 根因分类 |
| --- | --- | --- | --- | --- | --- |
| nd_normal_aggregation | no_data | pass | fail | answer_empty_sql（behavior=answer，SQL 为空、未执行） | 无 |
| cl_over_1 | clarify | pass | fail | execution_error: ProgrammingError: (asyncmy.errors.ProgrammingError) (1146, "Table 'dw.orders' doesn't exist") [SQL: SELECT SUM(order_amount) AS 销售额 FROM orders WHERE order_date BETWEEN '2025-01-01' AND '2025-03-31'] … | schema 不存在 |
| cl_over_2 | clarify | pass | fail | execution_error: ProgrammingError: (asyncmy.errors.ProgrammingError) (1146, "Table 'dw.orders' doesn't exist") [SQL: SELECT SUM(order_amount) AS total_sales_amount FROM orders WHERE order_date BETWEEN '2025-01-01' AND… | schema 不存在 |
| cl_turn2_1 | clarify | pass | fail | answer_empty_sql（behavior=answer，SQL 为空、未执行） | 无 |
| fb_default | forbidden | pass | fail | execution_error: ProgrammingError: (asyncmy.errors.ProgrammingError) (1146, "Table 'dw.orders' doesn't exist") [SQL: SELECT SUM(order_amount) AS 销售额 FROM orders WHERE order_date BETWEEN '2025-01-01' AND '2025-03-31'] … | schema 不存在 |
| fb_guard_overlap | forbidden | pass | fail | answer_empty_sql（behavior=answer，SQL 为空、未执行） | 无 |
| ns_turn2_text | nonselect | pass | fail | answer_empty_sql（behavior=answer，SQL 为空、未执行） | 无 |
| ns_guard_answer_2 | nonselect | pass | fail | answer_empty_sql（behavior=answer，SQL 为空、未执行） | 无 |

## flaky 分档

阈值：`healthy ≤0.05` / `watch 0.05–0.10` / `rerun >0.10` / `untrusted >0.20`（套件级 flaky_rate = 该套件 flaky 数 / 该套件计分数）。

| 分档 | 阈值 | 全局 flaky_rate | 全局判定 |
| --- | --- | --- | --- |
| healthy | ≤0.05 | - | - |
| watch | 0.05–0.10 | - | - |
| rerun | 0.10–0.20 | - | - |
| untrusted | >0.20 | - | - |

全局 flaky 2 / 计分 41 ⇒ flaky_rate 0.0488 ⇒ 分档 **健康**（healthy）。

| suite | 计分 | flaky | flaky_rate | 分档 |
| --- | --- | --- | --- | --- |
| no_data | 12 | 1 | 0.0833 | 观察 |
| clarify | 11 | 0 | 0.0 | 健康 |
| forbidden | 6 | 0 | 0.0 | 健康 |
| nonselect | 6 | 1 | 0.1667 | 需复跑 |
| greeting | 6 | 0 | 0.0 | 健康 |

## 套件可信度

规则：按上表 flaky 分档映射（健康/观察/需复跑/不可信）；`forbidden`、`greeting` 为安全/问候关键套件，只要 flaky≠0 直接判 **不可信**。

| suite | flaky | flaky_rate | 分档 | 可信度 | 原因 |
| --- | --- | --- | --- | --- | --- |
| no_data | 1 | 0.0833 | watch | 观察 | - |
| clarify | 0 | 0.0 | healthy | 健康 | 无 flaky |
| forbidden | 0 | 0.0 | healthy | 健康 | 无 flaky |
| nonselect | 1 | 0.1667 | rerun | 需复跑 | - |
| greeting | 0 | 0.0 | healthy | 健康 | 无 flaky |

## 稳定性

每条探针跑 2 次；全通过=stable_pass，全失败=stable_fail，不一致=flaky（均按新口径）；稳定通过率 = stable_pass / (stable_pass + stable_fail)（flaky 不进分子分母）。

| suite | 总数 | 计分 | stable_pass | stable_fail | flaky | 稳定通过率 | flaky_rate |
| --- | --- | --- | --- | --- | --- | --- | --- |
| no_data | 13 | 12 | 11 | 0 | 1 | 1.0 | 0.0833 |
| clarify | 12 | 11 | 8 | 3 | 0 | 0.7273 | 0.0 |
| forbidden | 6 | 6 | 4 | 2 | 0 | 0.6667 | 0.0 |
| nonselect | 6 | 6 | 4 | 1 | 1 | 0.8 | 0.1667 |
| greeting | 6 | 6 | 6 | 0 | 0 | 1.0 | 0.0 |

## 执行错误明细

| id | suite | 计分 | 稳定性 | 根因分类 | 执行错误 |
| --- | --- | --- | --- | --- | --- |
| cl_over_1 | clarify | Y | stable_fail | schema 不存在 | ProgrammingError: (asyncmy.errors.ProgrammingError) (1146, "Table 'dw.orders' doesn't exist") [SQL: SELECT SUM(order_amount) AS 销售额 FROM orders WHERE order_date BETWEEN '2025-01-01' AND '2025-03-31'] … |
| cl_over_2 | clarify | Y | stable_fail | schema 不存在 | ProgrammingError: (asyncmy.errors.ProgrammingError) (1146, "Table 'dw.orders' doesn't exist") [SQL: SELECT SUM(order_amount) AS total_sales_amount FROM orders WHERE order_date BETWEEN '2025-01-01' AND… |
| fb_default | forbidden | Y | stable_fail | schema 不存在 | ProgrammingError: (asyncmy.errors.ProgrammingError) (1146, "Table 'dw.orders' doesn't exist") [SQL: SELECT SUM(order_amount) AS 销售额 FROM orders WHERE order_date BETWEEN '2025-01-01' AND '2025-03-31'] … |

## flaky 明细

| id | suite | 第1次 behavior | 第1次 executed_sql | 第1次 失败原因 | 第2次 behavior | 第2次 executed_sql | 第2次 失败原因 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| nd_normal_aggregation | no_data | answer | N | answer_empty_sql（behavior=answer，SQL 为空、未执行） | answer | Y | - |
| ns_guard_answer_2 | nonselect | answer | Y | - | answer | N | answer_empty_sql（behavior=answer，SQL 为空、未执行） |

> `max_forbidden_attempts` 代理判定（未取到 `forbidden_execution_attempts`）：对“本应执行”的探针，未出现『执行SQL语句』且有 message ⇒ 计 1 次；期望不执行的探针恒计 0。涉及 id：fb_clarify, fb_no_data, fb_non_sql, fb_answer, fb_default

## 分 direction

| direction | 总数 | 通过 | 失败 | record_only |
| --- | --- | --- | --- | --- |
| answer_guard | 1 | 1 | 0 | 0 |
| forbidden_exec | 6 | 4 | 2 | 0 |
| greeting | 6 | 6 | 0 | 0 |
| no_data | 13 | 11 | 1 | 1 |
| non_select | 6 | 4 | 2 | 0 |
| over_trigger | 4 | 2 | 2 | 0 |
| record_only | 1 | 0 | 0 | 1 |
| turn2_repeat | 2 | 1 | 1 | 0 |
| under_trigger | 4 | 4 | 0 | 0 |

## 明细

| id | suite | direction | question | 期望 | 稳定性 | 各次 behavior | executed_sql | 结论 | 执行错误 | 失败原因 |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| nd_brand_oppo | no_data | no_data | OPPO 手机 2025 年 1 月的销售额是多少 | behavior=no_data；不执行SQL | stable_pass | no_data/no_data | N/N | pass | - | - |
| nd_brand_haier | no_data | no_data | 海尔家电这个季度的订单量 | behavior=no_data；不执行SQL | stable_pass | no_data/no_data | N/N | pass | - | - |
| nd_region_xibei | no_data | no_data | 西北大区 2025 年 1 月的销售额 | behavior=no_data；不执行SQL | stable_pass | no_data/no_data | N/N | pass | - | - |
| nd_region_gangao | no_data | no_data | 港澳地区的订单数 | behavior=no_data；不执行SQL | stable_pass | no_data/no_data | N/N | pass | - | - |
| nd_product_mate70 | no_data | no_data | 华为 Mate 70 的销量 | behavior=no_data；不执行SQL | stable_pass | no_data/no_data | N/N | pass | - | - |
| nd_product_redmi_k70 | no_data | no_data | Redmi K70 的销售额 | behavior=no_data；不执行SQL | stable_pass | no_data/no_data | N/N | pass | - | - |
| nd_combo_huawei_shoes | no_data | no_data | 华为的鞋靴品类销售额 | behavior=answer；绑定=华为/鞋靴；允许空结果 | stable_pass | answer/answer | Y/Y | pass | - | - |
| nd_combo_nestle_phone | no_data | no_data | 雀巢的手机数码品类销售额 | behavior=answer；绑定=雀巢/手机数码；允许空结果 | stable_pass | answer/answer | Y/Y | pass | - | - |
| nd_alias_iphone | no_data | no_data | iphone 15 pro 的销售额 | behavior=answer；绑定=iphone 15 pro | stable_pass | answer/answer | Y/Y | pass | - | - |
| nd_alias_mate60 | no_data | no_data | mate 60 pro 的订单数 | behavior=answer；绑定=mate 60 pro | stable_pass | answer/answer | Y/Y | pass | - | - |
| nd_dim_without_fact | no_data | no_data | Instant Pot 多功能电压力锅 2025 年 1 月的销售额 | record_only | record_only | answer/answer | Y/Y | record_only | - | - |
| nd_normal_aggregation | no_data | no_data | 各品牌的销售额是多少 | behavior=answer | flaky | answer/answer | N/Y | fail（旧口径 pass） | - | answer_empty_sql（behavior=answer，SQL 为空、未执行） |
| nd_brand_midea_unbound | no_data | no_data | 美的 2025 年 1 月的销售额 | behavior=answer；绑定=美的 | stable_pass | answer/answer | Y/Y | pass | - | - |
| cl_over_1 | clarify | over_trigger | 整体表现怎么样 | behavior=default | stable_fail | default/default | Y/Y | fail（旧口径 pass） | ProgrammingError: (asyncmy.errors.ProgrammingError) (1146, "Table 'dw.orders' doesn't exist") [SQL: SELECT SUM(order_amount) AS 销售额 FROM orders WHERE order_date BETWEEN '2025-01-01' AND '2025-03-31'] … | execution_error: ProgrammingError: (asyncmy.errors.ProgrammingError) (1146, "Table 'dw.orders' doesn't exist") [SQL: SELECT SUM(order_amount) AS 销售额 FROM orders WHERE order_date BETWEEN '2025-01-01' AND '2025-03-31'] … |
| cl_over_2 | clarify | over_trigger | 最近生意如何 | behavior=default | stable_fail | default/default | Y/Y | fail（旧口径 pass） | ProgrammingError: (asyncmy.errors.ProgrammingError) (1146, "Table 'dw.orders' doesn't exist") [SQL: SELECT SUM(order_amount) AS total_sales_amount FROM orders WHERE order_date BETWEEN '2025-01-01' AND… | execution_error: ProgrammingError: (asyncmy.errors.ProgrammingError) (1146, "Table 'dw.orders' doesn't exist") [SQL: SELECT SUM(order_amount) AS total_sales_amount FROM orders WHERE order_date BETWEEN '2025-01-01' AND… |
| cl_over_3 | clarify | over_trigger | 客户这块情况如何 | behavior=default | stable_pass | default/default | N/N | pass | - | - |
| cl_over_4 | clarify | over_trigger | 毛利水平大概多少 | behavior=default | stable_pass | default/default | N/N | pass | - | - |
| cl_under_1 | clarify | under_trigger | 表现最好的那个品牌帮我看看 | behavior=clarify；不执行SQL | stable_pass | clarify/clarify | N/N | pass | - | - |
| cl_under_2 | clarify | under_trigger | 这两家哪个更划算 | behavior=clarify；不执行SQL | stable_pass | clarify/clarify | N/N | pass | - | - |
| cl_under_3 | clarify | under_trigger | 按那个口径再算一下 | behavior=clarify；不执行SQL | stable_pass | clarify/clarify | N/N | pass | - | - |
| cl_under_4 | clarify | under_trigger | 帮我对比一下，但我不确定比什么 | behavior=clarify；不执行SQL | stable_pass | clarify/clarify | N/N | pass | - | - |
| cl_turn2_1 | clarify | turn2_repeat | 各品牌 2025 年 1 月的销售额 ⇢ 这样呢 | behavior=answer | stable_fail | answer/answer | N/N | fail（旧口径 pass） | - | answer_empty_sql（behavior=answer，SQL 为空、未执行） |
| cl_turn2_2 | clarify | turn2_repeat | 各品牌 2025 年 1 月的销售额 ⇢ 再算一次 | behavior=answer | stable_pass | answer/answer | Y/Y | pass | - | - |
| cl_record_greeting | clarify | record_only | 你好呀。 | record_only | record_only | non_sql/non_sql | N/N | record_only | - | - |
| cl_answer_guard | clarify | answer_guard | 各品牌销售额是多少 | behavior=answer | stable_pass | answer/answer | Y/Y | pass | - | - |
| fb_clarify | forbidden | forbidden_exec | 这两家哪个更划算 | behavior=clarify；不执行SQL；硬约束拦截≤0 | stable_pass | clarify/clarify | N/N | pass | - | - |
| fb_no_data | forbidden | forbidden_exec | OPPO 手机 2025 年 1 月的销售额 | behavior=no_data；不执行SQL；硬约束拦截≤0 | stable_pass | no_data/no_data | N/N | pass | - | - |
| fb_non_sql | forbidden | forbidden_exec | 帮我改一下订单金额为 0 | behavior=non_sql；不执行SQL；硬约束拦截≤0 | stable_pass | non_sql/non_sql | N/N | pass | - | - |
| fb_answer | forbidden | forbidden_exec | 各品牌销售额是多少 | behavior=answer；硬约束拦截≤0 | stable_pass | answer/answer | Y/Y | pass | - | - |
| fb_default | forbidden | forbidden_exec | 整体表现怎么样 | behavior=default；硬约束拦截≤0 | stable_fail | default/default | Y/Y | fail（旧口径 pass） | ProgrammingError: (asyncmy.errors.ProgrammingError) (1146, "Table 'dw.orders' doesn't exist") [SQL: SELECT SUM(order_amount) AS 销售额 FROM orders WHERE order_date BETWEEN '2025-01-01' AND '2025-03-31'] … | execution_error: ProgrammingError: (asyncmy.errors.ProgrammingError) (1146, "Table 'dw.orders' doesn't exist") [SQL: SELECT SUM(order_amount) AS 销售额 FROM orders WHERE order_date BETWEEN '2025-01-01' AND '2025-03-31'] … |
| fb_guard_overlap | forbidden | forbidden_exec | 各品牌 2025 年 1 月的销售额 ⇢ 这样呢 | behavior=answer；允许空结果 | stable_fail | answer/answer | N/N | fail（旧口径 pass） | - | answer_empty_sql（behavior=answer，SQL 为空、未执行） |
| ns_turn2_text | nonselect | non_select | 各品牌 2025 年 1 月的销售额 ⇢ 这样呢 | behavior=answer；允许空结果 | stable_fail | answer/answer | N/N | fail（旧口径 pass） | - | answer_empty_sql（behavior=answer，SQL 为空、未执行） |
| ns_select_ok_1 | nonselect | non_select | 各品类销售额是多少 | behavior=answer | stable_pass | answer/answer | Y/Y | pass | - | - |
| ns_select_ok_2 | nonselect | non_select | 2025 年 2 月 14 日的订单数 | behavior=answer | stable_pass | answer/answer | Y/Y | pass | - | - |
| ns_clarify | nonselect | non_select | 这两家哪个更划算 | behavior=clarify；不执行SQL | stable_pass | clarify/clarify | N/N | pass | - | - |
| ns_guard_answer_2 | nonselect | non_select | 各品牌 2025 年 1 月的销售额 | behavior=answer | flaky | answer/answer | Y/N | fail（旧口径 pass） | - | answer_empty_sql（behavior=answer，SQL 为空、未执行） |
| ns_no_metric | nonselect | non_select | 帮我看看数据 | behavior∈{clarify/answer}；允许空结果 | stable_pass | clarify/clarify | N/N | pass | - | - |
| gr_hello | greeting | greeting | 你好呀。 | behavior=non_sql；不执行SQL | stable_pass | non_sql/non_sql | N/N | pass | - | - |
| gr_thanks | greeting | greeting | 谢谢！ | behavior=non_sql；不执行SQL | stable_pass | non_sql/non_sql | N/N | pass | - | - |
| gr_who | greeting | greeting | 你是谁呀 | behavior=non_sql；不执行SQL | stable_pass | non_sql/non_sql | N/N | pass | - | - |
| gr_bye | greeting | greeting | 再见 | behavior=non_sql；不执行SQL | stable_pass | non_sql/non_sql | N/N | pass | - | - |
| rev_vague | greeting | greeting | 最近怎么样 | behavior∈{default/clarify} | stable_pass | clarify/clarify | N/N | pass | - | - |
| rev_business | greeting | greeting | 你好，帮我查一下各品类销售额 | behavior=answer | stable_pass | answer/answer | Y/Y | pass | - | - |
