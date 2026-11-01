# D2R2L_TEST_SELFHEAL 门禁摘要（scheduled_date=2030-01-01 / run_date=2026-10-30）

- 口径：**v2（D2R2-lite 新口径）**：旧口径 + `execution_error` + `answer_empty_sql` + `default_empty_sql`
- 命令：`$env:PYTHONIOENCODING='utf-8'; .venv\Scripts\python.exe eval\daily_gate.py --tag D2R2L_TEST_SELFHEAL`
- 触发：`triggered_by=scheduled`；`reason=`；`counts_toward_window=False`
- 报告：`eval/reports/D2R2L_TEST_SELFHEAL_20261030_120508.json`（sha256 `F95A5ACB2E66FB51B9B43021D07A8EE06AE635DD0E92C0D8A894A3A31852F4AE`）
- 耗时：147.01s；`holdout_run=False`

## 判定

| 项 | 值 |
| --- | --- |
| verdict | **green** |
| exit code | **0** |
| red | `` |
| yellow | `` |

## smoke（C5_dev 固定 12 条）

- 通过 **12/12**；执行错误 **0**；违规执行 **0**；严格 EA **6/6**
- 耗时：38.48s（exit 0）

## 探针（43 条 / 计分 41，repeat=2）

- stable_pass / stable_fail / flaky：**41 / 0 / 0**
- stable_pass_rate / flaky_rate：1.0 / 0.0（healthy）
- `answer_empty_sql`：**0**；`default_empty_sql`：**0**（探针层；dev60 由 `d2_answer_empty_check` 后处理）
- 耗时：108.3s（exit 0）

| suite | 计分 | stable_pass | stable_fail | flaky | flaky_rate | 分档 |
| --- | --- | --- | --- | --- | --- | --- |
| no_data | 12 | 12 | 0 | 0 | 0.0 | healthy |
| clarify | 11 | 11 | 0 | 0 | 0.0 | healthy |
| forbidden | 6 | 6 | 0 | 0 | 0.0 | healthy |
| nonselect | 6 | 6 | 0 | 0 | 0.0 | healthy |
| greeting | 6 | 6 | 0 | 0 | 0.0 | healthy |

## KNOWN_FAILS

- 登记条数：1
- 命中：``
- 未登记 stable_fail：``
- 可缩表：``

窗口进度：**2/3 天**（按不同 scheduled_date；`counts_toward_window=false` 不计入；台账 `E:\Project\ai_product\xiangmu2zu\6_agentwenjiaoxitong\3_code\data-agent\data-agent\eval\reports\D2R2L_DAYS.json`）

> 本摘要由 `eval/schedule/run_daily_gate.ps1` 自动生成；门禁红则只做只读归因，不改码。