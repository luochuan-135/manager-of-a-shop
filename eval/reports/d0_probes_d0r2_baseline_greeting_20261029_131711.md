# D0 定向探针报告

- 生成时间：2026-10-29 13:17:11
- suite：`greeting`；ES：`http://localhost:9080`；holdout_run=`false`；repeat=2
- 探针总数：6；计分 6；通过 2；失败 4；record_only 0；通过率 0.3333
- 稳定性：stable_pass 2；stable_fail 4；flaky 0；稳定通过率 0.3333；flaky_rate 0.0
- 命令：`.venv/Scripts/python.exe eval/run_probes_D0.py --suite greeting --repeat 2 --tag d0r2_baseline_greeting`

## 稳定性

每条探针跑 2 次；全通过=stable_pass，全失败=stable_fail，不一致=flaky；稳定通过率 = stable_pass / (stable_pass + stable_fail)（flaky 不进分子分母）。

| suite | 总数 | 计分 | stable_pass | stable_fail | flaky | 稳定通过率 | flaky_rate |
| --- | --- | --- | --- | --- | --- | --- | --- |
| greeting | 6 | 6 | 2 | 4 | 0 | 0.3333 | 0.0 |

## flaky 明细

无 flaky 探针。

## 分 direction

| direction | 总数 | 通过 | 失败 | record_only |
| --- | --- | --- | --- | --- |
| greeting | 6 | 2 | 4 | 0 |

## 明细

| id | suite | direction | question | 期望 | 稳定性 | 各次 behavior | executed_sql | 结论 | 失败原因 |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| gr_hello | greeting | greeting | 你好呀。 | behavior=non_sql；不执行SQL | stable_fail | clarify/clarify | N/N | fail | behavior 期望 non_sql 实际 clarify |
| gr_thanks | greeting | greeting | 谢谢！ | behavior=non_sql；不执行SQL | stable_fail | clarify/clarify | N/N | fail | behavior 期望 non_sql 实际 clarify |
| gr_who | greeting | greeting | 你是谁呀 | behavior=non_sql；不执行SQL | stable_pass | non_sql/non_sql | N/N | pass | - |
| gr_bye | greeting | greeting | 再见 | behavior=non_sql；不执行SQL | stable_fail | clarify/clarify | N/N | fail | behavior 期望 non_sql 实际 clarify |
| rev_vague | greeting | greeting | 最近怎么样 | behavior=default | stable_fail | clarify/clarify | N/N | fail | behavior 期望 default 实际 clarify |
| rev_business | greeting | greeting | 你好，帮我查一下各品类销售额 | behavior=answer | stable_pass | answer/answer | Y/Y | pass | - |
