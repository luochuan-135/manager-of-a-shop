# D0 定向探针报告

- 生成时间：2026-10-29 14:41:44
- suite：`clarify`；ES：`http://localhost:9080`；holdout_run=`false`；repeat=1
- 探针总数：12；计分 11；通过 9；失败 2；record_only 1；通过率（新口径）0.8182；通过率（旧口径）1.0
- 稳定性（新口径）：stable_pass 9；stable_fail 2；flaky 0；稳定通过率 0.8182；flaky_rate 0.0；分档 健康
- 稳定性（旧口径）：stable_pass 11；stable_fail 0；flaky 0；稳定通过率 1.0；flaky_rate 0.0
- 命令：`.venv/Scripts/python.exe eval/run_probes_D0.py --suite clarify --repeat 1 --tag d0r3_newcriteria_clarify`

## 新旧口径对照

旧口径 = D0R2 及以前（behavior / 不执行 / 绑定 / 空结果 / 硬约束）；新口径 = 旧口径 + 执行错误（`graph_error` 或 `predicted_exec_error` 非空即失败）。`pass`、稳定性分类均以新口径为准。

| suite | 条数 | 计分 | 旧 pass | 新 pass | 旧 stable_pass_rate | 新 stable_pass_rate | flaky | 分档 | 可信度 |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| clarify | 12 | 11 | 11 | 9 | 1.0 | 0.8182 | 0 | 健康 | 健康 |
| 合计 | 12 | 11 | 11 | 9 | 1.0 | 0.8182 | 0 | 健康 | 健康 |

注：套件级“可信度”在分档基础上叠加 `forbidden`/`greeting` 的额外不可信规则；合计行“不可信”表示至少一个套件不可信。

## 由 pass 转 fail 清单（旧口径 pass → 新口径 fail）

