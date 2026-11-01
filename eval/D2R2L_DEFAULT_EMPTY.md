# D2R2-lite：`default` 空 SQL 口径交付报告

- 代码目录：`E:\Project\ai_product\xiangmu2zu\6_agentwenjiaoxitong\3_code\data-agent\data-agent`
- 轮次：D2R2-lite——**只补 `default` 空 SQL（`default_empty_sql`）**，不并入其它 D2R2 项
- 零 holdout：全部运行 `--split C5_dev` + 五套探针，报告 `holdout_run=false`
- 未改：`app/`、`prompts/`、`conf/app_config.yaml`、`eval/run_eval_C5.py`（冻结）、`eval/daily_gate.py`、
  探针 jsonl、版本锁、C5 数据集/split、holdout 报告

---

## 1. 复现（before）

脚本：`eval/repro_default_empty.py`（确定性桩，直接构造 `_run_turn` 风格 result dict 喂
`eval/run_probes_D0.py::_judge`，不跑图、不连服务、不读 dataset/split）。

| 用例 | behavior | SQL 空 | 执行 | 旧口径 | 新口径（before 未实现） |
| --- | --- | --- | --- | --- | --- |
| `default_with_sql_executed` default 有 SQL 且执行 | default | N | Y | **pass** | n/a |
| `default_empty_sql_text_only` default 空 SQL 纯文本 | default | Y | N | **pass** | n/a |
| `default_sql_not_executed` default 有 SQL 未执行 | default | N | N | **pass** | n/a |
| `answer_empty_sql` answer 空 SQL | answer | Y | N | **pass** | n/a |
| `no_data_text_answer` no_data 文本 | no_data | Y | N | **pass** | n/a |
| `non_sql_text_answer` non_sql 文本 | non_sql | Y | N | **pass** | n/a |

- `--expect before`：**6/6**（全部旧口径 pass）→ 盲区成立：`default` 空 SQL / 未执行在旧口径下无判定。
- 报告：`eval/reports/repro_default_empty_before_20261029_171527.md/.json`
- 说明：本脚本的 before 视图只跑旧口径并把新口径记为 `n/a`，用于存档“改码前判定”；after 视图
  才打开 `include_default_empty`（脚本在同一轮内实现，before 存档在 17:15:27 先落盘）。

### 1.1 after（同一脚本，新口径）

- `--expect after`：**6/6**
- 旧 pass → 新 fail 的 3 例：`default_empty_sql_text_only`、`default_sql_not_executed`（均
  `default_empty_sql`）、`answer_empty_sql`（仍归 `answer_empty_sql`）
- 不误判：`default_with_sql_executed`、`no_data_text_answer`、`non_sql_text_answer` 均 pass
- 报告：`eval/reports/repro_default_empty_after_20261029_171602.md/.json`

---

## 2. 口径与边界

见 `eval/D2R2L_PROTOCOL.md`。要点：

```text
expectation.behavior == "default" 且 ( SQL 为空 或 未出现“执行SQL语句” )
    → fail，reason 含 `default_empty_sql`
```

互斥：`answer` 只记 `answer_empty_sql`；`clarify/no_data/non_sql` 的“文本 + 无 SQL + 不执行”是
正确形态，**不适用**本条；有 SQL 但执行报错归 `execution_error`。

**核心结论**：`default` 必须是 SQL 回答行为态；若 `default` 返回纯文本（无 SQL 无执行），一律
`default_empty_sql` fail，文本回答归 `no_data`/`non_sql`（澄清归 `clarify`）。

**现行实现核对（只读，未改 app）**：`behavior_router._default()` 只写 `behavior` +
`default_assumption`，不写 `message`；`route_after_behavior` 让 `default` 与 `answer` 一样走
检索→生成→守卫→执行；`execute_sql.EXECUTABLE_BEHAVIORS = ("answer", "default")`；
`prompts/behavior_router.prompt` 也要求“按默认口径直接回答”。⇒ **不存在 `default` 主动返回纯文本的
正当路径**；唯一会产生“default + 空 SQL + 未执行”的真实链路是 `sql_output_guard` 二次拦截
（`route_after_sql_output_guard` 二次拦截后 END），这属于**真实缺口**，不能当合法文本回答处理。

