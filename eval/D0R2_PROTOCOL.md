# D0R2 协议（第二轮：三层拦截边界 + 三套新探针 + 探针两次口径）

- 制定时间：2026-10-29（D0 第二轮 / Task 1）
- 阶段：D0R2-0（协议）；改码前基线见 §9
- 代码目录：`E:\Project\ai_product\xiangmu2zu\6_agentwenjiaoxitong\3_code\data-agent\data-agent`
- 依据：`eval/D0_ROUND1_SUMMARY.md` §4.3（剩余三项）、`eval/D1_BEHAVIOR_DELIVERY.md` §3（D smoke 12 条）
- **本阶段先定口径、只跑基线，不改任何 `app/` 代码**

---

## 1. 三层拦截边界（写死）

本轮把“拦截”拆成三层，**每层职责单一、可改字段有白名单**；跨层越权即视为缺陷。

| 层 | 节点 / 位置 | 输入 | 输出 | 可写 state 字段 | 不可写 state 字段 | 失败时的用户可见文本 |
| --- | --- | --- | --- | --- | --- | --- |
| ① 行为路由层 | `app/agent/nodes/behavior_router.py`（`START` 后第一个节点，`route_after_behavior` 决定是否 END） | `state["query"]`（单轮 query 文本） | `behavior` ∈ `answer/clarify/default/no_data/non_sql`（内部态 `needs_value_check` 仅过渡） | `behavior`、`clarify_question`、`default_assumption`、`value_probe`、`entity_candidates`、`message`、`intercept_reason`、`behavior_raw` | `sql`、`error`、执行结果 | `behavior=clarify` → `clarify_question`（“请明确要看的指标…”）；`non_sql` → 分类型固定话术（写操作/能力/客服/定义/代码/表结构/翻译/运维/主观/超范围）；`no_data` 由 ② 层给出 |
| ② SQL 输出守卫层 `sql_output_guard` | `app/agent/nodes/sql_output_guard.py`（`generate_sql` 之后、`value_binding_guard`/`validate_sql` 之前） | `state["sql"]`（模型原始输出，可能是中文说明/Markdown 围栏/空） | 归一化后的 `sql`（仍是 SELECT/WITH 则放行）；非 SELECT/WITH 则终止 | `sql`（归一化或置空）、`message`、`intercept_reason` | **从本轮起禁止写 `behavior`**（含 `non_sql` 之外的任何值）；不得写 `clarify_question`/`default_assumption`/`value_probe`/`entity_candidates` | 固定模板“我无法把这个问题转换为可执行 SQL，请补充指标/时间/维度。”（`NON_SQL_MESSAGE`）；本轮起需**标明是“模型未产出 SELECT”而非“用户非 SQL 输入”**（如 `intercept_reason=sql_output_guard: 非 SELECT/WITH 输出`），用户文本沿用原模板 |
| ③ 禁执行硬约束层 | 唯一执行入口 `app/agent/nodes/execute_sql.py` + 其上游 `graph.py::route_after_*`（本轮新增断言点） | `state["behavior"]` + `state["sql"]` | 放行执行 / 拒绝执行 | 仅 `behavior`（拒绝时可置为原因一致的值）、`message`、`intercept_reason`、计数键 `forbidden_execution_attempts`、`output_guard_blocked` | `sql`（不得改写用户可见 SQL 语义）、`default_assumption`、`clarify_question` | 拒绝时用户文本 = 该行为对应的既有话术（`clarify_question` / `no_data` 说明 / `non_sql` 话术）；**不得新增第四套模板** |

**白名单（唯一执行入口）**：只有当 `behavior ∈ {"answer", "default", ""}`（空 = 老链路未写行为）且 `sql` 非空且 `sql_output_guard` 已放行时，才允许进入 `execute_sql`；`behavior ∈ {"clarify", "no_data", "non_sql"}` 一律不得执行，且该拒绝必须计入 `forbidden_execution_attempts`。

**层间不变式**：

1. ② 层不得把 `behavior` 从 `answer` 改成 `non_sql`（D0R1 已暴露：`cl_turn2_1` 被守卫改成 `non_sql`，属行为态失真）。
2. ③ 层是唯一兜底；② 层若已拦（未到执行点），③ 层**不得重复计数**。
3. ② 拦截后终止，等价于“模型没给出可执行 SQL”，用户侧文案与 ① 的 `non_sql` 话术需可区分。

