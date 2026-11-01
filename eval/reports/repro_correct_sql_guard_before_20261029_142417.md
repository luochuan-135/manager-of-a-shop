# D0R3-1 复现：`correct_sql` 输出是否经过 SQL 输出守卫（expect={expect}）

- 生成时间：2026-10-29 14:24:17
- 命令：`.venv/Scripts/python.exe eval/repro_correct_sql_guard.py --expect before`
- 口径：确定性节点级（fake runtime + 桩库模拟 MySQL 1064，不依赖 LLM 采样）；holdout_run=false
- 守卫是否覆盖 correct_sql：**否**（由编译后图 `correct_sql → correct_sql_guard` 连边判定）
- 正常 SELECT 误拦数：0（SELECT 场景 2 条）
- 结论：PASS

## 四方对照

| 场景 | 守卫覆盖 correct_sql | 输出类型 | 守卫拦截 | blocked 原因 | intercept_reason | 路由去向 | 到 validate | 是否执行 | 错误码 | behavior 前→后 | 阶段序列 |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| correct_sql 路径 + 中文说明（第 1 次纠错后，attempts=1） | N | non_select_text | None | - | - | correct_sql | Y | N | none | default→default | 验证SQL语句 |
| correct_sql 路径 + 中文说明（纠错用尽，attempts=2） | N | non_select_text | None | - | - | execute_sql | Y | Y | 1064 | default→default | 验证SQL语句 → 执行SQL语句 |
| correct_sql 路径 + 正常 SELECT（attempts=1） | N | select | None | - | - | execute_sql | Y | Y | none | answer→answer | 验证SQL语句 → 执行SQL语句 |
| generate_sql 路径 + 中文说明（D0R2 回归） | Y | non_select_text | True | non_select_text | sql_output_guard: non_select_text | __end__ | N | N | none | default→default | SQL输出守卫 |
| generate_sql 路径 + 正常 SELECT（D0R2 回归） | Y | select | False | - | - | value_binding_guard | N | N | none | answer→answer | SQL输出守卫 |

## 断言

- 全部断言通过。

> 说明：桩库的 SELECT/WITH 正则只用于模拟 MySQL 语法错误（1064），**守卫判定只有 `sql_output_guard` 一份实现**；`correct_sql` 是否过守卫由图结构判定，脚本内没有“来源判定”分支。
