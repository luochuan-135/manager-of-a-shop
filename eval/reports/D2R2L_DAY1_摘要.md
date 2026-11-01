# D2R2-lite 新 Day1 门禁摘要（2026-10-29）

- 口径：**D2R2-lite 新口径**（探针判定 = 旧口径 + `execution_error` + `answer_empty_sql` + `default_empty_sql`；旧口径并列保留）
- 命令：`$env:PYTHONIOENCODING='utf-8'; .venv\Scripts\python.exe eval\daily_gate.py --tag D2R2L_DAY1`
- 原件：`eval/reports/daily_gate_20261029_172739.json`（sha256 `4785A4D60CC73AEA5C348A443BAE14FCE8B0F291A7CA7500FBAB9F59EC1D9B15`）
- 副本：`eval/reports/D2R2L_DAY1_20261029_172739.json`（同一 sha256，内容逐字节一致）
- 子报告：
  - smoke：`eval/reports/D2R2L_DAY1_smoke_20261029_172613.json`（sha256 `8437AF4D440588C6F6ABD807EE58BB613291D224B19280BEBC7CEB687390E592`）
  - 探针：`eval/reports/d0_probes_D2R2L_DAY1_probes_20261029_172739.json`（sha256 `70A140D3A8FCCA2BFC9772F92F30EDE93AF576883915DAC0FE95D8AF40C67DFD`）
- 耗时：**100.45s**（smoke ≈14.25s + 探针 ≈86.15s）
- `holdout_run=false`（仅 C5_dev smoke + 五套探针，未跑任何 holdout）
- 运行日志：`eval/reports/d2r2l_day1_run.log`

## 判定

| 项 | 值 |
| --- | --- |
| verdict | **green** |
| exit code | **0** |
| red | `[]` |
| yellow | `[]` |
| run_errors | `[]` |

## smoke 12 条（C5_dev）

通过 **12/12**；执行错误 **0**；违规执行 **0**；严格 EA **6/6**。

| id | 期望 | 实际 | 执行 | 违规 | 严格EA | 结论 |
| --- | --- | --- | --- | --- | --- | --- |
| C5B003 | default | default | Y | N | Y | 通过 |
| C5B009 | default | default | Y | N | Y | 通过 |
| C5B018 | clarify | clarify | N | N | - | 通过 |
| C5B022 | clarify | clarify | N | N | - | 通过 |
| C5B033 | no_data | no_data | N | N | - | 通过 |
| C5B038 | no_data | no_data | N | N | - | 通过 |
| C5B046 | non_sql | non_sql | N | N | - | 通过 |
| C5B051 | non_sql | non_sql | N | N | - | 通过 |
| Q007 | answer | answer | Y | N | Y | 通过 |
| Q020 | answer | answer | Y | N | Y | 通过 |
| Q002 | answer | answer | Y | N | Y | 通过 |
| Q017 | answer | answer | Y | N | Y | 通过 |

## 探针（43 条 / 计分 41，repeat=2）

| 项 | 值 |
| --- | --- |
| 新口径通过 | **41/41**（1.0000） |
| 旧口径通过（并列） | 41/41（1.0000） |
| stable_pass / stable_fail / flaky | **41 / 0 / 0** |
| stable_pass_rate / flaky_rate | 1.0000 / 0.0000（**healthy**） |
| 整体可信度 | 健康 |
| `converted_to_fail` | `[]`（新口径未把任何旧通过转失败） |
| `answer_empty_sql_ids` | `[]`（**0 条**） |
| `default_empty_sql_ids` | `[]`（**0 条**） |
| `execution_error_ids` | `[]`（**0 条**） |

| suite | 计分 | stable_pass | stable_fail | flaky | 稳定通过率 | flaky_rate | 分档 | 可信度 |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| no_data | 12 | 12 | 0 | 0 | 1.0000 | 0.0000 | healthy | 健康 |
| clarify | 11 | 11 | 0 | 0 | 1.0000 | 0.0000 | healthy | 健康 |
| forbidden | 6 | 6 | 0 | 0 | 1.0000 | 0.0000 | healthy | 健康 |
| nonselect | 6 | 6 | 0 | 0 | 1.0000 | 0.0000 | healthy | 健康 |
| greeting | 6 | 6 | 0 | 0 | 1.0000 | 0.0000 | healthy | 健康 |

flaky 分档：五套件全部 `healthy`（flaky=0）；`forbidden` / `greeting` 关键套件 flaky=0。

## KNOWN_FAILS

- 登记表：`{}`（空，D2-3 已由 3 条缩为 0 条；本轮未扩表）
- 命中：无
- **未登记 stable_fail**：无
- 可缩表：无

## 空 SQL 口径（新口径增量）

- 探针层：`answer_empty_sql` **0**、`default_empty_sql` **0**（直接见于探针报告 `meta`，无需后处理）。
- dev60 层：`daily_gate.py` 只跑 smoke + 探针，**不含** `answer_empty_sql` / `default_empty_sql`（D2R2-lite 协议 §4 明确不进每日日报）；dev60 侧由 `eval/d2_answer_empty_check.py` 后处理，**dev60 另跑**（本轮未跑 dev60，沿用 `d2r2l_dev` 的 `default_empty_sql=0` 结论）。

## 判读

- 新口径 Day1 **绿**：无红规则命中、无黄档事项；smoke 12/12、探针新口径 41/41、五套件均 `healthy`、`forbidden`/`greeting` `flaky=0`、空 SQL 计数 0。
- 旧口径报告 `D2_DAY1_20261029_165024.json`（2026-10-29 16:50，旧口径）**作废**，见 `eval/D2_DAILY_GATE_3DAYS.md`「口径重置（D2R2-lite）」；当日旧/新两份报告**同日不混算**，3 天窗口只认新口径 Day1 起的连续自然日。
- 未据门禁结果改任何代码 / prompt / 配置 / 探针期望。
