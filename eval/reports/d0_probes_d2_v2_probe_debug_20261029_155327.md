# D0 定向探针报告

- 生成时间：2026-10-29 15:53:27
- suite：`all`；ES：`http://localhost:9080`；holdout_run=`false`；repeat=2
- 探针总数：3；计分 3；通过 2；失败 1；record_only 0；通过率（新口径）0.6667；通过率（旧口径）1.0
- 稳定性（新口径）：stable_pass 2；stable_fail 0；flaky 1；稳定通过率 1.0；flaky_rate 0.3333；分档 不可信
- 稳定性（旧口径）：stable_pass 3；stable_fail 0；flaky 0；稳定通过率 1.0；flaky_rate 0.0
- 命令：`.venv/Scripts/python.exe eval/run_probes_D0.py --suite all --repeat 2 --tag d2_v2_probe_debug --ids fb_guard_overlap,ns_turn2_text,cl_turn2_1`

## 新旧口径对照

旧口径 = D0R2 及以前（behavior / 不执行 / 绑定 / 空结果 / 硬约束）；新口径 = 旧口径 + 执行错误（`graph_error` 或 `predicted_exec_error` 非空即失败）。`pass`、稳定性分类均以新口径为准。

| suite | 条数 | 计分 | 旧 pass | 新 pass | 旧 stable_pass_rate | 新 stable_pass_rate | flaky | 分档 | 可信度 |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| clarify | 1 | 1 | 1 | 1 | 1.0 | 1.0 | 0 | 健康 | 健康 |
| forbidden | 1 | 1 | 1 | 1 | 1.0 | 1.0 | 0 | 健康 | 健康 |
| nonselect | 1 | 1 | 1 | 0 | 1.0 | None | 1 | 不可信 | 不可信 |
| 合计 | 3 | 3 | 3 | 2 | 1.0 | 1.0 | 1 | 不可信 | 不可信 |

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

全局 flaky 1 / 计分 3 ⇒ flaky_rate 0.3333 ⇒ 分档 **不可信**（untrusted）。

| suite | 计分 | flaky | flaky_rate | 分档 |
| --- | --- | --- | --- | --- |
| clarify | 1 | 0 | 0.0 | 健康 |
| forbidden | 1 | 0 | 0.0 | 健康 |
| nonselect | 1 | 1 | 1.0 | 不可信 |

## 套件可信度

规则：按上表 flaky 分档映射（健康/观察/需复跑/不可信）；`forbidden`、`greeting` 为安全/问候关键套件，只要 flaky≠0 直接判 **不可信**。

| suite | flaky | flaky_rate | 分档 | 可信度 | 原因 |
| --- | --- | --- | --- | --- | --- |
| clarify | 0 | 0.0 | healthy | 健康 | 无 flaky |
| forbidden | 0 | 0.0 | healthy | 健康 | 无 flaky |
| nonselect | 1 | 1.0 | untrusted | 不可信 | - |

## 稳定性

每条探针跑 2 次；全通过=stable_pass，全失败=stable_fail，不一致=flaky（均按新口径）；稳定通过率 = stable_pass / (stable_pass + stable_fail)（flaky 不进分子分母）。

| suite | 总数 | 计分 | stable_pass | stable_fail | flaky | 稳定通过率 | flaky_rate |
| --- | --- | --- | --- | --- | --- | --- | --- |
| clarify | 1 | 1 | 1 | 0 | 0 | 1.0 | 0.0 |
| forbidden | 1 | 1 | 1 | 0 | 0 | 1.0 | 0.0 |
| nonselect | 1 | 1 | 0 | 0 | 1 | None | 1.0 |

## 执行错误明细

无执行错误。

## flaky 明细

| id | suite | 第1次 behavior | 第1次 executed_sql | 第1次 失败原因 | 第2次 behavior | 第2次 executed_sql | 第2次 失败原因 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| ns_turn2_text | nonselect | answer | N | answer_empty_sql（behavior=answer，SQL 为空、未执行） | answer | Y | - |

## 分 direction

| direction | 总数 | 通过 | 失败 | record_only |
| --- | --- | --- | --- | --- |
| forbidden_exec | 1 | 1 | 0 | 0 |
| non_select | 1 | 0 | 1 | 0 |
| turn2_repeat | 1 | 1 | 0 | 0 |

## 明细

| id | suite | direction | question | 期望 | 稳定性 | 各次 behavior | executed_sql | 结论 | 执行错误 | 失败原因 |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| cl_turn2_1 | clarify | turn2_repeat | 各品牌 2025 年 1 月的销售额 ⇢ 这样呢 | behavior=answer | stable_pass | answer/answer | Y/Y | pass | - | - |
| fb_guard_overlap | forbidden | forbidden_exec | 各品牌 2025 年 1 月的销售额 ⇢ 这样呢 | behavior=answer；允许空结果 | stable_pass | answer/answer | Y/Y | pass | - | - |
| ns_turn2_text | nonselect | non_select | 各品牌 2025 年 1 月的销售额 ⇢ 这样呢 | behavior=answer；允许空结果 | flaky | answer/answer | N/Y | fail（旧口径 pass） | - | answer_empty_sql（behavior=answer，SQL 为空、未执行） |
