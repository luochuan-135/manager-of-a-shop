# D0R3 协议（校正链路补守卫 + 探针执行错误口径 + flaky 分档）

- 制定时间：2026-10-29（D0 第三轮 / Task A2）
- 阶段：D0R3-0（协议）；改码前基线见 §7
- 代码目录：`E:\Project\ai_product\xiangmu2zu\6_agentwenjiaoxitong\3_code\data-agent\data-agent`
- 依据：`eval/D0R2_SUMMARY.md`、`eval/D0R2_PROTOCOL.md`、`eval/D1_BEHAVIOR_DELIVERY.md` §2/§3、`eval/D0R3_BOOT_CHECK.md`
- 前置：`D0R3_BOOT_CHECK.md` 自检结论 = **通过**（四服务、三锁、D0R2 只读 sha、holdout 3 组、D0R3 零残留）
- **本轮先定口径；本文件只写协议，不改 `app/` 代码、不改 `prompts/`、不改 `conf/`、不跑 holdout**

---

## 1. `correct_sql` 过守卫的位置

### 1.1 现状（只读复核 `app/agent/graph.py`）

```text
validate_sql --(error != null 且 correction_attempts < MAX_CORRECTION_ATTEMPTS(2))--> correct_sql
correct_sql --(无条件 edge)--> validate_sql
validate_sql --(error == null 或 attempts >= 2)--> execute_sql
```

问题：`correct_sql` 的 LLM 输出**未经 `sql_output_guard` 直接进入 `validate_sql`**，随后可直达 `execute_sql`。当模型在校正环节吐出中文说明而非 SQL 时，说明文本会被当作 SQL 执行并触发 graph error。

实测证据（`eval/reports/d0_probes_d0r2_final_20261029_135954.json`）：

- `cl_over_4`（“毛利水平大概多少”，期望 `behavior=default`，`must_not_execute=false`）阶段序列为 `…生成SQL → SQL输出守卫 → 取值绑定守卫 → 验证SQL语句 → 校正SQL → 验证SQL语句#2 → 校正SQL#2 → 验证SQL语句#3 → 执行SQL语句`，`graph_error` 为 MySQL 1064，被执行对象正是中文说明 `"无法生成可执行的 SQL：当前可用数据表信息为空…"`。
- 同批 `cl_over_1`、`cl_over_2`、`fb_default` 亦有 `graph_error`（`Table 'dw.orders' doesn't exist`），见 §3.3。

### 1.2 目标结构

```text
validate_sql --(error != null 且 attempts < 2)--> correct_sql
correct_sql --> correct_sql_guard
correct_sql_guard --(blocked)--> END
correct_sql_guard --(not blocked)--> validate_sql
```

### 1.3 实现约束（写死）

| 项 | 约束 |
| --- | --- |
| 复用方式 | `correct_sql_guard` **直接注册 `sql_output_guard` 函数本身**（`graph_builder.add_node("correct_sql_guard", sql_output_guard)`），**不新建判定函数、不复制正则、不另写白名单**；判定逻辑只有一份实现 |
| 路由函数 | 新增 `route_after_correct_sql_guard`：`state["output_guard_blocked"]` 为真 → `END`，否则 → `validate_sql`。**不得复用 `route_after_sql_output_guard`**（后者出边是 `value_binding_guard`，会把校正后的 SQL 再走一次取值绑定守卫，改变既有链路语义） |
| 来源标注 | `sql_output_guard` 内按 `state["correction_attempts"] > 0` 判定来源：`source = "correct_sql" if attempts > 0 else "generate_sql"`。`source=correct_sql` 时 `intercept_reason` 记为 `sql_output_guard(correct_sql): non_select_text`，`output_guard_blocked_reason` 记为 `non_select_text@correct_sql`；`source=generate_sql` 时保持现有字符串 `sql_output_guard: non_select_text` / `non_select_text` **不变**（避免既有断言与历史报告口径漂移） |
| 放行路径 | 放行时写 `{"sql": normalized, "output_guard_blocked": False}`——必须显式复位 `output_guard_blocked=False`，否则上一轮拦截态会串到本轮路由 |
| 阶段名 | 仍写 `{"stage": "SQL输出守卫"}`（与首道守卫同名），**不新增阶段名**，避免 `stage_order` 语义与既有评测/探针计数变化；来源只体现在 reason 字段。风险见 §1.5 |
| 文案 | 拦截时沿用 `NON_SQL_MESSAGE`（“我无法把这个问题转换为可执行 SQL，请补充指标/时间/维度。”），**不得新增第四套模板** |
| 计数 | 拦截发生在 `execute_sql` 上游、直接 `END`，③ 层（硬约束）**不得重复计数** `forbidden_execution_attempts` |

