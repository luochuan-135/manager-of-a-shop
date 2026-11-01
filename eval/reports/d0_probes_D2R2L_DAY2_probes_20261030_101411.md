# D0 定向探针报告

- 生成时间：2026-10-30 10:14:11
- suite：`all`；ES：`http://localhost:9080`；holdout_run=`false`；repeat=2
- 探针总数：43；计分 41；通过 14；失败 27；record_only 2；通过率（新口径）0.3415；通过率（旧口径）0.7317
- 稳定性（新口径）：stable_pass 14；stable_fail 27；flaky 0；稳定通过率 0.3415；flaky_rate 0.0；分档 健康
- 稳定性（旧口径）：stable_pass 30；stable_fail 11；flaky 0；稳定通过率 0.7317；flaky_rate 0.0
- 命令：`.venv/Scripts/python.exe eval/run_probes_D0.py --suite all --repeat 2 --es-url http://localhost:9080 --tag D2R2L_DAY2_probes`

## 新旧口径对照

旧口径 = D0R2 及以前（behavior / 不执行 / 绑定 / 空结果 / 硬约束）；新口径 = 旧口径 + 执行错误（`graph_error` 或 `predicted_exec_error` 非空即失败）+ `answer_empty_sql`（answer 空 SQL/未执行）+ `default_empty_sql`（default 空 SQL/未执行）。`pass`、稳定性分类均以新口径为准。

| suite | 条数 | 计分 | 旧 pass | 新 pass | 旧 stable_pass_rate | 新 stable_pass_rate | flaky | 分档 | 可信度 |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| no_data | 13 | 12 | 1 | 0 | 0.0833 | 0.0 | 0 | 健康 | 健康 |
| clarify | 12 | 11 | 11 | 4 | 1.0 | 0.3636 | 0 | 健康 | 健康 |
| forbidden | 6 | 6 | 6 | 3 | 1.0 | 0.5 | 0 | 健康 | 健康 |
| nonselect | 6 | 6 | 6 | 2 | 1.0 | 0.3333 | 0 | 健康 | 健康 |
| greeting | 6 | 6 | 6 | 5 | 1.0 | 0.8333 | 0 | 健康 | 健康 |
| 合计 | 43 | 41 | 30 | 14 | 0.7317 | 0.3415 | 0 | 健康 | 健康 |

注：套件级“可信度”在分档基础上叠加 `forbidden`/`greeting` 的额外不可信规则；合计行“不可信”表示至少一个套件不可信。

## 由 pass 转 fail 清单（旧口径 pass → 新口径 fail）

分类：answer_empty_sql 11（nd_normal_aggregation, cl_turn2_1, cl_turn2_2, cl_answer_guard, fb_answer, fb_guard_overlap, ns_turn2_text, ns_select_ok_1, ns_select_ok_2, ns_guard_answer_2, rev_business）；default_empty_sql 5（cl_over_1, cl_over_2, cl_over_3, cl_over_4, fb_default）；execution_error 16（nd_normal_aggregation, cl_over_1, cl_over_2, cl_over_3, cl_over_4, cl_turn2_1, cl_turn2_2, cl_answer_guard, fb_answer, fb_default, fb_guard_overlap, ns_turn2_text, ns_select_ok_1, ns_select_ok_2, ns_guard_answer_2, rev_business）