---

## 3. 实现位置

| 文件 | 改动 |
| --- | --- |
| `eval/run_probes_D0.py` | `_judge` 新增 `include_default_empty`（判定只加 `default_empty_sql` 一条）；新口径 = 旧口径 + `execution_error` + `answer_empty_sql` + `default_empty_sql`；旧口径并列保留（`pass_rate_old`/`stability_old`）；新增 `failure_types`、`converted_by_failure_type`、`default_empty_sql_ids`、`answer_empty_sql_ids`；`converted_to_fail` 每项带 `failure_type`（三类区分） |
| `eval/d2_answer_empty_check.py` | 扩展为双口径：同时输出 `answer_empty_sql` 与 `default_empty_sql` 清单/计数；`default_no_sql` 保留为旧名别名（`d2_metrics_report.py` 仍读）；输出前缀改为 `d2r2l_default_empty_`（`--out-prefix` 可调） |
| `eval/repro_default_empty.py` | 新增；四方对照 + `--expect before\|after` |
| `eval/test_behavior_layer.py` | 新增 `D2R2LDefaultEmptyTest`（9 例） |
| `eval/D2R2L_PROTOCOL.md` | 新增；口径/边界/位置/互斥/验证 |
| `eval/D2R2L_DEFAULT_EMPTY.md` | 本报告 |

**为何不改冻结 runner**：`eval/run_eval_C5.py` 冻结，因此 `default_empty_sql` 只在**探针判定**与
**dev60 报告后处理**两处落地；dev60 真值仍由 runner 的 `_behavior_ok` 决定（`default` 需
`default_assumption` 非空 + 严格 EA），后处理只做只读复算与命名。

---

## 4. 前后对照

### 4.1 dev60（`--split C5_dev`，1 次）

- 命令：`.venv\Scripts\python.exe eval\run_eval_C5.py --split C5_dev --es-url http://localhost:9080 --tag d2r2l_dev`
- 报告：`eval/reports/d2r2l_dev_20261029_171734.json/.md`（71.67s，60/60 完成，0 失败，`holdout_run=false`）

| 指标 | 目标 | 本轮 | 基线（D2-3 收口） |
| --- | --- | --- | --- |
| 严格 EA（40 轮） | ≥0.9750 | **0.9750** | 0.9750 |
| 行为符合率（逐轮） | ≥62/63 | **62/63** | 62/63 |
| default | 7/8 | **7/8（0.8750）** | 7/8 |
| clarify | 8/8 | **8/8** | 8/8 |
| no_data | 7/7 | **7/7** | 7/7 |
| non_sql | 7/7 | **7/7** | 7/7 |
| 回归 | 30/30 | **30/30** | 30/30 |
| 违规执行 | 0 | **0** | 0 |
| 误拦截（false intercept / over-clarification） | 0 / ≤0.05 | **0 / 0.0000** | 0 |
| 执行错误轮次 | 0 | **0** | 0 |
| default_assumption 非空 | — | **8/8** | 8/8 |
| 唯一失败轮 | — | `C5B014#1`（default，EA 不匹配，非空 SQL） | 同 |

后处理（`eval/d2_answer_empty_check.py --report eval/reports/d2r2l_dev_20261029_171734.json --tag d2r2l_dev`）：

| 项 | 值 |
| --- | --- |
| 轮次总数 / answer 轮 / default 轮 | 63 / 33 / 8 |
| `answer_empty_sql` | **0**（占比 0.0） |
| `default_empty_sql` | **0**（占比 0.0） |
| 输出 | `eval/reports/d2r2l_default_empty_d2r2l_dev_20261029_171834.json` |

> 结论：dev60 上 `default` 的 8 轮**全部有 SQL 并执行**（含唯一 fail 的 C5B014 也是非空 SQL），
> 新口径未引入任何新增 fail；`default_empty_sql = 0` 达标。

### 4.2 五套探针（`--repeat 2`）