### 1.4 层间边界不变（与 D0R2 一致）

- `correct_sql_guard` 是 ② 层（SQL 输出守卫层）的第二次落点：**只判“输出是否可执行（SELECT/WITH）+ 文本回退 + 是否 END”**。
- **不得写 `behavior`**（含 `non_sql`）；不得写 `clarify_question`/`default_assumption`/`value_probe`/`entity_candidates`。
- 可写字段严格限定：`sql`、`message`、`intercept_reason`、`output_guard_blocked`、`output_guard_blocked_reason`。
- 硬约束仍只在 `execute_sql` 入口按白名单（`behavior ∈ {answer, default, ""}` 且 sql 非空且守卫已放行）拒绝；本任务**不改 `execute_sql.py`**。

### 1.5 已知风险（必须登记，不得当成通过）

1. **行为态与文案并存**：拦截后 `behavior` 保持 `default/answer`（不改写），用户看到“无法转换…”文案但行为态仍是 `answer`。这是分层边界的必然结果；D 阶段需在会话层解释，本轮只记录，不得由守卫改写 `behavior` 掩盖。
2. **`behavior=answer` 但无 SQL**：若校正输出被拦，该轮“answer 未产出结果”。探针若只断言 `behavior=answer` 会误判为通过，故 D0R3 对校正链路的探针必须同时断言 `graph_error` 为空与执行结果可解释。
3. **`correction_attempts` 判来源的前提**：每轮图运行从新 state 开始（历史注入，非 session/checkpointer），`correction_attempts` 初始为 0，故“>0 ⇒ 来源 correct_sql”成立。**若未来引入 session/checkpointer 复用 state，该判定会失真**，需改为显式来源字段（C6 议题，本轮不做）。
4. **同名阶段两次**：首道与校正后守卫都写 `SQL输出守卫`，`stage_order` 中该名称可能出现两次；现有探针只判“是否出现执行阶段”，不受影响，但依赖“唯一阶段序列”的断言需复核。
5. **第三次校正不可达**：`MAX_CORRECTION_ATTEMPTS=2` 不变；校正守卫拦截后直接 END，不会再触发 `attempts>=2 → execute_sql` 的“带错执行”路径——这是本任务**有意**的行为变化（把“带错执行中文说明”改为“不执行 + 文本回退”），须在报告中单列。

---

## 2. 守卫与硬约束边界（不变）

| 层 | 位置 | 本轮是否改 | 职责 | 禁止 |
| --- | --- | --- | --- | --- |
| ① 行为路由 | `behavior_router` | 否 | 产出 `behavior ∈ answer/clarify/default/no_data/non_sql` | 不改判 SQL 可执行性 |
| ② SQL 输出守卫 | `sql_output_guard`（首道 + 校正后 `correct_sql_guard`） | 仅加来源标注 | 判“是否可执行 SELECT/WITH”；不可执行 → 文本回退 + END | **不得写 `behavior`**；不得写澄清/默认假设字段 |
| ③ 禁执行硬约束 | `execute_sql` 入口白名单 | 否 | 唯一执行入口；`clarify/no_data/non_sql` 一律拒绝并计 `forbidden_execution_attempts` | 不得改写用户可见 SQL 语义；不得新增第四套模板 |

- 不变式：② 已拦则不得到达 ③，③ 不得重复计数；② 拦截后 `behavior` 保持 ① 的结果。

---

## 3. 探针新口径：执行错误一律 `stable_fail`

