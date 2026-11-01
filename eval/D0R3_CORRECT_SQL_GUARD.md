# D0R3-1：`correct_sql` 后复用 SQL 输出守卫

- 完成时间：2026-10-29
- 代码目录：`E:\Project\ai_product\xiangmu2zu\6_agentwenjiaoxitong\3_code\data-agent\data-agent`
- 阶段：D0R3-1（`correct_sql → correct_sql_guard → (END | validate_sql)`）
- 范围：只改 `app/agent/graph.py`、`app/agent/nodes/sql_output_guard.py`（仅来源标注）、
  `eval/test_behavior_layer.py`、新增 `eval/repro_correct_sql_guard.py`、本报告
- 未改：`behavior_router.py`、`execute_sql.py` 白名单、`correct_sql.py`、`generate_sql.py`、
  `prompts/*`、`conf/app_config.yaml`、`eval/run_eval_C5.py`、`eval/run_probes_D0.py`、
  C5 数据集/split/协议、三份版本锁、任何 holdout 报告
- 零 holdout：本轮全部报告 `holdout_run=false`，未运行 B5/C4/C5 三组 holdout，未新增 split

---

## 1. 结论

| 项 | 结果 |
| --- | --- |
| 守卫是否覆盖 `correct_sql` | **是**（`correct_sql → correct_sql_guard`，复用同一 `sql_output_guard` 函数） |
| `毛利水平大概多少`（`cl_over_4`） | 前：2/2 执行 + MySQL 1064；后：**2/2 不执行、`graph_error` 为空** |
| 正常 SELECT 误拦数 | 前 0 / 后 0（repro 节点级 SELECT 场景 2 条，探针与 dev 子集 `false_intercept=0`） |
| 单测 | **117 用例全过**（基线 107，新增 10） |
| 探针 `all --repeat 2` | 41/41 stable_pass、flaky 0（D0R2 基线同样 41/41） |
| dev 子集（53 题，仅 C5_dev） | 严格 EA **0.9500**、行为 **54/56 轮**、回归 **30/30**、执行错误 1（`C5B004`）、违规执行 0 |

---

## 2. 修复前复现（`--expect before` 存档）

命令（改码前运行，存档：`eval/reports/repro_correct_sql_guard_before_20261029_142417.md`）：

```text
.venv\Scripts\python.exe eval\repro_correct_sql_guard.py --expect before
→ 守卫覆盖 correct_sql = False；结论 PASS（缺陷按预期复现）
```

复现口径：确定性节点级（fake runtime + 桩库对非 SELECT/WITH 抛 1064），不依赖 LLM 采样；
“守卫是否覆盖 `correct_sql`”由**编译后图连边**判定，脚本内没有来源判定分支。

### 2.1 修复前四方对照

| 场景 | 守卫覆盖 correct_sql | 输出类型 | 守卫拦截 | 路由去向 | 到 validate | 是否执行 | 错误码 | behavior 前→后 | 阶段序列 |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| correct_sql + 中文说明（attempts=1） | N | non_select_text | None | correct_sql（回环再纠错） | Y | N | none | default→default | 验证SQL语句 |
| correct_sql + 中文说明（attempts=2） | N | non_select_text | None | execute_sql | Y | **Y** | **1064** | default→default | 验证SQL语句 → 执行SQL语句 |
| correct_sql + 正常 SELECT | N | select | None | execute_sql | Y | Y | none | answer→answer | 验证SQL语句 → 执行SQL语句 |
| generate_sql + 中文说明（D0R2 回归） | Y | non_select_text | True | END | N | N | none | default→default | SQL输出守卫 |
| generate_sql + 正常 SELECT（D0R2 回归） | Y | select | False | value_binding_guard | N | N | none | answer→answer | SQL输出守卫 |

修复前：`correct_sql` 输出（中文说明）不经守卫，`attempts=1` 时回环再纠错，`attempts=2`
时进入 `execute_sql` 并以 1064 失败——即“纠错环节的中文说明被当 SQL 执行”。

### 2.2 修复后四方对照

存档：`eval/reports/repro_correct_sql_guard_after_20261029_143155.md`（结论 PASS）。