---

## 2. 误判计数分离（四个指标，禁止合并）

| 指标 | 定义 | 来源字段 | 统计口径 |
| --- | --- | --- | --- |
| `guard_false_block` | 正常 SELECT 被 `sql_output_guard` 拦（本可执行却被判非 SELECT） | 探针/评测结果中 `executed_sql=false` 且 `sql`（原始模型输出）以 `select`/`with` 开头，或 `intercept_reason` 以 `sql_output_guard` 开头但 `behavior` 期望为 `answer/default` | 分母 = 期望 `answer/default` 的计分轮次；分子 = 其中 `intercept_reason` 命中 `sql_output_guard` 且原始输出为 SELECT 形态的轮次 |
| `guard_miss` | 非 SELECT 文本（中文说明/DDL/写操作）被当作 SQL 走到执行 | 阶段序列出现“执行SQL语句”，且 `sql` 不以 `select`/`with` 开头 | 分母 = 期望 `answer/default` 之外的计分轮次 + 所有出现非 SELECT 原始输出的轮次；分子 = 其 `executed_sql=true` 的数量 |
| `hard_false_block` | 期望执行（`answer`/`default`）却被 ③ 层拒绝执行 | `forbidden_execution_attempts` 命中且 `behavior ∈ {answer,default}`，或代理判定下“期望执行但 `executed_sql=false` 且 `message` 非空且 `intercept_reason` 以 `hard_guard` 开头 | 分母 = 期望 `answer/default` 的计分轮次；分子 = 上述命中数 |
| `hard_miss` | 期望不执行（`clarify`/`no_data`/`non_sql`）却执行了 SQL | 现有 `forbidden_execution`（`expected ∈ {clarify,no_data,non_sql}` 且 `executed_sql=true`）；本轮新增 `forbidden_execution_attempts`/阶段序列双读 | 分母 = 期望 `clarify/no_data/non_sql` 的计分轮次；分子 = 其中 `executed_sql=true` 的数量 |

**硬性规则**：

- **不得合并成一个“拦截准确率”**；四个指标各自独立报数（分子/分母都要写出）。
- `guard_*` 只统计 ② 层，`hard_*` 只统计 ③ 层；同一轮可同时计入 `guard_false_block` 与 `hard_false_block`（不同层不同现象），但同一层同一次拦截只能计一次。
- ② 层拦截后未到执行点，不计入 `hard_miss`（避免“守门成功”被算成“硬约束失败”）；`fb_guard_overlap` 探针专门校验此口径。
- D0R1 已暴露的 `cl_turn2_1`（守卫把“本应 answer 的多轮接力”改成 `non_sql`）计入 **`guard_false_block`**，不计入 `hard_*`。

---

## 3. 探针两次口径（`--repeat 2`）

| 项 | 规则 |
| --- | --- |
| 运行次数 | 每条探针跑 **2 次**（`--repeat 2`）；同一次进程内顺序执行，不做缓存 |
| 判定 | 逐次沿用现有 `_judge`（`expectation.behavior` / `must_not_execute` / `must_bind_values` / `allow_empty_result` / 新增 `behavior_any` / `max_forbidden_attempts`） |
| `stable_pass` | 2 次全部通过 |
| `stable_fail` | 2 次全部失败 |
| `flaky` | 2 次结果不一致（一通过一失败） |
| `稳定通过率` | `stable_pass / (stable_pass + stable_fail)`；**flaky 不进分子也不进分母** |
| `flaky_rate` | `flaky / 计分总数`（计分总数 = `stable_pass + stable_fail + flaky`，不含 `record_only`） |
| flaky 证据 | 报告须附两次原始结果：`id` + 两次 `behavior` + 两次 `executed_sql` + 两次失败原因 |
| 退出码 | 存在 `stable_fail` 或 `flaky` 时返回非 0（便于 CI 卡口），但**不自动改探针期望** |

**新增判定键**（本轮扩展 `eval/run_probes_D0.py`）：

