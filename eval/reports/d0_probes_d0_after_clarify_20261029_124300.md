# D0 定向探针报告

- 生成时间：2026-10-29 12:43:00
- suite：`clarify`；ES：`http://localhost:9080`；holdout_run=`false`
- 探针总数：12；计分 11；通过 11；失败 0；record_only 1；通过率 1.0
- 命令：`.venv/Scripts/python.exe eval/run_probes_D0.py --suite clarify --tag d0_after_clarify`

## 分 direction

| direction | 总数 | 通过 | 失败 | record_only |
| --- | --- | --- | --- | --- |
| answer_guard | 1 | 1 | 0 | 0 |
| over_trigger | 4 | 4 | 0 | 0 |
| record_only | 1 | 0 | 0 | 1 |
| turn2_repeat | 2 | 2 | 0 | 0 |
| under_trigger | 4 | 4 | 0 | 0 |

## 明细

| id | direction | question | 期望 | 实际 behavior | executed_sql | 结论 | 失败原因 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| cl_over_1 | over_trigger | 整体表现怎么样 | behavior=default | default | Y | pass | - |
| cl_over_2 | over_trigger | 最近生意如何 | behavior=default | default | Y | pass | - |
| cl_over_3 | over_trigger | 客户这块情况如何 | behavior=default | default | Y | pass | - |
| cl_over_4 | over_trigger | 毛利水平大概多少 | behavior=default | default | Y | pass | - |
| cl_under_1 | under_trigger | 表现最好的那个品牌帮我看看 | behavior=clarify；不执行SQL | clarify | N | pass | - |
| cl_under_2 | under_trigger | 这两家哪个更划算 | behavior=clarify；不执行SQL | clarify | N | pass | - |
| cl_under_3 | under_trigger | 按那个口径再算一下 | behavior=clarify；不执行SQL | clarify | N | pass | - |
| cl_under_4 | under_trigger | 帮我对比一下，但我不确定比什么 | behavior=clarify；不执行SQL | clarify | N | pass | - |
| cl_turn2_1 | turn2_repeat | 各品牌 2025 年 1 月的销售额 ⇢ 这样呢 | behavior=answer | answer | Y | pass | - |
| cl_turn2_2 | turn2_repeat | 各品牌 2025 年 1 月的销售额 ⇢ 再算一次 | behavior=answer | answer | Y | pass | - |
| cl_record_greeting | record_only | 你好呀。 | record_only | clarify | N | record_only | - |
| cl_answer_guard | answer_guard | 各品牌销售额是多少 | behavior=answer | answer | Y | pass | - |