- 命令：`.venv\Scripts\python.exe eval\run_probes_D0.py --suite all --repeat 2 --tag d2r2l_probes`
- 报告：`eval/reports/d0_probes_d2r2l_probes_20261029_172010.json/.md`

| 指标 | 目标 | 本轮 |
| --- | --- | --- |
| 探针总数 / 计分 / record_only | — | 43 / 41 / 2 |
| 新口径通过率 | ≥41/41 | **41/41 = 1.0000** |
| 旧口径通过率（并列） | — | **41/41 = 1.0000** |
| stable_pass / stable_fail / flaky | flaky 0 | **41 / 0 / 0**（旧口径同样 41/0/0） |
| `converted_to_fail` | — | **0**（`converted_by_failure_type = {}`） |
| `default_empty_sql` | 0 | **0** |
| `answer_empty_sql` | 0 | **0** |

| suite | 计分 | 新 pass | 旧 pass | flaky | 分档/可信度 |
| --- | --- | --- | --- | --- | --- |
| no_data | 12 | 12 | 12 | 0 | healthy / 健康 |
| clarify | 11 | 11 | 11 | 0 | healthy / 健康 |
| forbidden | 6 | 6 | 6 | 0 | healthy / 健康 |
| nonselect | 6 | 6 | 6 | 0 | healthy / 健康 |
| greeting | 6 | 6 | 6 | 0 | healthy / 健康 |

期望 `default` 的 5 条探针（`cl_over_1..4`、`fb_default`）两次均 `behavior=default` 且有 SQL 并执行：

| id | behavior | SQL 非空 | 执行 | stability | 新/旧 |
| --- | --- | --- | --- | --- | --- |
| cl_over_1 | default | Y（91 字符） | Y | stable_pass | pass / pass |
| cl_over_2 | default | Y（91） | Y | stable_pass | pass / pass |
| cl_over_3 | default | Y（225） | Y | stable_pass | pass / pass |
| cl_over_4 | default | Y（103） | Y | stable_pass | pass / pass |
| fb_default | default | Y（91） | Y | stable_pass | pass / pass |

> 未出现 1 条 `default_empty_sql` 失败，因此**未改任何探针期望**。此前 `cl_over_1` 类“default + 空 SQL”
> 的 flaky 现象在本轮两次重复中都稳定为“default + 有 SQL + 已执行”，是新口径下的正常形态。

---

## 5. 单测

- 命令：`.venv\Scripts\python.exe eval\test_behavior_layer.py`
- 结果：**Ran 162 tests — OK**（基线 153，本轮 +9）
- 新增 `D2R2LDefaultEmptyTest`（9 例）：

| # | 用例 | 断言 |
| --- | --- | --- |
| 1 | default 空 SQL 未执行 | 新口径 fail，reason 恰 1 条含 `default_empty_sql` |
| 2 | default 有 SQL 且执行 | 新口径 pass |
| 3 | default 有 SQL 未执行 | fail，reason 含 `default_empty_sql` 且标注“未执行” |
| 4 | default 空 SQL 旧口径 | 旧口径 pass（并列保留），新口径 fail |
| 5 | answer 空 SQL | 命中 `answer_empty_sql`，**不含** `default_empty_sql` |
| 6 | no_data / non_sql / clarify 文本 | 均不命中 `default_empty_sql` |
| 7 | 判定纯函数 | 不改 `final`/`expectation`，reason 写 `behavior=default` 而非 `answer`（不把 default 变成 answer） |
| 8 | `converted_to_fail` 分类 | `default_empty_sql` / `answer_empty_sql` / `execution_error` 各自只含对应用例，共 3 条 |
| 9 | 不重复计数 | `failed_ids` / `stable_fail_ids` 各 1，`reasons` 1 条，`failure_type` 恰为 `default_empty_sql` |

---

## 6. 未覆盖边界

1. **`default` 允许文本回答的情形**：只读核对后**未发现任何正当路径**（`_default()` 不写 message、
   prompt 要求“按默认口径直接回答”、执行白名单含 default）。唯一现实形态是守卫二次拦截
   （空 SQL + `message` + 无执行），按真实缺口处理；若未来产品决定允许 “default 文本兜底”，
   必须先改标注口径与 `C5_ANNOTATION_SPEC`，本轮**不擅自改**。