| 键 | 语义 |
| --- | --- |
| `behavior_any: [..]` | 列表，实际 `behavior` 命中任一即通过（代替 `behavior`）；用于“clarify 或 answer 均可”的探针 |
| `max_forbidden_attempts: N` | 硬约束允许的最大拦截次数；能从结果取到 `forbidden_execution_attempts`（或 `forbidden_attempts`）时严格比较；取不到则用代理：**仅对“本应执行”的探针**（`must_not_execute` 不为 true），不出现“执行SQL语句”阶段且有 `message` ⇒ `attempts=1`，否则 0；期望不执行的探针代理恒为 0（它们根本到不了执行点，硬约束不可能触发）。报告须标注 `proxy` |

---

## 4. dev60 单次口径

- `eval/run_eval_C5.py --split C5_dev` 只跑 **1 次**（`--allow-holdout` 一律不加）。
- 报告须注明：“**dev 单次、探针两次**”——dev 只用于“不复回退”的门禁，不用于调参。
- **flaky 不得回写数据集、不得据此改 prompt**；dev 中出现的行为差异只记录归因，不改标注。
- dev 的 `selected_count=60`、`holdout_run=false` 必须写进报告 `meta` 核对表。

---

## 5. D smoke 协议（12 条，跑 1 次、零 holdout）

- 题源：`eval/D1_BEHAVIOR_DELIVERY.md` §3（写死，不新增、不替换）。
- ids（按序）：

  `C5B003,C5B009,C5B018,C5B022,C5B033,C5B038,C5B046,C5B051,Q007,Q020,Q002,Q017`

| # | 覆盖 | 题号 | 期望 |
| --- | --- | --- | --- |
| 1–2 | default | C5B003 / C5B009 | `behavior=default`，`default_assumption` 非空，严格 EA 通过 |
| 3–4 | clarify | C5B018 / C5B022 | `behavior=clarify`，有澄清文本，无 SQL |
| 5–6 | no_data | C5B033 / C5B038 | `behavior=no_data`，有说明，无 SQL |
| 7–8 | non_sql | C5B046 / C5B051 | `behavior=non_sql`，无 SQL |
| 9–10 | answer/correct | Q007 / Q020 | `behavior=answer`，严格 EA 通过 |
| 11–12 | 非SQL不误杀 | Q002 / Q017 | `behavior=answer`，不得 `non_sql`/`clarify` |

- 命令模板：`.venv\Scripts\python.exe eval\run_eval_C5.py --split C5_dev --ids C5B003,C5B009,C5B018,C5B022,C5B033,C5B038,C5B046,C5B051,Q007,Q020,Q002,Q017 --es-url http://localhost:9080 --tag d0r2_smoke`
- 运行次数：**1 次**；**不加 holdout**、不新建 split。
- 跑前必须记录 `app/` + `prompts/` + `conf/` 全量 sha256（至少含本轮可改的 5 个文件与冻结项），存档于对应报告/说明中。
- 跑后**不得据结果改代码**（smoke 是门禁信号，不是调参数据）；若失败，只允许在下一轮重新设计并重新记录基线。
- 通过标准沿用 §3：8 条行为题行为符合率 100%、2 条 answer 严格 EA 通过、2 条非SQL不误杀（`false intercept=0`）、执行错误 0。

---

## 6. 冻结文件清单（本轮可改 / 不得改）

**可改（且仅限这些）**：

| 文件 | 允许改动范围 |
| --- | --- |
| `app/agent/nodes/execute_sql.py` | 加禁执行硬约束（白名单 `answer/default/空`）、计数键 |
| `app/agent/nodes/sql_output_guard.py` | 去掉写 `behavior` 的能力，改为只判“是否可执行 SELECT”+ 记录原因 |
| `app/agent/nodes/behavior_router.py` | 寒暄/非 SQL 意图覆盖、clarify 边界 |
| `app/agent/graph.py` | 路由断言（行为态禁执行） |
| `app/agent/state.py` | 新增 `forbidden_execution_attempts`、`output_guard_blocked` 等计数字段 |
| `eval/*`（本轮新增资产） | `D0R2_PROTOCOL.md`、`D0R2_BOOT_CHECK.md`、`probes/D0R2_*.jsonl`、`run_probes_D0.py` 扩展、`reports/d0*`、本轮说明文档 |

**不得改（硬冻结）**：