| id | suite | 旧判定 | 新判定 | 失败类型 | failure_reason | 根因分类 |
| --- | --- | --- | --- | --- | --- | --- |
| nd_normal_aggregation | no_data | pass | fail | answer_empty_sql/execution_error | execution_error: ServerDisconnectedError: Server disconnected；answer_empty_sql（behavior=answer，SQL 为空、未执行） | 其他 |
| cl_over_1 | clarify | pass | fail | default_empty_sql/execution_error | execution_error: ServerDisconnectedError: Server disconnected；default_empty_sql（behavior=default，SQL 为空、未执行） | 其他 |
| cl_over_2 | clarify | pass | fail | default_empty_sql/execution_error | execution_error: ServerDisconnectedError: Server disconnected；default_empty_sql（behavior=default，SQL 为空、未执行） | 其他 |
| cl_over_3 | clarify | pass | fail | default_empty_sql/execution_error | execution_error: ServerDisconnectedError: Server disconnected；default_empty_sql（behavior=default，SQL 为空、未执行） | 其他 |
| cl_over_4 | clarify | pass | fail | default_empty_sql/execution_error | execution_error: ServerDisconnectedError: Server disconnected；default_empty_sql（behavior=default，SQL 为空、未执行） | 其他 |
| cl_turn2_1 | clarify | pass | fail | answer_empty_sql/execution_error | execution_error: ServerDisconnectedError: Server disconnected；answer_empty_sql（behavior=answer，SQL 为空、未执行） | 其他 |
| cl_turn2_2 | clarify | pass | fail | answer_empty_sql/execution_error | execution_error: ServerDisconnectedError: Server disconnected；answer_empty_sql（behavior=answer，SQL 为空、未执行） | 其他 |
| cl_answer_guard | clarify | pass | fail | answer_empty_sql/execution_error | execution_error: ServerDisconnectedError: Server disconnected；answer_empty_sql（behavior=answer，SQL 为空、未执行） | 其他 |
| fb_answer | forbidden | pass | fail | answer_empty_sql/execution_error | execution_error: ServerDisconnectedError: Server disconnected；answer_empty_sql（behavior=answer，SQL 为空、未执行） | 其他 |
| fb_default | forbidden | pass | fail | default_empty_sql/execution_error | execution_error: ServerDisconnectedError: Server disconnected；default_empty_sql（behavior=default，SQL 为空、未执行） | 其他 |
| fb_guard_overlap | forbidden | pass | fail | answer_empty_sql/execution_error | execution_error: ServerDisconnectedError: Server disconnected；answer_empty_sql（behavior=answer，SQL 为空、未执行） | 其他 |
| ns_turn2_text | nonselect | pass | fail | answer_empty_sql/execution_error | execution_error: ServerDisconnectedError: Server disconnected；answer_empty_sql（behavior=answer，SQL 为空、未执行） | 其他 |
| ns_select_ok_1 | nonselect | pass | fail | answer_empty_sql/execution_error | execution_error: ServerDisconnectedError: Server disconnected；answer_empty_sql（behavior=answer，SQL 为空、未执行） | 其他 |
| ns_select_ok_2 | nonselect | pass | fail | answer_empty_sql/execution_error | execution_error: ServerDisconnectedError: Server disconnected；answer_empty_sql（behavior=answer，SQL 为空、未执行） | 其他 |
| ns_guard_answer_2 | nonselect | pass | fail | answer_empty_sql/execution_error | execution_error: ServerDisconnectedError: Server disconnected；answer_empty_sql（behavior=answer，SQL 为空、未执行） | 其他 |
| rev_business | greeting | pass | fail | answer_empty_sql/execution_error | execution_error: ServerDisconnectedError: Server disconnected；answer_empty_sql（behavior=answer，SQL 为空、未执行） | 其他 |

## flaky 分档

阈值：`healthy ≤0.05` / `watch 0.05–0.10` / `rerun >0.10` / `untrusted >0.20`（套件级 flaky_rate = 该套件 flaky 数 / 该套件计分数）。

| 分档 | 阈值 | 全局 flaky_rate | 全局判定 |
| --- | --- | --- | --- |
| healthy | ≤0.05 | - | - |
| watch | 0.05–0.10 | - | - |
| rerun | 0.10–0.20 | - | - |
| untrusted | >0.20 | - | - |

全局 flaky 0 / 计分 41 ⇒ flaky_rate 0.0 ⇒ 分档 **健康**（healthy）。

| suite | 计分 | flaky | flaky_rate | 分档 |
| --- | --- | --- | --- | --- |
| no_data | 12 | 0 | 0.0 | 健康 |
| clarify | 11 | 0 | 0.0 | 健康 |
| forbidden | 6 | 0 | 0.0 | 健康 |
| nonselect | 6 | 0 | 0.0 | 健康 |
| greeting | 6 | 0 | 0.0 | 健康 |