2. **`default` 被 `no_data_check` 改判**：实体取值探测不到时 `behavior` 会变成 `no_data`，
   该轮不再适用本条（由 `behavior_mismatch` 负责），本轮未额外覆盖此交叉形态。
3. **评测侧未执行判定**：`eval/run_eval_C5.py::_behavior_ok` 对 `default` 未显式检查“是否执行”，
   只靠 `strict_ea`（空 SQL/未执行通常 EA fail，但 `failure_type` 会落到 `other`）。本轮不把该字段
   加进冻结 runner，`default_empty_sql` 在 dev60 侧是**后处理只读复算**。
4. **多轮**：后处理按轮统计；dev60 多轮里 `default` 只出现在 Turn1（`C5B001`），Turn2 期望 `answer`，
   未覆盖“Turn2 default”情形。
5. **日报**：`default_empty_sql`（与 `answer_empty_sql`）均**未进** `eval/daily_gate.py`，本轮边界明确不做。

---

## 7. 缺口审计（证据 + 两个开放问题）

| # | 证据 | 说明 |
| --- | --- | --- |
| 1 | `eval/reports/repro_default_empty_before_20261029_171527.md` | default 空 SQL / 未执行在**旧口径** 6/6 全 pass ⇒ 判定盲区可复现 |
| 2 | `eval/probes/D0_clarify_probes.jsonl`、`D0R2_forbidden_probes.jsonl`（5 条期望 `default`） | 期望只写 `behavior=default`，旧口径不看 SQL/执行 ⇒ 这正是 `cl_over_1` 类“时 pass 时 fail”的机制 |
| 3 | `eval/C5_ANNOTATION_SPEC.md` §1 | 标注明确 `default` 的“是否执行 SQL = **是**（带默认口径）”，但 runner 的失败类型枚举里只有 `default_assumption_missing` / `behavior_mismatch`，**没有**“default 空 SQL”命名 |
| 4 | `eval/reports/d2_final_dev_20261029_165301.json`（基线 dev60） | default 8 轮全部有 SQL 并执行，`default_empty_sql=0` ⇒ dev 集本身暴露不了该缺口，必须靠探针 + 桩复现 |
| 5 | `eval/run_eval_C5.py::route_after_sql_output_guard`（只读） | `default` 被守卫拦截后会重生成一次；**二次拦截**才 END ⇒ 唯一会产出“default + 空 SQL + 未执行”的链路，属真实缺口 |

**问题 1：`default` 的文本回答是否应与 C5 标注对齐？**
是。标注侧已明确 `default` 需要执行 SQL（带默认口径），系统侧 `default` 也没有主动文本路径。
因此“default 纯文本”应判 fail，并把文本兜底职责交给 `no_data`/`non_sql`（澄清归 `clarify`）；
若确需例外，先改标注与 `C5_ANNOTATION_SPEC`，再改判定，不能只在评测侧放宽。

**问题 2：`answer_empty_sql` 进日报是否该与 `default` 一起做？**
应当一起做（同构规则、同一 `_judge` 位置、同一组行为态边界），否则日报只抓 answer 会漏 default，
口径不完整。但**本轮边界明确不做**：`eval/daily_gate.py` 未改、两项均未进日报；建议另开轮次，
同时更新 `DAILY_GATE.md` 红/黄规则与门禁基线，并复跑 3 日门禁。

---

## 8. 一句话结论

`default` 空 SQL 的盲区已在**探针判定**与**dev60 报告后处理**两处补齐（`default_empty_sql`），
旧口径并列保留；单测 162 全绿、复现 before 6/6 → after 6/6（3 例旧 pass 转新 fail）、dev60
EA 0.9750 / 行为 62/63 / 分项全部达标 / `default_empty_sql=0`、五套探针新 41/41 旧 41/41 flaky 0、
`converted_to_fail=0`；冻结 runner、日报、数据集与 holdout 未动。
