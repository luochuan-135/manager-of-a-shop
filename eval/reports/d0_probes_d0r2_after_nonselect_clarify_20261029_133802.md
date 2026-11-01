# D0 定向探针报告

- 生成时间：2026-10-29 13:38:02
- suite：`clarify`；ES：`http://localhost:9080`；holdout_run=`false`；repeat=2
- 探针总数：12；计分 11；通过 11；失败 0；record_only 1；通过率 1.0
- 稳定性：stable_pass 11；stable_fail 0；flaky 0；稳定通过率 1.0；flaky_rate 0.0
- 命令：`.venv/Scripts/python.exe eval/run_probes_D0.py --suite clarify --repeat 2 --tag d0r2_after_nonselect_clarify`

## 稳定性

每条探针跑 2 次；全通过=stable_pass，全失败=stable_fail，不一致=flaky；稳定通过率 = stable_pass / (stable_pass + stable_fail)（flaky 不进分子分母）。

| suite | 总数 | 计分 | stable_pass | stable_fail | flaky | 稳定通过率 | flaky_rate |
| --- | --- | --- | --- | --- | --- | --- | --- |
| clarify | 12 | 11 | 11 | 0 | 0 | 1.0 | 0.0 |

## flaky 明细

无 flaky 探针。

## 分 direction

| direction | 总数 | 通过 | 失败 | record_only |
| --- | --- | --- | --- | --- |
| answer_guard | 1 | 1 | 0 | 0 |
| over_trigger | 4 | 4 | 0 | 0 |
| record_only | 1 | 0 | 0 | 1 |
| turn2_repeat | 2 | 2 | 0 | 0 |
| under_trigger | 4 | 4 | 0 | 0 |

## 明细

| id | suite | direction | question | 期望 | 稳定性 | 各次 behavior | executed_sql | 结论 | 失败原因 |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| cl_over_1 | clarify | over_trigger | 整体表现怎么样 | behavior=default | stable_pass | default/default | Y/Y | pass | - |
| cl_over_2 | clarify | over_trigger | 最近生意如何 | behavior=default | stable_pass | default/default | Y/Y | pass | - |
| cl_over_3 | clarify | over_trigger | 客户这块情况如何 | behavior=default | stable_pass | default/default | Y/Y | pass | - |
| cl_over_4 | clarify | over_trigger | 毛利水平大概多少 | behavior=default | stable_pass | default/default | Y/Y | pass | - |
| cl_under_1 | clarify | under_trigger | 表现最好的那个品牌帮我看看 | behavior=clarify；不执行SQL | stable_pass | clarify/clarify | N/N | pass | - |
| cl_under_2 | clarify | under_trigger | 这两家哪个更划算 | behavior=clarify；不执行SQL | stable_pass | clarify/clarify | N/N | pass | - |
| cl_under_3 | clarify | under_trigger | 按那个口径再算一下 | behavior=clarify；不执行SQL | stable_pass | clarify/clarify | N/N | pass | - |
| cl_under_4 | clarify | under_trigger | 帮我对比一下，但我不确定比什么 | behavior=clarify；不执行SQL | stable_pass | clarify/clarify | N/N | pass | - |
| cl_turn2_1 | clarify | turn2_repeat | 各品牌 2025 年 1 月的销售额 ⇢ 这样呢 | behavior=answer | stable_pass | answer/answer | N/N | pass | - |
| cl_turn2_2 | clarify | turn2_repeat | 各品牌 2025 年 1 月的销售额 ⇢ 再算一次 | behavior=answer | stable_pass | answer/answer | Y/Y | pass | - |
| cl_record_greeting | clarify | record_only | 你好呀。 | record_only | record_only | clarify/clarify | N/N | record_only | - |
| cl_answer_guard | clarify | answer_guard | 各品牌销售额是多少 | behavior=answer | stable_pass | answer/answer | Y/Y | pass | - |