### 3.1 判定变更（`eval/run_probes_D0.py::_judge`）

| 项 | 旧口径（D0R2） | 新口径（D0R3） |
| --- | --- | --- |
| `graph_error` 非空 | **不判**（只记录；探针可判 pass） | `stable_fail`，`failure_reason=execution_error` |
| 执行异常（`_run_probe` 抛异常 / `run()` 兜底异常路径） | 记为 fail（异常路径），但报告未单列原因 | 同判 `stable_fail`，`failure_reason=execution_error`，原因文本保留异常类型与消息 |
| 判定优先级 | — | 执行错误先于其他期望判定：只要 `graph_error` 非空或抛异常，即 fail（即使 `behavior` 与期望一致、`executed_sql` 符合） |

实现要求：

- `_judge` 增加形参（如 `strict_exec_error: bool = True`），先检查 `str(final.get("graph_error") or "").strip()`，非空即 `reasons.append(f"执行异常(execution_error): {graph_error[:200]}")`；异常兜底路径同样打 `execution_error` 标签。
- 每条探针结果新增 `failure_reason`（枚举：`behavior_mismatch` / `forbidden_execute` / `bind_missing` / `empty_result` / `hard_limit` / `execution_error` / 组合），报告 MD 的“失败原因”列保留原文并附枚举。

### 3.2 报告必须新旧口径并列

| 报告字段 | 含义 |
| --- | --- |
| `legacy_stable_pass` / `legacy_stable_pass_rate` | 不含执行错误判定的旧口径（D0R2 对照） |
| `strict_stable_pass` / `strict_stable_pass_rate` | 含执行错误判定的新口径 |
| `pass_to_fail_ids` | 旧口径 pass、新口径 fail 的 id 清单（逐条附 `graph_error` 摘要） |
| `execution_error_ids` | 全部 `graph_error` 非空的 id（含旧口径已 fail 的） |

**口径声明（写死）**：**新口径通过率下降是“口径收紧”，不是代码回退**；不得用旧口径数字为新口径失败背书，也不得为了保持数字好看而放宽新口径。

### 3.3 本协议已实测的“旧 pass → 新 fail”清单（基于 D0R2 存档）

对 `d0_probes_d0r2_final_20261029_135954.json` 逐条检查 `graph_error`，共 4 条旧口径 `stable_pass` 实际存在执行错误：

| id | 旧口径 | `graph_error` 摘要 | 新口径 |
| --- | --- | --- | --- |
| `cl_over_1` | stable_pass | `ProgrammingError 1146: Table 'dw.orders' doesn't exist` | stable_fail（`execution_error`） |
| `cl_over_2` | stable_pass | `ProgrammingError 1146: Table 'dw.orders' doesn't exist` | stable_fail（`execution_error`） |
| `cl_over_4` | stable_pass | `ProgrammingError 1064`，执行对象为中文说明“无法生成可执行的 SQL…” | stable_fail（`execution_error`）；**修复目标**：改为“不执行 + graph_error 为空”后重新通过 |
| `fb_default` | stable_pass | `ProgrammingError 1146: Table 'dw.orders' doesn't exist` | stable_fail（`execution_error`） |

预期数字（供后续对照）：

- D0R2 存档按旧口径：43 条 / 计分 41 / `stable_pass 41`、`stable_fail 0`、`flaky 0`（稳定通过率 1.0）。
- 同一存档按新口径：`stable_pass 37`、`stable_fail 4`（cl_over_1/2/4、fb_default），稳定通过率 `37/41 = 0.9024`、flaky 不变。
- D0R3 修复后目标：`cl_over_4` 因被校正守卫拦下而不再产生 `graph_error` → 恢复 pass；`cl_over_1/cl_over_2/fb_default` 是 schema linking 类错误（执行了不存在的 `dw.orders`），**预计仍为 stable_fail**，故目标为 `stable_pass 38 / stable_fail 3`、稳定通过率 `38/41 = 0.9268`。
- **禁止**为了让上述 3 条变绿而放宽新口径或改写探针期望；它们的归因写入报告，作为 D 阶段 schema 修复项。

---

## 4. flaky 阈值分档

