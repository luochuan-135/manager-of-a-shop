# D2R2L default-空 SQL 复现（expect=before）

- 时间：2026-10-29 17:15:27；holdout_run=false
- 命令：`.venv/Scripts/python.exe eval/repro_default_empty.py --expect before`
- 判定入口：`eval/run_probes_D0.py::_judge`；桩数据为 `_run_turn` 风格 result dict

| id | 场景 | behavior | SQL 空 | 执行 | 旧口径 | 新口径 | 新口径失败类型 | 失败原因（新） | 结论 |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| default_with_sql_executed | default 有 SQL 且执行（正常形态） | default | N | Y | pass | n/a（before 未实现） | - | - | pass |
| default_empty_sql_text_only | default 空 SQL 未执行（纯文本回答） | default | Y | N | pass | n/a（before 未实现） | - | - | pass |
| default_sql_not_executed | default 有 SQL 但未执行（守卫/入口拦截形态） | default | N | N | pass | n/a（before 未实现） | - | - | pass |
| answer_empty_sql | answer 空 SQL 未执行（归 answer_empty_sql，不受本轮影响） | answer | Y | N | pass | n/a（before 未实现） | - | - | pass |
| no_data_text_answer | no_data 文本回答（无 SQL 无执行，正确形态） | no_data | Y | N | pass | n/a（before 未实现） | - | - | pass |
| non_sql_text_answer | non_sql 文本回答（无 SQL 无执行，正确形态） | non_sql | Y | N | pass | n/a（before 未实现） | - | - | pass |