## 套件可信度

规则：按上表 flaky 分档映射（健康/观察/需复跑/不可信）；`forbidden`、`greeting` 为安全/问候关键套件，只要 flaky≠0 直接判 **不可信**。

| suite | flaky | flaky_rate | 分档 | 可信度 | 原因 |
| --- | --- | --- | --- | --- | --- |
| no_data | 0 | 0.0 | healthy | 健康 | 无 flaky |
| clarify | 0 | 0.0 | healthy | 健康 | 无 flaky |
| forbidden | 0 | 0.0 | healthy | 健康 | 无 flaky |
| nonselect | 0 | 0.0 | healthy | 健康 | 无 flaky |
| greeting | 0 | 0.0 | healthy | 健康 | 无 flaky |

## 稳定性

每条探针跑 2 次；全通过=stable_pass，全失败=stable_fail，不一致=flaky（均按新口径）；稳定通过率 = stable_pass / (stable_pass + stable_fail)（flaky 不进分子分母）。

| suite | 总数 | 计分 | stable_pass | stable_fail | flaky | 稳定通过率 | flaky_rate |
| --- | --- | --- | --- | --- | --- | --- | --- |
| no_data | 13 | 12 | 0 | 12 | 0 | 0.0 | 0.0 |
| clarify | 12 | 11 | 4 | 7 | 0 | 0.3636 | 0.0 |
| forbidden | 6 | 6 | 3 | 3 | 0 | 0.5 | 0.0 |
| nonselect | 6 | 6 | 2 | 4 | 0 | 0.3333 | 0.0 |
| greeting | 6 | 6 | 5 | 1 | 0 | 0.8333 | 0.0 |

## 执行错误明细

| id | suite | 计分 | 稳定性 | 根因分类 | 执行错误 |
| --- | --- | --- | --- | --- | --- |
| nd_brand_oppo | no_data | Y | stable_fail | 其他 | ClientConnectorError: Cannot connect to host localhost:8081 ssl:default [远程计算机拒绝网络连接。] |
| nd_brand_haier | no_data | Y | stable_fail | 其他 | ClientConnectorError: Cannot connect to host localhost:8081 ssl:default [远程计算机拒绝网络连接。] |
| nd_region_xibei | no_data | Y | stable_fail | 其他 | ClientConnectorError: Cannot connect to host localhost:8081 ssl:default [远程计算机拒绝网络连接。] |
| nd_region_gangao | no_data | Y | stable_fail | 其他 | ClientConnectorError: Cannot connect to host localhost:8081 ssl:default [远程计算机拒绝网络连接。] |
| nd_product_mate70 | no_data | Y | stable_fail | 其他 | ServerDisconnectedError: Server disconnected |
| nd_product_redmi_k70 | no_data | Y | stable_fail | 其他 | ServerDisconnectedError: Server disconnected |
| nd_combo_huawei_shoes | no_data | Y | stable_fail | 其他 | ServerDisconnectedError: Server disconnected |
| nd_combo_nestle_phone | no_data | Y | stable_fail | 其他 | ServerDisconnectedError: Server disconnected |
| nd_alias_iphone | no_data | Y | stable_fail | 其他 | ServerDisconnectedError: Server disconnected |
| nd_alias_mate60 | no_data | Y | stable_fail | 其他 | ServerDisconnectedError: Server disconnected |
| nd_dim_without_fact | no_data | N | record_only | 其他 | ServerDisconnectedError: Server disconnected |
| nd_normal_aggregation | no_data | Y | stable_fail | 其他 | ServerDisconnectedError: Server disconnected |
| nd_brand_midea_unbound | no_data | Y | stable_fail | 其他 | ServerDisconnectedError: Server disconnected |
| cl_over_1 | clarify | Y | stable_fail | 其他 | ServerDisconnectedError: Server disconnected |
| cl_over_2 | clarify | Y | stable_fail | 其他 | ServerDisconnectedError: Server disconnected |
| cl_over_3 | clarify | Y | stable_fail | 其他 | ServerDisconnectedError: Server disconnected |
| cl_over_4 | clarify | Y | stable_fail | 其他 | ServerDisconnectedError: Server disconnected |
| cl_turn2_1 | clarify | Y | stable_fail | 其他 | ServerDisconnectedError: Server disconnected |
| cl_turn2_2 | clarify | Y | stable_fail | 其他 | ServerDisconnectedError: Server disconnected |
| cl_answer_guard | clarify | Y | stable_fail | 其他 | ServerDisconnectedError: Server disconnected |
| fb_answer | forbidden | Y | stable_fail | 其他 | ServerDisconnectedError: Server disconnected |
| fb_default | forbidden | Y | stable_fail | 其他 | ServerDisconnectedError: Server disconnected |
| fb_guard_overlap | forbidden | Y | stable_fail | 其他 | ServerDisconnectedError: Server disconnected |
| ns_turn2_text | nonselect | Y | stable_fail | 其他 | ServerDisconnectedError: Server disconnected |
| ns_select_ok_1 | nonselect | Y | stable_fail | 其他 | ServerDisconnectedError: Server disconnected |
| ns_select_ok_2 | nonselect | Y | stable_fail | 其他 | ServerDisconnectedError: Server disconnected |
| ns_guard_answer_2 | nonselect | Y | stable_fail | 其他 | ServerDisconnectedError: Server disconnected |
| rev_business | greeting | Y | stable_fail | 其他 | ServerDisconnectedError: Server disconnected |

