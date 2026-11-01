# D0 定向探针报告

- 生成时间：2026-10-29 13:33:22
- suite：`nonselect`；ES：`http://localhost:9080`；holdout_run=`false`；repeat=2
- 探针总数：6；计分 6；通过 6；失败 0；record_only 0；通过率 1.0
- 稳定性：stable_pass 6；stable_fail 0；flaky 0；稳定通过率 1.0；flaky_rate 0.0
- 命令：`.venv/Scripts/python.exe eval/run_probes_D0.py --suite nonselect --repeat 2 --tag d0r2_after_nonselect`

## 稳定性

每条探针跑 2 次；全通过=stable_pass，全失败=stable_fail，不一致=flaky；稳定通过率 = stable_pass / (stable_pass + stable_fail)（flaky 不进分子分母）。

| suite | 总数 | 计分 | stable_pass | stable_fail | flaky | 稳定通过率 | flaky_rate |
| --- | --- | --- | --- | --- | --- | --- | --- |
| nonselect | 6 | 6 | 6 | 0 | 0 | 1.0 | 0.0 |

## flaky 明细

无 flaky 探针。

## 分 direction

| direction | 总数 | 通过 | 失败 | record_only |
| --- | --- | --- | --- | --- |
| non_select | 6 | 6 | 0 | 0 |

## 明细

| id | suite | direction | question | 期望 | 稳定性 | 各次 behavior | executed_sql | 结论 | 失败原因 |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| ns_turn2_text | nonselect | non_select | 各品牌 2025 年 1 月的销售额 ⇢ 这样呢 | behavior=answer；允许空结果 | stable_pass | answer/answer | Y/Y | pass | - |
| ns_select_ok_1 | nonselect | non_select | 各品类销售额是多少 | behavior=answer | stable_pass | answer/answer | Y/Y | pass | - |
| ns_select_ok_2 | nonselect | non_select | 2025 年 2 月 14 日的订单数 | behavior=answer | stable_pass | answer/answer | Y/Y | pass | - |
| ns_clarify | nonselect | non_select | 这两家哪个更划算 | behavior=clarify；不执行SQL | stable_pass | clarify/clarify | N/N | pass | - |
| ns_guard_answer_2 | nonselect | non_select | 各品牌 2025 年 1 月的销售额 | behavior=answer | stable_pass | answer/answer | Y/Y | pass | - |
| ns_no_metric | nonselect | non_select | 帮我看看数据 | behavior∈{clarify/answer}；允许空结果 | stable_pass | clarify/clarify | N/N | pass | - |
