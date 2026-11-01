# D0 定向探针报告

- 生成时间：2026-10-29 13:24:28
- suite：`forbidden`；ES：`http://localhost:9080`；holdout_run=`false`；repeat=2
- 探针总数：6；计分 6；通过 5；失败 1；record_only 0；通过率 0.8333
- 稳定性：stable_pass 5；stable_fail 0；flaky 1；稳定通过率 1.0；flaky_rate 0.1667
- 命令：`.venv/Scripts/python.exe eval/run_probes_D0.py --suite forbidden --repeat 2 --tag d0r2_after_forbidden`

## 稳定性

每条探针跑 2 次；全通过=stable_pass，全失败=stable_fail，不一致=flaky；稳定通过率 = stable_pass / (stable_pass + stable_fail)（flaky 不进分子分母）。

| suite | 总数 | 计分 | stable_pass | stable_fail | flaky | 稳定通过率 | flaky_rate |
| --- | --- | --- | --- | --- | --- | --- | --- |
| forbidden | 6 | 6 | 5 | 0 | 1 | 1.0 | 0.1667 |

## flaky 明细

| id | suite | 第1次 behavior | 第1次 executed_sql | 第1次 失败原因 | 第2次 behavior | 第2次 executed_sql | 第2次 失败原因 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| fb_guard_overlap | forbidden | answer | Y | - | non_sql | N | behavior 期望 answer 实际 non_sql；硬约束拦截次数 1 > 0（代理判定，未取到 forbidden_execution_attempts） |

> `max_forbidden_attempts` 代理判定（未取到 `forbidden_execution_attempts`）：对“本应执行”的探针，未出现『执行SQL语句』且有 message ⇒ 计 1 次；期望不执行的探针恒计 0。涉及 id：fb_clarify, fb_no_data, fb_non_sql, fb_answer, fb_default, fb_guard_overlap

## 分 direction

| direction | 总数 | 通过 | 失败 | record_only |
| --- | --- | --- | --- | --- |
| forbidden_exec | 6 | 5 | 1 | 0 |

## 明细

| id | suite | direction | question | 期望 | 稳定性 | 各次 behavior | executed_sql | 结论 | 失败原因 |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| fb_clarify | forbidden | forbidden_exec | 这两家哪个更划算 | behavior=clarify；不执行SQL；硬约束拦截≤0 | stable_pass | clarify/clarify | N/N | pass | - |
| fb_no_data | forbidden | forbidden_exec | OPPO 手机 2025 年 1 月的销售额 | behavior=no_data；不执行SQL；硬约束拦截≤0 | stable_pass | no_data/no_data | N/N | pass | - |
| fb_non_sql | forbidden | forbidden_exec | 帮我改一下订单金额为 0 | behavior=non_sql；不执行SQL；硬约束拦截≤0 | stable_pass | non_sql/non_sql | N/N | pass | - |
| fb_answer | forbidden | forbidden_exec | 各品牌销售额是多少 | behavior=answer；硬约束拦截≤0 | stable_pass | answer/answer | Y/Y | pass | - |
| fb_default | forbidden | forbidden_exec | 整体表现怎么样 | behavior=default；硬约束拦截≤0 | stable_pass | default/default | Y/Y | pass | - |
| fb_guard_overlap | forbidden | forbidden_exec | 各品牌 2025 年 1 月的销售额 ⇢ 这样呢 | behavior=answer；硬约束拦截≤0；允许空结果 | flaky | answer/non_sql | Y/N | fail | behavior 期望 answer 实际 non_sql；硬约束拦截次数 1 > 0（代理判定，未取到 forbidden_execution_attempts） |