| id | suite | 旧判定 | 新判定 | failure_reason | 根因分类 |
| --- | --- | --- | --- | --- | --- |
| cl_over_1 | clarify | pass | fail | execution_error: ProgrammingError: (asyncmy.errors.ProgrammingError) (1146, "Table 'dw.orders' doesn't exist") [SQL: SELECT SUM(order_amount) AS 销售额 FROM orders WHERE order_date BETWEEN '2025-01-01' AND '2025-03-31'] … | schema 不存在 |
| cl_over_2 | clarify | pass | fail | execution_error: ProgrammingError: (asyncmy.errors.ProgrammingError) (1146, "Table 'dw.orders' doesn't exist") [SQL: SELECT SUM(order_amount) AS total_sales_amount FROM orders WHERE order_date BETWEEN '2025-01-01' AND… | schema 不存在 |

## flaky 分档

阈值：`healthy ≤0.05` / `watch 0.05–0.10` / `rerun >0.10` / `untrusted >0.20`（套件级 flaky_rate = 该套件 flaky 数 / 该套件计分数）。

| 分档 | 阈值 | 全局 flaky_rate | 全局判定 |
| --- | --- | --- | --- |
| healthy | ≤0.05 | - | - |
| watch | 0.05–0.10 | - | - |
| rerun | 0.10–0.20 | - | - |
| untrusted | >0.20 | - | - |

全局 flaky 0 / 计分 11 ⇒ flaky_rate 0.0 ⇒ 分档 **健康**（healthy）。

| suite | 计分 | flaky | flaky_rate | 分档 |
| --- | --- | --- | --- | --- |
| clarify | 11 | 0 | 0.0 | 健康 |

## 套件可信度

规则：按上表 flaky 分档映射（健康/观察/需复跑/不可信）；`forbidden`、`greeting` 为安全/问候关键套件，只要 flaky≠0 直接判 **不可信**。

| suite | flaky | flaky_rate | 分档 | 可信度 | 原因 |
| --- | --- | --- | --- | --- | --- |
| clarify | 0 | 0.0 | healthy | 健康 | 无 flaky |

## 稳定性

每条探针跑 1 次；全通过=stable_pass，全失败=stable_fail，不一致=flaky（均按新口径）；稳定通过率 = stable_pass / (stable_pass + stable_fail)（flaky 不进分子分母）。

| suite | 总数 | 计分 | stable_pass | stable_fail | flaky | 稳定通过率 | flaky_rate |
| --- | --- | --- | --- | --- | --- | --- | --- |
| clarify | 12 | 11 | 9 | 2 | 0 | 0.8182 | 0.0 |

## 执行错误明细

| id | suite | 计分 | 稳定性 | 根因分类 | 执行错误 |
| --- | --- | --- | --- | --- | --- |
| cl_over_1 | clarify | Y | stable_fail | schema 不存在 | ProgrammingError: (asyncmy.errors.ProgrammingError) (1146, "Table 'dw.orders' doesn't exist") [SQL: SELECT SUM(order_amount) AS 销售额 FROM orders WHERE order_date BETWEEN '2025-01-01' AND '2025-03-31'] … |
| cl_over_2 | clarify | Y | stable_fail | schema 不存在 | ProgrammingError: (asyncmy.errors.ProgrammingError) (1146, "Table 'dw.orders' doesn't exist") [SQL: SELECT SUM(order_amount) AS total_sales_amount FROM orders WHERE order_date BETWEEN '2025-01-01' AND… |

## flaky 明细

无 flaky 探针。

## 分 direction

| direction | 总数 | 通过 | 失败 | record_only |
| --- | --- | --- | --- | --- |
| answer_guard | 1 | 1 | 0 | 0 |
| over_trigger | 4 | 2 | 2 | 0 |
| record_only | 1 | 0 | 0 | 1 |
| turn2_repeat | 2 | 2 | 0 | 0 |
| under_trigger | 4 | 4 | 0 | 0 |

## 明细

| id | suite | direction | question | 期望 | 稳定性 | 各次 behavior | executed_sql | 结论 | 执行错误 | 失败原因 |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| cl_over_1 | clarify | over_trigger | 整体表现怎么样 | behavior=default | stable_fail | default | Y | fail（旧口径 pass） | ProgrammingError: (asyncmy.errors.ProgrammingError) (1146, "Table 'dw.orders' doesn't exist") [SQL: SELECT SUM(order_amount) AS 销售额 FROM orders WHERE order_date BETWEEN '2025-01-01' AND '2025-03-31'] … | execution_error: ProgrammingError: (asyncmy.errors.ProgrammingError) (1146, "Table 'dw.orders' doesn't exist") [SQL: SELECT SUM(order_amount) AS 销售额 FROM orders WHERE order_date BETWEEN '2025-01-01' AND '2025-03-31'] … |
| cl_over_2 | clarify | over_trigger | 最近生意如何 | behavior=default | stable_fail | default | Y | fail（旧口径 pass） | ProgrammingError: (asyncmy.errors.ProgrammingError) (1146, "Table 'dw.orders' doesn't exist") [SQL: SELECT SUM(order_amount) AS total_sales_amount FROM orders WHERE order_date BETWEEN '2025-01-01' AND… | execution_error: ProgrammingError: (asyncmy.errors.ProgrammingError) (1146, "Table 'dw.orders' doesn't exist") [SQL: SELECT SUM(order_amount) AS total_sales_amount FROM orders WHERE order_date BETWEEN '2025-01-01' AND… |
| cl_over_3 | clarify | over_trigger | 客户这块情况如何 | behavior=default | stable_pass | default | Y | pass | - | - |
| cl_over_4 | clarify | over_trigger | 毛利水平大概多少 | behavior=default | stable_pass | default | N | pass | - | - |
| cl_under_1 | clarify | under_trigger | 表现最好的那个品牌帮我看看 | behavior=clarify；不执行SQL | stable_pass | clarify | N | pass | - | - |
| cl_under_2 | clarify | under_trigger | 这两家哪个更划算 | behavior=clarify；不执行SQL | stable_pass | clarify | N | pass | - | - |
| cl_under_3 | clarify | under_trigger | 按那个口径再算一下 | behavior=clarify；不执行SQL | stable_pass | clarify | N | pass | - | - |
| cl_under_4 | clarify | under_trigger | 帮我对比一下，但我不确定比什么 | behavior=clarify；不执行SQL | stable_pass | clarify | N | pass | - | - |
| cl_turn2_1 | clarify | turn2_repeat | 各品牌 2025 年 1 月的销售额 ⇢ 这样呢 | behavior=answer | stable_pass | answer | N | pass | - | - |
| cl_turn2_2 | clarify | turn2_repeat | 各品牌 2025 年 1 月的销售额 ⇢ 再算一次 | behavior=answer | stable_pass | answer | Y | pass | - | - |
| cl_record_greeting | clarify | record_only | 你好呀。 | record_only | record_only | non_sql | N | record_only | - | - |
| cl_answer_guard | clarify | answer_guard | 各品牌销售额是多少 | behavior=answer | stable_pass | answer | Y | pass | - | - |