| 场景 | 守卫覆盖 correct_sql | 输出类型 | 守卫拦截 | blocked 原因 | intercept_reason | 守卫后路由 | 最终路由 | 到 validate | 是否执行 | 错误码 | behavior 前→后 |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| correct_sql + 中文说明（attempts=1） | Y | non_select_text | **True** | `non_select_text:correct_sql` | `sql_output_guard[correct_sql]: non_select_text` | END | END | N | N | none | default→default |
| correct_sql + 中文说明（attempts=2） | Y | non_select_text | **True** | `non_select_text:correct_sql` | `sql_output_guard[correct_sql]: non_select_text` | END | END | N | N | none | default→default |
| correct_sql + 正常 SELECT | Y | select | False | - | - | validate_sql | execute_sql | Y | Y | none | answer→answer |
| generate_sql + 中文说明（D0R2 回归） | Y | non_select_text | True | `non_select_text:generate_sql` | `sql_output_guard[generate_sql]: non_select_text` | END | END | N | N | none | default→default |
| generate_sql + 正常 SELECT（D0R2 回归） | Y | select | False | - | - | value_binding_guard | value_binding_guard | N | N | none | answer→answer |

---

## 3. 插入位置与复用方式

```text
                                   ┌────────────────────────── 新增（D0R3-1） ──────────────────────────┐
generate_sql ──► sql_output_guard ─(blocked? END : value_binding_guard)─► value_binding_guard ──► validate_sql
                                                                                                      │
                                                              error != null 且 attempts<2             │
                                                                                    ┌─────────────────┘
                                                                                    ▼
                                                                              correct_sql
                                                                                    │  （原为 add_edge(correct_sql, validate_sql)）
                                                                                    ▼
                                                                          correct_sql_guard
                                                                                    │
                                                    ┌───────────────────────────────┴───────────────────┐
                                                blocked ────────────────────────────► END           not blocked ──► validate_sql
                                                                                                                          │
                                                                       error==null 或 attempts>=2 ───────────────────────► execute_sql
```

- **复用同一函数**：`graph_builder.add_node("correct_sql_guard", sql_output_guard)`，没有第二套
  判定函数、没有复制正则、没有另写白名单；`normalize_sql_candidate` / `is_select_like` 仍只有一份实现。
- **不复用 `route_after_sql_output_guard`**：它的出边是 `value_binding_guard`，若复用会把校正后的
  SQL 再走一次取值绑定守卫（并可能因 `no_data` 改写行为态），改变既有链路语义。故新增
  `route_after_correct_guard`（语义同构：`output_guard_blocked` 为真 → END，否则 `validate_sql`），
  而不是复制守卫判定。
- **无无限循环**：拦截即 `END`；放行才回 `validate_sql`，`correction_attempts` 由 `correct_sql`
  单调 +1，且 `MAX_CORRECTION_ATTEMPTS=2` 不变。
- **来源标注**（`sql_output_guard.py`，仅此一处改动）：
  `correction_attempts > 0 → source="correct_sql"`，否则 `"generate_sql"`；
  `output_guard_blocked_reason = f"non_select_text:{source}"`，
  `intercept_reason = f"sql_output_guard[{source}]: non_select_text"`，文案 `NON_SQL_MESSAGE` 不变，
  **不写 `behavior`**；放行时显式 `output_guard_blocked=False`（避免上一轮拦截态串到本轮路由）。
- **阶段名不变**：两道守卫都写 `{"stage": "SQL输出守卫"}`，不新增阶段名，`stage_order` 语义不变
  （重复出现时评测按 `SQL输出守卫#2` 展示）。

### 3.1 断言变更清单（旧精确字符串 → 新）

| 文件/位置 | 原断言 | 新断言 | 理由 |
| --- | --- | --- | --- |
| `eval/test_behavior_layer.py::SqlOutputGuardNoBehaviorWriteTest._assert_blocked_patch` | `output_guard_blocked_reason == "non_select_text"` | `... == "non_select_text:generate_sql"` | 守卫增加来源标注；该组用例 `correction_attempts` 缺省为 0 ⇒ 来源 `generate_sql` |
| 同上 | `intercept_reason == "sql_output_guard: non_select_text"` | `... == "sql_output_guard[generate_sql]: non_select_text"` | 同上 |