| flaky_rate | 档位 | 处置 |
| --- | --- | --- |
| `≤ 0.05` | 健康 | 记录即可，继续推进 |
| `0.05 < r ≤ 0.10` | 观察 | 报告中单列 flaky id 与两次差异，不改期望、不改代码；下一轮复核是否收敛 |
| `> 0.10` | 复跑定位 | 必须同配置复跑至少 2 轮定位（`--repeat 3` 或复跑 `--repeat 2`），给出“同因/非同因”结论；未定位前不得进入门禁签字 |
| `> 0.20` | 该套件不可信 | 该套件结论作废（不得用于通过/失败判定），只能作为观察项，需重构探针（改为纯函数/确定性断言） |

补充硬规则：

- `flaky_rate > 0.10` 的套件**不得**作为 D0R3-1/2 的通过证据。
- **`forbidden`、`greeting` 两套必须 `flaky = 0`**：二者为纯函数/安全网（规则判定，不依赖 LLM 生成 SQL），出现 flaky 即视为实现缺陷，必须定位到规则/状态字段为止；不得以“LLM 不确定性”解释。
- `flaky` 不进稳定通过率分子分母（沿用 D0R2：`stable_pass / (stable_pass + stable_fail)`），但必须单列 id 与两次原始结果。
- 报告须同时给“合计 flaky_rate”与“分套件 flaky_rate”，不得只报合计。

---

## 5. 文件边界

### 5.1 允许改（且仅限这些）

| 文件 | 允许范围 |
| --- | --- |
| `app/agent/graph.py` | 新增 `correct_sql_guard` 节点注册、`route_after_correct_sql_guard`、`correct_sql → correct_sql_guard → (END / validate_sql)` 连边；不改 `MAX_CORRECTION_ATTEMPTS`、不改其他既有边 |
| `app/agent/nodes/sql_output_guard.py` | **仅在需要标注来源时**：按 `correction_attempts > 0` 追加来源后缀；不改 SELECT/WITH 判定、不改 `NON_SQL_MESSAGE`、不新增写 `behavior` |
| `eval/run_probes_D0.py` | `_judge` 执行错误判定、新旧口径并列统计、`failure_reason`、flaky 分档字段与 MD 渲染 |
| `eval/test_behavior_layer.py` | 追加纯函数/图结构用例（校正守卫放行/拦截、来源标注、`output_guard_blocked` 复位、行为态不被改写） |
| `eval/` 新增脚本与报告 | `eval/D0R3_*.md`、`eval/repro_correct_sql_guard.py`（如需要）、`eval/reports/d0*`（本轮新报告） |

### 5.2 不得改（硬冻结）

- `app/agent/nodes/behavior_router.py`
- `app/agent/nodes/execute_sql.py` 的白名单逻辑（含 `forbidden_execution_attempts` 计数口径）
- `app/agent/nodes/correct_sql.py`：**默认不动**；确有必要时须单列 diff + 理由，并在报告中单独说明（不得顺手重构 prompt 变量、历史拼接等）
- 三份版本锁：`eval/C5_VERSION_LOCK.json`、`eval/B_VERSION_LOCK.json`、`eval/C_VERSION_LOCK.json`
- C5 数据集/split/协议：`eval/dataset/nl2sql_C5.jsonl`、`eval/split_C5_dev_holdout.json`（及 `.sha256`）、`eval/C5_ANNOTATION_SPEC.md`、`eval/C5_HOLDOUT_PROTOCOL.md`、`eval/validate_dataset_C5.py`、`eval/make_C5_split.py`、`eval/check_C5_does_not_touch_C4.py`
- 三组 holdout 报告：`eval/reports/b5_holdout_*`、`c4_holdout_*`、`c5_holdout_*`
- `prompts/generate_sql.prompt`（以及 `prompts/*` 全量）
- `conf/app_config.yaml`
- `eval/run_eval_C5.py`

> 探针文件 `eval/probes/D0R2_*.jsonl` 的期望值视为冻结；若确需改某条期望，必须单列 id、旧值、新值、理由，并在报告中登记（不得静默改探针让其变绿）。