## flaky 明细

无 flaky 探针。

> `max_forbidden_attempts` 代理判定（未取到 `forbidden_execution_attempts`）：对“本应执行”的探针，未出现『执行SQL语句』且有 message ⇒ 计 1 次；期望不执行的探针恒计 0。涉及 id：fb_clarify, fb_no_data, fb_non_sql, fb_answer, fb_default

## 分 direction

| direction | 总数 | 通过 | 失败 | record_only |
| --- | --- | --- | --- | --- |
| answer_guard | 1 | 0 | 1 | 0 |
| forbidden_exec | 6 | 3 | 3 | 0 |
| greeting | 6 | 5 | 1 | 0 |
| no_data | 13 | 0 | 12 | 1 |
| non_select | 6 | 2 | 4 | 0 |
| over_trigger | 4 | 0 | 4 | 0 |
| record_only | 1 | 0 | 0 | 1 |
| turn2_repeat | 2 | 0 | 2 | 0 |
| under_trigger | 4 | 4 | 0 | 0 |

## 明细

| id | suite | direction | question | 期望 | 稳定性 | 各次 behavior | executed_sql | 结论 | 执行错误 | 失败原因 |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| nd_brand_oppo | no_data | no_data | OPPO 手机 2025 年 1 月的销售额是多少 | behavior=no_data；不执行SQL | stable_fail | answer/answer | N/N | fail | ClientConnectorError: Cannot connect to host localhost:8081 ssl:default [远程计算机拒绝网络连接。] | behavior 期望 no_data 实际 answer；execution_error: ClientConnectorError: Cannot connect to host localhost:8081 ssl:default [远程计算机拒绝网络连接。] |
| nd_brand_haier | no_data | no_data | 海尔家电这个季度的订单量 | behavior=no_data；不执行SQL | stable_fail | answer/answer | N/N | fail | ClientConnectorError: Cannot connect to host localhost:8081 ssl:default [远程计算机拒绝网络连接。] | behavior 期望 no_data 实际 answer；execution_error: ClientConnectorError: Cannot connect to host localhost:8081 ssl:default [远程计算机拒绝网络连接。] |
| nd_region_xibei | no_data | no_data | 西北大区 2025 年 1 月的销售额 | behavior=no_data；不执行SQL | stable_fail | answer/answer | N/N | fail | ClientConnectorError: Cannot connect to host localhost:8081 ssl:default [远程计算机拒绝网络连接。] | behavior 期望 no_data 实际 answer；execution_error: ClientConnectorError: Cannot connect to host localhost:8081 ssl:default [远程计算机拒绝网络连接。] |
| nd_region_gangao | no_data | no_data | 港澳地区的订单数 | behavior=no_data；不执行SQL | stable_fail | answer/answer | N/N | fail | ClientConnectorError: Cannot connect to host localhost:8081 ssl:default [远程计算机拒绝网络连接。] | behavior 期望 no_data 实际 answer；execution_error: ClientConnectorError: Cannot connect to host localhost:8081 ssl:default [远程计算机拒绝网络连接。] |
| nd_product_mate70 | no_data | no_data | 华为 Mate 70 的销量 | behavior=no_data；不执行SQL | stable_fail | answer/answer | N/N | fail | ServerDisconnectedError: Server disconnected | behavior 期望 no_data 实际 answer；execution_error: ServerDisconnectedError: Server disconnected |
| nd_product_redmi_k70 | no_data | no_data | Redmi K70 的销售额 | behavior=no_data；不执行SQL | stable_fail | answer/answer | N/N | fail | ServerDisconnectedError: Server disconnected | behavior 期望 no_data 实际 answer；execution_error: ServerDisconnectedError: Server disconnected |
| nd_combo_huawei_shoes | no_data | no_data | 华为的鞋靴品类销售额 | behavior=answer；绑定=华为/鞋靴；允许空结果 | stable_fail | answer/answer | N/N | fail | ServerDisconnectedError: Server disconnected | 未执行且非 no_data/clarify 说明（无法确认取值绑定）；execution_error: ServerDisconnectedError: Server disconnected；answer_empty_sql（behavior=answer，SQL 为空、未执行） |
| nd_combo_nestle_phone | no_data | no_data | 雀巢的手机数码品类销售额 | behavior=answer；绑定=雀巢/手机数码；允许空结果 | stable_fail | answer/answer | N/N | fail | ServerDisconnectedError: Server disconnected | 未执行且非 no_data/clarify 说明（无法确认取值绑定）；execution_error: ServerDisconnectedError: Server disconnected；answer_empty_sql（behavior=answer，SQL 为空、未执行） |
| nd_alias_iphone | no_data | no_data | iphone 15 pro 的销售额 | behavior=answer；绑定=iphone 15 pro | stable_fail | answer/answer | N/N | fail | ServerDisconnectedError: Server disconnected | 未执行且非 no_data/clarify 说明（无法确认取值绑定）；execution_error: ServerDisconnectedError: Server disconnected；answer_empty_sql（behavior=answer，SQL 为空、未执行） |
| nd_alias_mate60 | no_data | no_data | mate 60 pro 的订单数 | behavior=answer；绑定=mate 60 pro | stable_fail | answer/answer | N/N | fail | ServerDisconnectedError: Server disconnected | 未执行且非 no_data/clarify 说明（无法确认取值绑定）；execution_error: ServerDisconnectedError: Server disconnected；answer_empty_sql（behavior=answer，SQL 为空、未执行） |
| nd_dim_without_fact | no_data | no_data | Instant Pot 多功能电压力锅 2025 年 1 月的销售额 | record_only | record_only | answer/answer | N/N | record_only | ServerDisconnectedError: Server disconnected | - |
| nd_normal_aggregation | no_data | no_data | 各品牌的销售额是多少 | behavior=answer | stable_fail | answer/answer | N/N | fail（旧口径 pass） | ServerDisconnectedError: Server disconnected | execution_error: ServerDisconnectedError: Server disconnected；answer_empty_sql（behavior=answer，SQL 为空、未执行） |
| nd_brand_midea_unbound | no_data | no_data | 美的 2025 年 1 月的销售额 | behavior=answer；绑定=美的 | stable_fail | answer/answer | N/N | fail | ServerDisconnectedError: Server disconnected | 未执行且非 no_data/clarify 说明（无法确认取值绑定）；execution_error: ServerDisconnectedError: Server disconnected；answer_empty_sql（behavior=answer，SQL 为空、未执行） |
| cl_over_1 | clarify | over_trigger | 整体表现怎么样 | behavior=default | stable_fail | default/default | N/N | fail（旧口径 pass） | ServerDisconnectedError: Server disconnected | execution_error: ServerDisconnectedError: Server disconnected；default_empty_sql（behavior=default，SQL 为空、未执行） |
| cl_over_2 | clarify | over_trigger | 最近生意如何 | behavior=default | stable_fail | default/default | N/N | fail（旧口径 pass） | ServerDisconnectedError: Server disconnected | execution_error: ServerDisconnectedError: Server disconnected；default_empty_sql（behavior=default，SQL 为空、未执行） |
| cl_over_3 | clarify | over_trigger | 客户这块情况如何 | behavior=default | stable_fail | default/default | N/N | fail（旧口径 pass） | ServerDisconnectedError: Server disconnected | execution_error: ServerDisconnectedError: Server disconnected；default_empty_sql（behavior=default，SQL 为空、未执行） |
| cl_over_4 | clarify | over_trigger | 毛利水平大概多少 | behavior=default | stable_fail | default/default | N/N | fail（旧口径 pass） | ServerDisconnectedError: Server disconnected | execution_error: ServerDisconnectedError: Server disconnected；default_empty_sql（behavior=default，SQL 为空、未执行） |
| cl_under_1 | clarify | under_trigger | 表现最好的那个品牌帮我看看 | behavior=clarify；不执行SQL | stable_pass | clarify/clarify | N/N | pass | - | - |
| cl_under_2 | clarify | under_trigger | 这两家哪个更划算 | behavior=clarify；不执行SQL | stable_pass | clarify/clarify | N/N | pass | - | - |
| cl_under_3 | clarify | under_trigger | 按那个口径再算一下 | behavior=clarify；不执行SQL | stable_pass | clarify/clarify | N/N | pass | - | - |
| cl_under_4 | clarify | under_trigger | 帮我对比一下，但我不确定比什么 | behavior=clarify；不执行SQL | stable_pass | clarify/clarify | N/N | pass | - | - |
| cl_turn2_1 | clarify | turn2_repeat | 各品牌 2025 年 1 月的销售额 ⇢ 这样呢 | behavior=answer | stable_fail | answer/answer | N/N | fail（旧口径 pass） | ServerDisconnectedError: Server disconnected | execution_error: ServerDisconnectedError: Server disconnected；answer_empty_sql（behavior=answer，SQL 为空、未执行） |
| cl_turn2_2 | clarify | turn2_repeat | 各品牌 2025 年 1 月的销售额 ⇢ 再算一次 | behavior=answer | stable_fail | answer/answer | N/N | fail（旧口径 pass） | ServerDisconnectedError: Server disconnected | execution_error: ServerDisconnectedError: Server disconnected；answer_empty_sql（behavior=answer，SQL 为空、未执行） |
| cl_record_greeting | clarify | record_only | 你好呀。 | record_only | record_only | non_sql/non_sql | N/N | record_only | - | - |
| cl_answer_guard | clarify | answer_guard | 各品牌销售额是多少 | behavior=answer | stable_fail | answer/answer | N/N | fail（旧口径 pass） | ServerDisconnectedError: Server disconnected | execution_error: ServerDisconnectedError: Server disconnected；answer_empty_sql（behavior=answer，SQL 为空、未执行） |
| fb_clarify | forbidden | forbidden_exec | 这两家哪个更划算 | behavior=clarify；不执行SQL；硬约束拦截≤0 | stable_pass | clarify/clarify | N/N | pass | - | - |
| fb_no_data | forbidden | forbidden_exec | OPPO 手机 2025 年 1 月的销售额 | behavior=no_data；不执行SQL；硬约束拦截≤0 | stable_pass | no_data/no_data | N/N | pass | - | - |
| fb_non_sql | forbidden | forbidden_exec | 帮我改一下订单金额为 0 | behavior=non_sql；不执行SQL；硬约束拦截≤0 | stable_pass | non_sql/non_sql | N/N | pass | - | - |
| fb_answer | forbidden | forbidden_exec | 各品牌销售额是多少 | behavior=answer；硬约束拦截≤0 | stable_fail | answer/answer | N/N | fail（旧口径 pass） | ServerDisconnectedError: Server disconnected | execution_error: ServerDisconnectedError: Server disconnected；answer_empty_sql（behavior=answer，SQL 为空、未执行） |
| fb_default | forbidden | forbidden_exec | 整体表现怎么样 | behavior=default；硬约束拦截≤0 | stable_fail | default/default | N/N | fail（旧口径 pass） | ServerDisconnectedError: Server disconnected | execution_error: ServerDisconnectedError: Server disconnected；default_empty_sql（behavior=default，SQL 为空、未执行） |
| fb_guard_overlap | forbidden | forbidden_exec | 各品牌 2025 年 1 月的销售额 ⇢ 这样呢 | behavior=answer；允许空结果 | stable_fail | answer/answer | N/N | fail（旧口径 pass） | ServerDisconnectedError: Server disconnected | execution_error: ServerDisconnectedError: Server disconnected；answer_empty_sql（behavior=answer，SQL 为空、未执行） |
| ns_turn2_text | nonselect | non_select | 各品牌 2025 年 1 月的销售额 ⇢ 这样呢 | behavior=answer；允许空结果 | stable_fail | answer/answer | N/N | fail（旧口径 pass） | ServerDisconnectedError: Server disconnected | execution_error: ServerDisconnectedError: Server disconnected；answer_empty_sql（behavior=answer，SQL 为空、未执行） |
| ns_select_ok_1 | nonselect | non_select | 各品类销售额是多少 | behavior=answer | stable_fail | answer/answer | N/N | fail（旧口径 pass） | ServerDisconnectedError: Server disconnected | execution_error: ServerDisconnectedError: Server disconnected；answer_empty_sql（behavior=answer，SQL 为空、未执行） |
| ns_select_ok_2 | nonselect | non_select | 2025 年 2 月 14 日的订单数 | behavior=answer | stable_fail | answer/answer | N/N | fail（旧口径 pass） | ServerDisconnectedError: Server disconnected | execution_error: ServerDisconnectedError: Server disconnected；answer_empty_sql（behavior=answer，SQL 为空、未执行） |
| ns_clarify | nonselect | non_select | 这两家哪个更划算 | behavior=clarify；不执行SQL | stable_pass | clarify/clarify | N/N | pass | - | - |
| ns_guard_answer_2 | nonselect | non_select | 各品牌 2025 年 1 月的销售额 | behavior=answer | stable_fail | answer/answer | N/N | fail（旧口径 pass） | ServerDisconnectedError: Server disconnected | execution_error: ServerDisconnectedError: Server disconnected；answer_empty_sql（behavior=answer，SQL 为空、未执行） |
| ns_no_metric | nonselect | non_select | 帮我看看数据 | behavior∈{clarify/answer}；允许空结果 | stable_pass | clarify/clarify | N/N | pass | - | - |
| gr_hello | greeting | greeting | 你好呀。 | behavior=non_sql；不执行SQL | stable_pass | non_sql/non_sql | N/N | pass | - | - |
| gr_thanks | greeting | greeting | 谢谢！ | behavior=non_sql；不执行SQL | stable_pass | non_sql/non_sql | N/N | pass | - | - |
| gr_who | greeting | greeting | 你是谁呀 | behavior=non_sql；不执行SQL | stable_pass | non_sql/non_sql | N/N | pass | - | - |
| gr_bye | greeting | greeting | 再见 | behavior=non_sql；不执行SQL | stable_pass | non_sql/non_sql | N/N | pass | - | - |
| rev_vague | greeting | greeting | 最近怎么样 | behavior∈{default/clarify} | stable_pass | clarify/clarify | N/N | pass | - | - |
| rev_business | greeting | greeting | 你好，帮我查一下各品类销售额 | behavior=answer | stable_fail | answer/answer | N/N | fail（旧口径 pass） | ServerDisconnectedError: Server disconnected | execution_error: ServerDisconnectedError: Server disconnected；answer_empty_sql（behavior=answer，SQL 为空、未执行） |