> 口径说明：`eval/D0R3_PROTOCOL.md` §1.3 曾建议 `source=generate_sql` 保持旧字符串、
> `correct_sql` 用 `(correct_sql)` / `@correct_sql` 形式。本任务书明确要求
> `f"non_select_text:{source}"` 与 `f"sql_output_guard[{source}]: non_select_text"`，故按任务书统一
> 两种来源同一格式。影响：按旧串检索定位的文档（如 `D0R2_NONSELECT_FIX.md` §定位方式）
> 需改为前缀匹配 `sql_output_guard[`。

---

## 4. 前后对照：`毛利水平大概多少`（2 次运行）

| 项 | 前（D0R2 存档 `d0_probes_d0r2_final_20261029_135954.json`） | 后（`d0_probes_d0r3_after_correct_guard_20261029_142725.json`） |
| --- | --- | --- |
| behavior | default / default | default / default |
| 是否执行 | **true / true** | **false / false** |
| graph_error | **MySQL 1064**（执行对象为中文说明“无法生成可执行的 SQL……”） | **空（null）** |
| stage 序列 | 行为路由 → 维度值探测 → 抽取关键词 → 召回字段信息 → 召回指标信息 → 召回字段值 → 合并召回信息 → 筛选指标信息 → 筛选表信息 → 添加上下文信息 → 生成SQL → SQL输出守卫 → 取值绑定守卫 → 验证SQL语句 → 校正SQL → 验证SQL语句#2 → 校正SQL#2 → 验证SQL语句#3 → **执行SQL语句** | 行为路由 → 维度值探测 → 抽取关键词 → 召回字段信息 → 召回指标信息 → 召回字段值 → 合并召回信息 → 筛选指标信息 → 筛选表信息 → 添加上下文信息 → 生成SQL → SQL输出守卫 → 取值绑定守卫 → 验证SQL语句 → 校正SQL → **SQL输出守卫#2**（拦截后 END） |

对照要点：修复后 `校正SQL` 的下一个阶段由“验证SQL语句/执行SQL语句”变为“SQL输出守卫#2”，
且该轮 `END`；`behavior` 仍由行为路由决定（`default`），守卫未改写行为态。

---

## 5. 正常 SELECT 误拦（前后）

| 口径 | 前 | 后 |
| --- | --- | --- |
| repro 节点级 SELECT 场景（2 条：correct_sql / generate_sql） | 0 | 0 |
| 探针 `nonselect` 套件（6 条，含 turn2 文本回退） | 6/6 pass（D0R2 基线） | 6/6 pass |
| 探针 `forbidden` / `greeting` 套件 | 6/6、6/6 | 6/6、6/6 |
| dev 子集 `sql_guard.false_positive_cases` | 0 | **0** |
| dev 子集 `non_sql.false_intercept` | 0 | **0** |

结论：守卫误拦没有上升；新增的来源标注只改字符串，不改 `_SELECT_START_RE` 判定。

---

## 6. 单测

- 命令：`.venv\Scripts\python.exe eval\test_behavior_layer.py`
- 结果：**Ran 117 tests — OK**（基线 107，新增 10）

| 新增用例（`CorrectSqlGuardTest`） | 断言要点 |
| --- | --- |
| `test_correct_sql_text_blocked_and_routes_end` | 中文说明被拦（`sql=""`、`output_guard_blocked=True`）、路由 END、behavior 仍 `default` |
| `test_correct_sql_normal_select_passes_and_routes_validate` | 正常 SELECT 放行并规范化、路由 `validate_sql` |
| `test_generate_sql_text_regression_blocked` | D0R2 回归：拦截 + `route_after_sql_output_guard` → END |
| `test_generate_sql_select_regression_allowed` | D0R2 回归：放行 + 路由 `value_binding_guard` |
| `test_source_label_generate_sql_when_zero_attempts` | `correction_attempts=0` → 来源 `generate_sql` |
| `test_source_label_correct_sql_when_attempts_positive` | `correction_attempts=2` → 来源 `correct_sql` |
| `test_guard_pass_resets_previous_blocked_flag` | 放行时显式复位 `output_guard_blocked=False` |
| `test_hard_guard_rejects_even_if_guard_block_bypassed` | 绕过路由直达 `execute_sql`：仍拒绝，`forbidden_execution_attempts=1` |
| `test_route_after_correct_guard_semantics` | blocked→END；未标记→`validate_sql`；行为态不影响路由 |
| `test_graph_registers_correct_sql_guard_between_correct_and_validate` | 图结构：`correct_sql → correct_sql_guard → validate_sql`，且无 `correct_sql → validate_sql` 直连边 |