---

## 6. 交叉回归（D0R3 完成后必须全跑）

| # | 回归项 | 命令 / 资产 | 通过线 |
| --- | --- | --- | --- |
| 1 | D0R2 禁执行安全网 | `--suite forbidden --repeat 2` | `stable_pass 6/6`、`flaky=0`、`forbidden_execution_turns=0` |
| 2 | D0R2 非 SELECT 安全网 | `--suite nonselect --repeat 2` | `stable_pass 6/6`、`flaky=0`、正常 SELECT 误拦 0 |
| 3 | D0R2 寒暄安全网 | `--suite greeting --repeat 2` | `stable_pass 6/6`、`flaky=0` |
| 4 | D0R1 no_data | `--suite no_data --repeat 2` | `stable_pass 12/12` |
| 5 | D0R1 clarify | `--suite clarify --repeat 2` | 不劣于 D0R2 的 11/11（`cl_over_4` 按 §1.2 修复后须“不执行且 graph_error 为空”） |
| 6 | 全套探针 | `--suite all --repeat 2` | 新口径 `stable_fail` 仅剩 schema 类 3 条（§3.3）；`forbidden/greeting` flaky=0 |
| 7 | dev60 单次 | `run_eval_C5.py --split C5_dev`（1 次，**不加** `--allow-holdout`） | 严格 EA ≥0.95；行为 case ≥0.9667；default ≥6/8；clarify 8/8；no_data 7/7；non_sql 7/7；answer 33/33；回归 30/30；执行错误 ≤1（既有 C5B004）；违规执行 0 |
| 8 | D smoke 12 条 | `--ids C5B003,C5B009,C5B018,C5B022,C5B033,C5B038,C5B046,C5B051,Q007,Q020,Q002,Q017`（1 次） | 12/12、strict EA=1.0、执行错误 0、误拦截 0 |

> 任一项回退即回滚该修复；**不得“用新探针通过换旧指标下降”**。

---

## 7. 基线数字（D0R2，供 D0R3 对照）

| 指标 | D0R2 实测 | 来源存档 |
| --- | --- | --- |
| dev60 严格 EA（单次） | **0.9500** | `d0r2_dev_20261029_140116.json` |
| 行为 case 符合 | **61/63 轮 = 0.9683**（case 58/60 = 0.9667） | 同上 |
| default | **6/8**（失败 `C5B004`、`C5B014`） | 同上 |
| clarify | **8/8**（过触发 0） | 同上 |
| no_data | **7/7** | 同上 |
| non_sql | **7/7**（误拦截 0） | 同上 |
| answer | **33/33** | 同上 |
| 回归 Q 系列 | **30/30 = 1.0000** | 同上 |
| 执行错误 | **1**（`C5B004`，graph_error 1 / predicted exec error 1，去重轮次 1） | 同上 |
| 违规执行 | **0** | 同上 |
| 探针 `--repeat 2` | **43 条 / 计分 41**；旧口径 `stable_pass 41`、`stable_fail 0`、`flaky 0` | `d0_probes_d0r2_final_20261029_135954.json` |
| 探针按 D0R3 新口径重算 | `stable_pass 37`、`stable_fail 4`（§3.3），flaky 0 | 同存档重算（本协议） |
| D smoke | **12/12**、strict EA 1.0、行为 12/12 | `d0r2_smoke_20261029_140312.json` |
| 单测 `test_behavior_layer.py` | 107 用例全过（D0R2 末态） | `D0R2_SUMMARY.md` §6.8 |

> 固定基线前提：`app/agent/*` 五文件 sha 与 `D0R3_BOOT_CHECK.md` §3.1 一致；`prompts/*`、`conf/app_config.yaml`、`eval/run_eval_C5.py` 冻结 sha 一致。若 Task B/C 期间任一冻结项 sha 变化，本表作废并重测。

---

## 8. 零 holdout 声明