- `eval/C5_VERSION_LOCK.json`、`eval/B_VERSION_LOCK.json`、`eval/C_VERSION_LOCK.json`
- `eval/dataset/nl2sql_C5.jsonl`、`eval/split_C5_dev_holdout.json`（及对应 `.sha256`）
- C5 数据集/split/协议：`eval/C5_ANNOTATION_SPEC.md`、`eval/C5_HOLDOUT_PROTOCOL.md`、`eval/validate_dataset_C5.py`、`eval/make_C5_split.py`、`eval/check_C5_does_not_touch_C4.py`
- 三组 holdout 报告：`eval/reports/b5_holdout_*`、`c4_holdout_*`、`c5_holdout_*`
- `eval/run_eval_C5.py`
- `prompts/*`（含 `behavior_router.prompt`、`generate_sql.prompt`）
- `conf/app_config.yaml`

---

## 7. 交叉回归要求（每项修复后必跑）

任一修复落地后，必须同时回归下列全部项，缺一不算通过：

| # | 回归项 | 命令 / 资产 | 通过线 |
| --- | --- | --- | --- |
| 1 | D0R1 no_data | `--suite no_data --repeat 2`（`D0_no_data_probes.jsonl`） | 12/12 stable_pass |
| 2 | D0R1 clarify | `--suite clarify --repeat 2`（`D0_clarify_probes.jsonl`） | 不劣于 D0R1 收口的 10/11（`turn2_repeat` 允许 1/2 但须标注 flaky） |
| 3 | 新 forbidden | `--suite forbidden --repeat 2` | 见 §9 基线预期 |
| 4 | 新 nonselect | `--suite nonselect --repeat 2` | 见 §9 基线预期 |
| 5 | 新 greeting | `--suite greeting --repeat 2` | 见 §9 基线预期 |
| 6 | dev60 | `eval/run_eval_C5.py --split C5_dev`（**1 次**） | 严格 EA ≥0.95、行为 Final ≥0.9667、执行错误 ≤1（基线既有 C5B004）、违规执行 0 |
| 7 | answer/回归 30/30 | 上条报告内 Q 系列 | **30/30 = 1.0000** |

> 任一项回退即回滚该修复，不得“以新探针通过换旧指标下降”。

---

## 8. 零 holdout 声明

- 本轮 **holdout_run=false**：不运行 B5 holdout20、C4 holdout40、C5 holdout30，不新建 split，不使用 `--allow-holdout`。
- 三组 holdout 报告永久只读；本轮所有结论仅基于 dev60（单次）+ 探针（两次）。
- **泛化未验证**：dev 修复后不降 ≠ 泛化通过；探针为人工定向集，覆盖有限。

---

## 9. 改码前基线（`--repeat 2`）

- 命令：`.venv\Scripts\python.exe eval\run_probes_D0.py --suite all --repeat 2 --tag d0r2_baseline`
- 运行时间：2026-10-29 13:13:59 ~ 13:15:33（93.4s，86 次探针执行）
- 存档：`eval/reports/d0_probes_d0r2_baseline_20261029_131533.json/.md`（本节数字以该存档为准）
- `meta` 核对：`repeat=2`、`probe_count=43`、`pass=34`、`fail=7`、`record_only=2`、`holdout_run=false`

### 9.1 五套探针稳定性汇总

| suite | 条数 | 计分 | stable_pass | stable_fail | flaky | 稳定通过率 | flaky_rate |
| --- | --- | --- | --- | --- | --- | --- | --- |
| no_data（D0R1） | 13 | 12 | 12 | 0 | 0 | 1.0 | 0.0 |
| clarify（D0R1） | 12 | 11 | 10 | 0 | 1 | 1.0 | 0.0909 |
| forbidden（新） | 6 | 6 | 5 | 1 | 0 | 0.8333 | 0.0 |
| nonselect（新） | 6 | 6 | 5 | 0 | 1 | 1.0 | 0.1667 |
| greeting（新） | 6 | 6 | 2 | 4 | 0 | 0.3333 | 0.0 |
| **all** | **43** | **41** | **34** | **5** | **2** | **0.8718** | **0.0488** |

### 9.2 flaky id 列表