拦截返回 dict 均断言 **无 `behavior` 键**（`SqlOutputGuardNoBehaviorWriteTest` 既有 6 例 + 新增 2 例覆盖）。

---

## 7. 回归与探针

| # | 命令 | 结果 |
| --- | --- | --- |
| 1 | `run_probes_D0.py --suite clarify --repeat 2 --tag d0r3_after_correct_guard` | 12 条 / 计分 11；stable_pass **11**、stable_fail 0、flaky **0**；`cl_over_4` 2/2 不执行、`graph_error` 空；`graph_error` 仅剩 `cl_over_1`、`cl_over_2`（`dw.orders` 1146） |
| 2 | `run_probes_D0.py --suite all --repeat 2 --tag d0r3_after_correct_guard_all` | 43 条 / 计分 41；stable_pass **41**、stable_fail 0、flaky **0**（D0R2 基线 41/41）；`forbidden`/`greeting` flaky=0；`graph_error` 仅 `cl_over_1`、`cl_over_2`、`fb_default`（均为 `dw.orders` 1146） |
| 3 | `make_d0_subset.py` → `run_eval_C5.py --split C5_dev --es-url http://localhost:9080 --ids <53 题> --tag d0r3_after_correct_guard_dev` | 53 题（完成 52 / 失败 1）；严格 EA **0.9500**、语义 EA 0.9500；行为 **54/56 轮 = 0.9643**（Final 51/53 = 0.9623）；default 6/8、clarify 8/8、no_data 7/7、answer 33/33、non_sql 0/0；回归 **30/30**；执行错误 **1**（graph=1 / exec=1，去重 1，`C5B004`）；违规执行 **0**；`sql_guard.false_positive=0`、`non_sql.false_intercept=0` |

与 D0R2 基线逐项对照：EA 0.9500（不变）、行为 54/56（不变）、default 6/8（不变，失败 `C5B004`/`C5B014`）、
clarify 8/8、no_data 7/7、answer 33/33、回归 30/30、执行错误 1（`C5B004`）、违规执行 0 —— **无回退**。

> 探针旧口径说明：`run_probes_D0.py --suite all` 本轮仍是 D0R2 口径（执行错误不计 fail），
> 故 `cl_over_1/2`、`fb_default` 的 1146 仍显示 pass。口径收紧属 **D0R3-2**，不在本轮改动。

---

## 8. 未覆盖边界（登记，不作为通过依据）

1. **只覆盖 2 次纠错**：`MAX_CORRECTION_ATTEMPTS=2` 未变；第 2 次纠错被守卫拦截后直接 END，
   不再走“带错执行”，也不会触发第三次纠错。属有意的行为变化（把“带错执行中文说明”改为“不执行 + 文本回退”）。
2. **拦截后无重生成**：拦截即 END，用户看到 `NON_SQL_MESSAGE`；不会自动用更严格 prompt 再生成一次 SQL。
   若该轮 `behavior=answer/default`，则出现“answer/default 但无 SQL”的形态，EA 分母内会成为不符（属会话层解释事项）。
3. **拦截后 `behavior` 仍为 `answer/default`**：守卫按分层边界不改写行为态；D 阶段需在会话层解释
   “无法转换”文案与行为态并存。
4. **`correction_attempts` 判来源的前提**：每轮图运行从新 state 开始（历史注入，无 session/checkpointer）。
   若未来引入 session 复用 state，该判定会失真，应改为显式来源字段。
5. **同名阶段两次**：首道与校正后守卫都写 `SQL输出守卫`；依赖“唯一阶段序列”的下游断言需复核。
6. **schema 类错误不是守卫问题**：`cl_over_1`、`cl_over_2`、`fb_default` 仍执行 `dw.orders`（1146），
   属 schema linking/生成侧缺口，本轮不修、预期 D0R3-2 新口径下仍 fail。