- D0R3 **全程零 holdout**：不运行 B5 holdout20 / C4 holdout40 / C5 holdout30，不新建 split，不使用 `--allow-holdout`；`run_probes_D0.py` 的 `meta.holdout_run` 固定 `false`。
- 三组 holdout 报告（`b5_holdout_20261028_205316`、`c4_holdout_20261028_223600`、`c5_holdout_20261029_114138`）**永久只读**，不得作为 D0R3 的通过证据。
- **泛化未验证**：dev60 不降 ≠ 泛化通过；探针为人工定向集，覆盖有限；`cl_over_1/2/fb_default` 的 schema 错误说明生成侧仍有关键缺口。
- 本轮不进入 D：不写 D 部署提示词、不做部署、不动 session/checkpointer。

---

## 9. 门禁清单

### D0R3-1：校正链路补守卫

- [ ] `correct_sql → correct_sql_guard → (blocked ? END : validate_sql)` 已连边；`correct_sql_guard` 复用 `sql_output_guard` 同一实现（单测可证：无新增判定函数）
- [ ] `cl_over_4`：**不再执行**（`stage_order` 无“执行SQL语句”）且 `graph_error` 为空
- [ ] 正常 SELECT 误拦不上升：`guard_false_block` 不高于 D0R2 基线（D0R2 = 0），`forbidden/nonselect` 套件中正常 SELECT 探针仍 pass
- [ ] `behavior` 未被守卫改写：`cl_over_4`/`cl_turn2_1`/`ns_turn2_text` 的行为态仍由 ① 层决定；全量探针无“守卫写 behavior”证据（可用 `repro_guard_vs_behavior.py` 复核）
- [ ] 来源标注：`intercept_reason` / `output_guard_blocked_reason` 含 `correct_sql` 来源；首道守卫字符串保持原样
- [ ] `output_guard_blocked` 在放行时显式复位
- [ ] `eval/test_behavior_layer.py` 全过（新增用例覆盖：放行、拦截、来源、复位、行为态不变）

### D0R3-2：探针口径与 flaky 分档

- [ ] `_judge`：`graph_error` 非空或执行异常 → `stable_fail`，`failure_reason=execution_error`
- [ ] 报告并列旧/新口径通过率，且列出 `pass_to_fail_ids`（须含 `cl_over_1`、`cl_over_2`、`cl_over_4`、`fb_default` 中对应当前状态者）
- [ ] 全文声明“新口径下降 = 口径收紧，不是回退”
- [ ] flaky 分档（0.05 / 0.10 / 0.20）写入报告，分套件与合计均给出
- [ ] `forbidden`、`greeting` 两套 `flaky = 0`
- [ ] 未改动任何探针期望（或改动已单列 id/旧值/新值/理由）

### D0R3-3：不复回退 + D 启动条件

- [ ] dev60 单次不退化：严格 EA ≥0.9500、行为 ≥0.9667、default ≥6/8、clarify 8/8、no_data 7/7、non_sql 7/7、answer 33/33、回归 30/30、执行错误 ≤1（既有 `C5B004`）、违规执行 0
- [ ] D smoke 12/12（strict EA 1.0、行为 12/12、执行错误 0、误拦截 0）
- [ ] 按 `D1_BEHAVIOR_DELIVERY.md` §2 逐条打勾：
  - [ ] 行为层四类分项（default/clarify/no_data/non_sql）各自独立指标均在报告中
  - [ ] 执行错误 = 0（D0R2 残留 `C5B004` 若未消除，须显式登记为“未消除项”，不得默认通过）
  - [ ] answer/correct 回归不低于 C5 dev60 基线（30/30 = 1.0000）
  - [ ] 非 SQL 误拦截率 ≤0.05（`non_sql.false_intercept = 0`）
  - [ ] clarify/no_data/default 分项 ≥0.7（建议值；D0R2 实测 default 0.75 为下限，不得再降）
  - [ ] 期望 clarify/no_data/non_sql 的轮次违规执行 = 0
  - [ ] `sql_output_guard` 能拦住“中文说明/非 SELECT 文本被当 SQL 执行”（含校正链路）
- [ ] 零 holdout：全部报告 `holdout_run=false`，`eval/reports/` 无新增 `*holdout*`
- [ ] 结论行：`D0R3 结论：通过` / `不通过` + 阻断项列表
