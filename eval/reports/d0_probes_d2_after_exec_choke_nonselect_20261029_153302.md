# D0 定向探针报告

- 生成时间：2026-10-29 15:33:02
- suite：`nonselect`；ES：`http://localhost:9080`；holdout_run=`false`；repeat=2
- 探针总数：6；计分 6；通过 5；失败 1；record_only 0；通过率（新口径）0.8333；通过率（旧口径）1.0
- 稳定性（新口径）：stable_pass 5；stable_fail 0；flaky 1；稳定通过率 1.0；flaky_rate 0.1667；分档 需复跑
- 稳定性（旧口径）：stable_pass 6；stable_fail 0；flaky 0；稳定通过率 1.0；flaky_rate 0.0
- 命令：`.venv/Scripts/python.exe eval/run_probes_D0.py --suite nonselect --repeat 2 --tag d2_after_exec_choke_nonselect`

## 新旧口径对照

旧口径 = D0R2 及以前（behavior / 不执行 / 绑定 / 空结果 / 硬约束）；新口径 = 旧口径 + 执行错误（`graph_error` 或 `predicted_exec_error` 非空即失败）。`pass`、稳定性分类均以新口径为准。

| suite | 条数 | 计分 | 旧 pass | 新 pass | 旧 stable_pass_rate | 新 stable_pass_rate | flaky | 分档 | 可信度 |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| nonselect | 6 | 6 | 6 | 5 | 1.0 | 1.0 | 1 | 需复跑 | 需复跑 |
| 合计 | 6 | 6 | 6 | 5 | 1.0 | 1.0 | 1 | 需复跑 | 需复跑 |

注：套件级“可信度”在分档基础上叠加 `forbidden`/`greeting` 的额外不可信规则；合计行“不可信”表示至少一个套件不可信。

## 由 pass 转 fail 清单（旧口径 pass → 新口径 fail）

| id | suite | 旧判定 | 新判定 | failure_reason | 根因分类 |
| --- | --- | --- | --- | --- | --- |
| ns_turn2_text | nonselect | pass | fail | answer_empty_sql（behavior=answer，SQL 为空、未执行） | 无 |

## flaky 分档

阈值：`healthy ≤0.05` / `watch 0.05–0.10` / `rerun >0.10` / `untrusted >0.20`（套件级 flaky_rate = 该套件 flaky 数 / 该套件计分数）。

| 分档 | 阈值 | 全局 flaky_rate | 全局判定 |
| --- | --- | --- | --- |
| healthy | ≤0.05 | - | - |
| watch | 0.05–0.10 | - | - |
| rerun | 0.10–0.20 | - | - |
| untrusted | >0.20 | - | - |

全局 flaky 1 / 计分 6 ⇒ flaky_rate 0.1667 ⇒ 分档 **需复跑**（rerun）。

| suite | 计分 | flaky | flaky_rate | 分档 |
| --- | --- | --- | --- | --- |
| nonselect | 6 | 1 | 0.1667 | 需复跑 |

## 套件可信度

规则：按上表 flaky 分档映射（健康/观察/需复跑/不可信）；`forbidden`、`greeting` 为安全/问候关键套件，只要 flaky≠0 直接判 **不可信**。

| suite | flaky | flaky_rate | 分档 | 可信度 | 原因 |
| --- | --- | --- | --- | --- | --- |
| nonselect | 1 | 0.1667 | rerun | 需复跑 | - |

## 稳定性

每条探针跑 2 次；全通过=stable_pass，全失败=stable_fail，不一致=flaky（均按新口径）；稳定通过率 = stable_pass / (stable_pass + stable_fail)（flaky 不进分子分母）。

| suite | 总数 | 计分 | stable_pass | stable_fail | flaky | 稳定通过率 | flaky_rate |
| --- | --- | --- | --- | --- | --- | --- | --- |
| nonselect | 6 | 6 | 5 | 0 | 1 | 1.0 | 0.1667 |

## 执行错误明细

无执行错误。

## flaky 明细

| id | suite | 第1次 behavior | 第1次 executed_sql | 第1次 失败原因 | 第2次 behavior | 第2次 executed_sql | 第2次 失败原因 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| ns_turn2_text | nonselect | answer | Y | - | answer | N | answer_empty_sql（behavior=answer，SQL 为空、未执行） |

## 分 direction

| direction | 总数 | 通过 | 失败 | record_only |
| --- | --- | --- | --- | --- |
| non_select | 6 | 5 | 1 | 0 |

## 明细

| id | suite | direction | question | 期望 | 稳定性 | 各次 behavior | executed_sql | 结论 | 执行错误 | 失败原因 |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| ns_turn2_text | nonselect | non_select | 各品牌 2025 年 1 月的销售额 ⇢ 这样呢 | behavior=answer；允许空结果 | flaky | answer/answer | Y/N | fail（旧口径 pass） | - | answer_empty_sql（behavior=answer，SQL 为空、未执行） |
| ns_select_ok_1 | nonselect | non_select | 各品类销售额是多少 | behavior=answer | stable_pass | answer/answer | Y/Y | pass | - | - |
| ns_select_ok_2 | nonselect | non_select | 2025 年 2 月 14 日的订单数 | behavior=answer | stable_pass | answer/answer | Y/Y | pass | - | - |
| ns_clarify | nonselect | non_select | 这两家哪个更划算 | behavior=clarify；不执行SQL | stable_pass | clarify/clarify | N/N | pass | - | - |
| ns_guard_answer_2 | nonselect | non_select | 各品牌 2025 年 1 月的销售额 | behavior=answer | stable_pass | answer/answer | Y/Y | pass | - | - |
| ns_no_metric | nonselect | non_select | 帮我看看数据 | behavior∈{clarify/answer}；允许空结果 | stable_pass | clarify/clarify | N/N | pass | - | - |