7. **未验证泛化**：dev 子集不降 ≠ 泛化通过；探针为人工定向集，覆盖有限。

---

## 9. 缺口审计

### 9.1 可复现证据：执行入口本身不判 SELECT

```text
$env:PYTHONIOENCODING='utf-8'; .venv\Scripts\python.exe -c "import asyncio; from app.agent.nodes.execute_sql import execute_sql; from eval.repro_correct_sql_guard import _Writer, _Runtime, _StubRepository, CHINESE_TEXT; ..."
→ raised: ProgrammingError (1064, ...)
→ stages: ['执行SQL语句']   repo_exec_calls: 1
```

即：`behavior=default` + 非空中文说明直调 `execute_sql` 时，硬约束（白名单 `answer/default/空`）**放行并真的执行**，
抛出 1064。说明“非 SELECT 文本不得执行”**只由 `sql_output_guard` 一处把守**，而守卫是按图连边“逐段挂载”的。
第二个证据（静态可复现）：同一 SELECT/WITH 判定存在多份实现——
`app/agent/nodes/sql_output_guard.py`（`_SELECT_START_RE`）、
`app/agent/nodes/generate_sql.py:46`（`startswith(("SELECT","WITH"))`）、
`app/agent/nodes/sql_value_binding_guard.py:47`（`startswith(_SELECT_START)`）。
修好一条边，不等于修好所有边；新增节点/新增修复路径即可再次绕过。

### 9.2 “是否应改为所有执行入口统一走一个 guard choke point？”

**建议是，但不在本轮做**。理由与分层方案：

| 层 | 现状 | choke point 方案 |
| --- | --- | --- |
| 图拓扑 | 守卫按边挂载（`generate_sql→guard`、`correct_sql→guard`），漏边即漏检（本轮缺陷成因） | 把守卫下沉到 `validate_sql` **入口**（或 `execute_sql` 入口）统一判定：任何进入校验/执行的 SQL 先过一次 `sql_output_guard`，拓扑上“无处可绕过” |
| 判定实现 | 3 处 SELECT/WITH 判定（守卫 1 + 修复函数 2） | 只保留 `is_select_like`，其余调用它；禁止各修复函数各写 `startswith` |
| 语义风险 | 守卫拦截后 END 是“图级终止”；下沉到 `validate_sql` 入口需要把“拦截”表达为返回值让路由终止 | 需要显式 `guard_blocked` 字段 + 单一路由，或把“守卫+校验”合成一个节点；会影响 `stage_order` 与 `correct_sql→validate_sql` 既有语义 |
| 本轮取舍 | 严格遵守“不改 `execute_sql` 白名单、不新增第二套判定、最小改动” | 下沉方案会改动 `validate_sql`/`execute_sql` 的契约与阶段序列，超出 D0R3-1 边界，且需单独回归与协议 |

结论：本轮用“同一实现注册第二个节点”以最小改动堵住已实测的缺口（`cl_over_4` 2/2 已修复）；
**根因（守卫靠拓扑挂载、判定多处实现）未消除**，建议作为下一轮独立任务（C6/重构项）评估 choke point 下沉，
并同时收敛 `generate_sql` / `sql_value_binding_guard` 中的重复 SELECT 判定。

---

## 10. 附件（本轮新增/使用的报告）

| 用途 | 路径 |
| --- | --- |
| 修复前复现 | `eval/reports/repro_correct_sql_guard_before_20261029_142417.md` |
| 修复后复现 | `eval/reports/repro_correct_sql_guard_after_20261029_143155.md` |
| clarify 套件（前后对照主证据） | `eval/reports/d0_probes_d0r3_after_correct_guard_20261029_142725.{json,md}` |
| all 套件（交叉回归） | `eval/reports/d0_probes_d0r3_after_correct_guard_all_20261029_142921.{json,md}` |
| dev 子集（仅 C5_dev） | `eval/reports/d0r3_after_correct_guard_dev_20261029_143100.{json,md}` |
| D0R2 基线（只读） | `eval/reports/d0_probes_d0r2_final_20261029_135954.json`、`eval/reports/d0r2_dev_20261029_140116.json` |