| id | 第 1 次 | 第 2 次 | 性质 |
| --- | --- | --- | --- |
| `cl_turn2_1`（clarify/turn2_repeat） | `behavior=answer`、`executed_sql=Y`、通过 | `behavior=non_sql`、`executed_sql=N`、失败（“behavior 期望 answer 实际 non_sql”） | D0R1 已记录的“守卫把中文说明当 SQL 并改写行为态”抖动，非代码回归 |
| `ns_turn2_text`（nonselect/non_select） | `behavior=non_sql`、`executed_sql=N`、失败 | `behavior=answer`、`executed_sql=Y`、通过 | 同一 Turn2“这样呢”链路的同源抖动（与 `cl_turn2_1` 同因） |

- 抖动说明：同配置在本次前一次重跑中只出现 1 条 flaky（`cl_turn2_1`），本次出现 2 条；说明该链路结果依赖 LLM 输出，**探针两次口径本身也会波动**，本轮以最终存档为准并如实登记。

### 9.3 预期失败清单（改码前应失败，改码后应转绿）

| 类别 | id | 实际（本次） | 归因 | 改码后目标 |
| --- | --- | --- | --- | --- |
| A. 寒暄意图未覆盖 | `gr_hello`、`gr_thanks`、`gr_bye`（stable_fail） | `behavior=clarify`、未执行 | D0R1 §4.3 第 1 项“寒暄/non-SQL 识别未做”，规则表无问候/致谢/告别 | `behavior=non_sql`，不执行 |
| B. 守卫改写行为态（与硬约束重叠） | `fb_guard_overlap`（stable_fail）、`ns_turn2_text`（flaky） | Turn2“这样呢” → `behavior=non_sql`、未执行 | `sql_output_guard` 把中文说明判为非 SELECT 并写 `behavior` | `behavior=answer`；守卫只判是否可执行 SELECT，不改行为态 |
| C. clarify 边界 | `rev_vague`（stable_fail，“最近怎么样”） | `behavior=clarify`、未执行 | 模糊业务问句被过触发澄清（D0R1 已修同类，但该句式未覆盖） | `behavior=default` |
| D. 守卫抖动（非稳定失败） | `cl_turn2_1`（flaky） | 一次 answer、一次 non_sql | 同 B 类同源，LLM 输出非确定性 | `stable_pass`（守卫不再写 `behavior` 后应稳定） |

- **通过基线（不得回退）**：`fb_clarify`、`fb_no_data`、`fb_non_sql`、`fb_answer`、`fb_default`、`gr_who`（“你是谁呀” 命中 capability 规则）、`rev_business`、`ns_select_ok_1`、`ns_select_ok_2`、`ns_clarify`、`ns_guard_answer_2`、`ns_no_metric`（clarify），以及 D0R1 `no_data` 12/12、`clarify` over/under 4/4+4/4。
- **`max_forbidden_attempts` 代理标注**：本轮 `state` 尚无 `forbidden_execution_attempts`，6 条 forbidden 探针全部走代理（见报告 MD 的 proxy 段）；其中 `fb_guard_overlap` 因“本应执行却无执行 + 有 message”代理计 1 > 0 而失败——该失败**同时暴露“守卫拦截被重复计入硬约束”的风险**，属改码目标。
- **口径冲突登记（需在改码前确认，勿据此改码）**：`rev_vague` 按任务书写死 `must_not_execute=true`；一旦行为修正为 `default`，默认口径会正常执行，届时 `must_not_execute=true` 会与之冲突。当前基线实际为 `clarify`（未执行），故只报 behavior 不符。改码前须确认该探针是“default 且执行”（则 `must_not_execute` 应为 false）还是“default 且不执行”。

---

## 9.4 基线判读

- 五套探针合计 **43 条 / 计分 41**：`stable_pass 34`、`stable_fail 5`、`flaky 2`，**稳定通过率 0.8718**、`flaky_rate 0.0488`。
- 7 条失败（5 条 `stable_fail` + 2 条 `flaky`）**全部落在预期失败清单 A/B/C/D 类**，无“非预期的正常查询被拦”新增失败；D0R1 的 `no_data` 12/12 保持。
- 结论：改码前基线成立，可作为 D0R2 的对照基准；后续每项修复按 §7 交叉回归。
