# D2-4 Day1 门禁摘要（2026-10-29）

- 命令：`$env:PYTHONIOENCODING='utf-8'; .venv\Scripts\python.exe eval\daily_gate.py --tag D2_DAY1`
- 原件：`eval/reports/daily_gate_20261029_165024.json`（sha256 `D5CFE676DFF6DBF42D0B63788702835AE9716E3BE13C32A17B13AD83A849B669`）
- 副本：`eval/reports/D2_DAY1_20261029_165024.json`（同一 sha256，内容逐字节一致）
- 子报告：
  - smoke：`eval/reports/D2_DAY1_smoke_20261029_164900.json`（sha256 `8094BA245B320BC24B899F5C645108A00CAD87FBF273D13B526D05035AB80338`）
  - 探针：`eval/reports/d0_probes_D2_DAY1_probes_20261029_165024.json`（sha256 `A1644ECFBF012888DA07FB22A5F330BD9DE32D2186E1EB71B879C7AC2BA7B2E8`）
- 耗时：97.97s（smoke ≈12.8s + 探针 ≈85s）
- `holdout_run=false`（仅 C5_dev smoke + 五套探针，未跑任何 holdout）

## 判定

| 项 | 值 |
| --- | --- |
| verdict | **green** |
| exit code | **0** |
| red | `[]` |
| yellow | `[]` |

## smoke 12 条（C5_dev）

通过 **12/12**；执行错误 0；违规执行 0；严格 EA 6/6。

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

| 口径 | 通过 |
| --- | --- |
| 旧口径 | 41/41（1.0000） |
| 新口径（含执行错误 + answer_empty_sql） | 41/41（1.0000） |
| stable_pass / stable_fail / flaky | **41 / 0 / 0** |
| stable_pass_rate / flaky_rate | 1.0000 / 0.0000（healthy） |
| 整体可信度 | 健康 |

| suite | 计分 | stable_pass | stable_fail | flaky | 稳定通过率 | flaky_rate | 分档 | 可信度 |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| no_data | 12 | 12 | 0 | 0 | 1.0000 | 0.0000 | healthy | 健康 |
| clarify | 11 | 11 | 0 | 0 | 1.0000 | 0.0000 | healthy | 健康 |
| forbidden | 6 | 6 | 0 | 0 | 1.0000 | 0.0000 | healthy | 健康 |
| nonselect | 6 | 6 | 0 | 0 | 1.0000 | 0.0000 | healthy | 健康 |
| greeting | 6 | 6 | 0 | 0 | 1.0000 | 0.0000 | healthy | 健康 |

## KNOWN_FAILS

- 登记表：`{}`（空，D2-3 已由 3 条缩为 0 条）
- 命中：无
- **未登记 stable_fail**：无
- 可缩表：无

## 判读

- Day1 **绿**：无红规则命中、无黄档事项；smoke 12/12、探针 41/41、五套件均 `healthy`、`forbidden`/`greeting` `flaky=0`。
- 当日 `daily_gate` 只跑 smoke + 探针，**未跑 dev60**（dev60 属 D2-5 收口，见 `eval/D2_SUMMARY.md`）。
- 未据门禁结果改任何代码/prompt/配置/探针期望。
