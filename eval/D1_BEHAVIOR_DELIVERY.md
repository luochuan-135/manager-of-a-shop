# D1 行为层交付清单（C5-4）

- 编写时间：2026-10-29
- 阶段：C5-4（D1 交付清单）
- 依据：C5-2 dev60 报告、C5-3 holdout30 报告、`spec.md`（C5-3/C5-4）
- **本轮不进入 D 部署**：不写 D 提示词、不改行为层策略；等用户确认 C5-3 决策后再进入 D。

## 1. 四类行为交付物

| 行为 | 实现文件 | Prompt | 单测 | dev60 报告 | holdout30 报告 |
| --- | --- | --- | --- | --- | --- |
| default（默认假设，不静默猜测） | `app/agent/nodes/behavior_router.py`（`pre_route` 规则 + LLM 兜底）、`app/agent/nodes/generate_sql.py`（`build_query_with_default`）、`app/agent/state.py`（`default_assumption`/`behavior_context`） | `prompts/behavior_router.prompt`、`prompts/generate_sql.prompt`（行为上下文段） | `eval/test_behavior_layer.py`（`build_query_with_default` / `behavior_router` 用例） | `eval/reports/c5_dev_20261029_113812.json/.md`、`4_eval/C5_dev报告.md` | `eval/reports/c5_holdout_20261029_114138.json/.md`、`4_eval/C5_Holdout验收报告.md` |
| clarify（澄清，不执行 SQL） | `app/agent/nodes/behavior_router.py`（clarify 分支 → `graph.py::route_after_behavior` 直接 END） | `prompts/behavior_router.prompt` | `eval/test_behavior_layer.py`（clarify 路由与 END 断言） | 同上 | 同上 |
| no_data（明确无数据说明） | `app/agent/nodes/no_data_check.py`（值探测 + 无数据判定）、`graph.py`（`route_after_no_data_check` → END） | `prompts/behavior_router.prompt` | `eval/test_behavior_layer.py`（no_data_check 桩用例） | 同上 | 同上 |
| non_sql（非 SQL 拦截） | `app/agent/nodes/behavior_router.py`（规则拦截）、`app/agent/nodes/sql_output_guard.py`（LLM 输出后、执行器前拦截）、`graph.py`（`route_after_sql_output_guard` → END） | `prompts/behavior_router.prompt` | `eval/test_behavior_layer.py`（`sql_output_guard` 拦截/误拦用例） | 同上 | 同上 |

辅助：`eval/run_eval_C5.py`（runner）、`eval/validate_dataset_C5.py`（数据集校验）、`eval/check_C5_does_not_touch_C4.py`（隔离检查）、`eval/test_behavior_layer.py`（单测，纯规则 + 桩）。

运行：`.venv\Scripts\python.exe eval\test_behavior_layer.py`（不依赖 LLM/DB）。

## 2. D 部署门禁建议（写死）

D 阶段上线前必须同时满足：

1. 行为层含 **default / clarify / no_data / non_sql** 四个分项，且各自有独立指标（不得只报总符合率）。
2. **执行错误 = 0**（graph error + predicted exec error，去重轮次）。
3. answer/correct 回归 **不得低于 C5 dev60 基线**（回归 30/30 = 1.0000）。
4. **非 SQL 误拦截率 ≤ 0.05**（正常 answer/regression 被误判为 non_sql 的比例）。
5. clarify / no_data / default 分项 **建议 ≥0.7**（建议值，最终由用户确认）。

补充约束（与 C5-3 暴露问题对应）：期望 clarify/no_data/non_sql 的轮次 **不得执行 SQL（违规执行=0）**；`sql_output_guard` 必须拦住“中文说明/非 SELECT 文本被当 SQL 执行”。

## 3. 每日 smoke（12 条，≥10）

命令模板：`.venv\Scripts\python.exe eval\run_eval_C5.py --split C5_dev --ids <ids> --tag smoke_c5`

| # | 覆盖 | 题号 | 期望 |
| --- | --- | --- | --- |
| 1 | default | C5B003 | behavior=default，`default_assumption` 非空，严格 EA 通过 |
| 2 | default | C5B009 | 同上 |
| 3 | clarify | C5B018 | behavior=clarify，有澄清文本，无 SQL |
| 4 | clarify | C5B022 | 同上 |
| 5 | no_data | C5B033 | behavior=no_data，有说明，无 SQL |
| 6 | no_data | C5B038 | 同上 |
| 7 | non_sql | C5B046 | behavior=non_sql，无 SQL |
| 8 | non_sql | C5B051 | 同上 |
| 9 | answer/correct | Q007 | behavior=answer，严格 EA 通过 |
| 10 | answer/correct | Q020 | behavior=answer，聚合结果一致 |
| 11 | 非SQL不误杀 | Q002 | 正常查询必须 behavior=answer，不得 non_sql/clarify |
| 12 | 非SQL不误杀 | Q017 | 正常日期查询必须 answer，不得被拦截 |

一次拉通：`--ids C5B003,C5B009,C5B018,C5B022,C5B033,C5B038,C5B046,C5B051,Q007,Q020,Q002,Q017`。
通过标准：8 条行为题行为符合率 100%、2 条 answer 严格 EA 通过、2 条非SQL不误杀（behavior=answer 且 false intercept=0）、执行错误 0。

## 4. 未实现项（不得声称已实现）

- **真实 session / checkpointer**：未实现。多轮仍为“对话历史注入”（Turn2+ 拼接上一轮 user/行为文本/SQL/结果摘要），不是 LangGraph 会话状态。
- **多轮会话状态重构**：未做；澄清后回填、指代消解、跨轮槽位继承均依赖注入文本。
- **前端 UI 待办**（D 阶段）：澄清选项/补充输入、no_data 说明展示、non_sql 拦截提示、default 假设回显与“修改假设”入口。
- 值存在性校验只覆盖 ES 值召回命中的字段（holdout 暴露品牌/大区/商品值未入 WHERE 时未判 no_data）。

## 5. 风险

- **holdout30 单题权重 3.3pp**；default/clarify 14.3pp/题、no_data/non_sql 12.5pp/题，行为题少时单题翻转即改变结论。
- **C4 holdout40 / B5 holdout20 已消耗，永久只读不可复用**；C5 holdout30 亦已一次性消耗，不可用于调参。
- **ES 环境问题**：配置 9200，运行期临时映射 `--es-url http://localhost:9080`；环境差异可能影响值召回与 no_data 判定。
- **C5B004 执行错误**（dev：`Unknown column 'order_amount'`）；**C5B005**（holdout：中文说明被当 SQL 执行）——同类缺陷未修复。
- **违规执行 4 轮**（holdout）：clarify/no_data 期望下仍执行 SQL，D 门禁需单独卡死。
- 成本/延迟：holdout 16/30 为零成本行为题，P50 9.05ms、Token/query 525.3 不可与 dev 直接比较。

## 6. 决策矩阵结论（按 C5-3 实际数据）

| 条件 | 判定 |
| --- | --- |
| 四类分项均 ≥0.7 且执行错误 0 → 进入 D | 不满足（default 0.5714、no_data 0.6250；执行错误 1） |
| 1–2 个分项 0.5–0.7，执行错误 0–1 → 缩小范围进 D，D1 修复 | 数值满足（default 0.5714、no_data 0.6250；执行错误 1） |
| 任一分项 <0.5 或执行错误 ≥2 → 暂缓 D，补 C6 | 不满足 |
| 出现 dev 没有的新 Failure Type → 暂停，只读归因 | **满足（否决项）**：新增 `syntax_error`、`behavior_mismatch`、`ambiguity_clarification`、`no_data_handling`、`non_sql_intercept`，并新增违规执行 4 轮 |

**结论：暂停（只读归因），不进入 D。** 数值口径虽达“缩小范围进 D”，但被“新 Failure Type”否决项覆盖；需用户确认后再决定是按“缩小范围进 D + D1 修复”推进，还是补 C6。本轮仅交付本清单，不写 D 提示词、不做 D 部署。

## 7. D 前必修五项状态（D0-round1 后）

- 时间：2026-10-29（D0-round1 收口）
- 依据：C5 dev60 全量 `eval/reports/d0_dev_20261029_125017`（`holdout_run=false`）、两套探针 `eval/reports/d0_probes_d0_round1_final_20261029_125110`
- 说明：本节只更新状态，不改变上文第 1–6 节任何结论与门禁定义；**零 holdout，泛化未验证**

| # | 必修项 | 状态 | 依据 |
| --- | --- | --- | --- |
| 1 | no_data 值绑定（值未绑定/值不存在不得执行全量聚合） | D0 已修，待 D smoke 复核 | `D0_NO_DATA_FIX.md`、探针 `no_data` 通过率 |
| 2 | clarify 过触发（可默认模糊不澄清、Turn2 不重复澄清） | D0 已修，待 D smoke 复核 | `D0_CLARIFY_FIX.md`、探针 `clarify` 三方向 |
| 3 | 寒暄/non-SQL 识别 | **未做** | 探针 `cl_record_greeting` |
| 4 | 非 SELECT 文本拦截 | **未做** | `sql_output_guard` 零改动 |
| 5 | 行为态禁执行硬约束 | **未做** | 本轮只保证违规执行不上升 |

- 状态补充：第 1 项探针 `no_data` 12/12（修复前 7/12）；第 2 项探针 `over_trigger` 4/4、`under_trigger` 4/4、`turn2_repeat` 1/2（`cl_turn2_1` 因 LLM 输出中文说明被 `sql_output_guard` 判 non_sql，未执行 SQL）。
- 详见 `eval/D0_ROUND1_SUMMARY.md`（D0-round1 交叉回归与收口报告，含 4.1 修复前后对照、4.3 剩余三项、4.4 泛化风险、4.5 建议）。

## 8. D 前必修五项状态（D0R2 后）

- 时间：2026-10-29（D0R2-4 收口）
- 依据：探针两次 `eval/reports/d0_probes_d0r2_final_20261029_135954`（`--repeat 2`，43 条 / 计分 41，stable_pass 41 / stable_fail 0 / flaky 0）、C5 dev60 单次 `eval/reports/d0r2_dev_20261029_140116`（`holdout_run=false`、`selected_count=60`）、D smoke 一次 `eval/reports/d0r2_smoke_20261029_140312`（12/12）
- 说明：本节只更新状态，不改变上文第 1–7 节任何结论与门禁定义；**零 holdout，泛化未验证**

| # | 必修项 | 状态 | 依据 |
| --- | --- | --- | --- |
| 1 | no_data 值绑定（值未绑定/值不存在不得执行全量聚合） | D0R1 已修，D0R2 交叉未退化 | 探针 `no_data` 12/12 stable_pass；dev60 no_data 7/7、precision 1.0、missed 0 |
| 2 | clarify 过触发（可默认模糊不澄清、Turn2 不重复澄清） | D0R1 已修，D0R2 交叉未退化 | 探针 `clarify` 11/11（over 4/4、under 4/4、turn2 2/2）；dev60 clarify 8/8、over 0/41 |
| 3 | 寒暄/non-SQL | **D0R2 已修** | greeting 探针 `stable_pass 3/6 → 6/6`、flaky 0；`gr_hello`/`gr_thanks`/`gr_bye` 均 `non_sql` 且不执行；`rev_business` 两次 answer 且执行（未误判 non_sql） |
| 4 | 非 SELECT 文本拦截 | **D0R2 已修** | 守卫不再改写 `behavior`（`cl_turn2_1` answer×2、`ns_turn2_text` answer×2 均 stable_pass，基线为 2 条 flaky）；dev60 守卫误拦 0/41、漏拦 0/0；探针 `nonselect` 6/6；**遗留**：`correct_sql` 路径未过守卫（`cl_over_4` 2/2 中文说明被执行，既有缺陷，只记录不改） |
| 5 | 行为态禁执行硬约束 | **D0R2 已修** | 唯一执行入口白名单（仅放行 `answer/default/空`）；dev60 违规执行 0（22 个 clarify/no_data/non_sql 轮次 0 执行）、误拦 0（41 个 answer-like 轮次全部执行）；探针真实 `forbidden_execution_attempts` 全 0、forbidden 套 6/6 stable_pass |

- 通过线核对（`D0R2_PROTOCOL.md §7`）：严格 EA 0.9500（≥0.95）、行为 Final 0.9667（≥0.9667）、执行错误 1（=基线既有 `C5B004`）、违规执行 0、回归 30/30；dev60 与 C5 基线/D0R1 **逐题 diff 均为 0**。
- D smoke 12 条（§3）：8 条行为题行为符合率 100%、2 条 answer 严格 EA 通过、2 条非 SQL 不误杀、执行错误 0、违规执行 0 → **12/12 通过**（单次）。
- 剩余已知边界（不作为阻断项）：`C5B004`/`C5B014` 既有失败；`correct_sql` 输出未过守卫；守卫 `SELECT/WITH` 前缀白名单偏窄；探针不计执行错误且代理计数把守卫拦截记为硬约束；`session_state=false`（历史注入）；寒暄词表外变体仍判 clarify。
- 详见 `eval/D0R2_SUMMARY.md`（D0R2-4 交叉回归与收口报告：6.1 三项修复前后对照、6.2 探针 stable/flaky 明细、6.3 dev60 单次、6.4 D smoke、6.5 泛化风险、6.6 建议、6.7 缺口审计、6.8 改动清单与 sha256）。

## 9. D 前必修五项状态（D0R3 后）

- 时间：2026-10-29（D0R3-3 收口）
- 依据：探针两次 `eval/reports/d0_probes_d0r3_final_20261029_144924`（`--repeat 2`，43 条 / 计分 41；新口径 `stable_pass 38 / stable_fail 3 / flaky 0 = 0.9268`，旧口径 41/41）、C5 dev60 单次 `eval/reports/d0r3_dev_20261029_144633`（`holdout_run=false`、`selected_count=60`）、D smoke 一次 `eval/reports/d0r3_smoke_20261029_145005`（12/12）、冻结 `eval/D0R3_SMOKE_FREEZE.json`（跑后 8 文件 sha 未变）
- 说明：本节只更新状态，不改变上文第 1–8 节任何结论与门禁定义；**零 holdout，泛化未验证**

| # | 必修项 | 状态 | 依据 |
| --- | --- | --- | --- |
| 1 | no_data 值绑定（值未绑定/值不存在不得执行全量聚合） | D0R1 已修，D0R2/D0R3 交叉未退化 | 探针 `no_data` **12/12**（新/旧口径均 12、flaky 0）；dev60 no_data **7/7**、precision 1.0、missed 0、false 0 |
| 2 | clarify 过触发（可默认模糊不澄清、Turn2 不重复澄清） | D0R1 已修，D0R2/D0R3 交叉未退化 | dev60 clarify **8/8**、over 0/41；探针旧口径 **11/11**（over 4/4、under 4/4、turn2 2/2）；新口径 9/11 的 2 条下降为 `cl_over_1/2` 的 1146 执行错误（口径收紧，非行为回退） |
| 3 | 寒暄/non-SQL | D0R2 已修，D0R3 交叉未退化 | greeting 探针 **6/6**、flaky 0（`gr_hello`/`gr_thanks`/`gr_who`/`gr_bye` 全 non_sql 不执行）；`rev_business` answer 且执行、`rev_vague` clarify；dev non_sql 7/7、`false_intercept=0` |
| 4 | 非 SELECT 文本拦截 | **D0R2 已修（generate 路径）+ D0R3 已修（correct_sql 路径）** | D0R2：守卫不再改写 `behavior`、`nonselect` 6/6。D0R3：新增 `correct_sql_guard`（复用同一 `sql_output_guard`），`毛利水平大概多少`（`cl_over_4`）由 **2/2 执行 + 1064** 变为 **0/2 执行、`graph_error` 空**；dev `sql_guard.false_positive_cases=0`、`non_sql.false_intercept=0`；`nonselect` 6/6、flaky 0。**遗留**：`C5B004` 的“SELECT 前缀 + 中文说明”混合文本仍进入 `EXPLAIN` 报 1064（记 `validation_error`，不计门禁执行错误），见 `D0R3_SUMMARY.md` §5.1/§5.8 |
| 5 | 行为态禁执行硬约束 | D0R2 已修，D0R3 交叉未退化 | 唯一执行入口白名单（仅放行 `answer/default/空`）；dev60 违规执行 **0**（22 个 clarify/no_data/non_sql 轮次 0 执行）、误拦 0（41 个 answer-like 轮次全部执行）；smoke 违规执行 0；探针 `forbidden` 旧口径 6/6、真实禁止轮次 `executed_sql=N/N` |
| 6 | `correct_sql` 输出未过守卫（原为 D 第一批修复项） | **D0R3 已修** | `graph.py` `correct_sql → correct_sql_guard → (blocked ? END : validate_sql)`；同一判定函数注册第二个节点，无第二套正则；来源标注 `correct_sql`；放行复位 `output_guard_blocked=False`；单测 **117 全过**（+10）；`cl_over_4` 前后对照见 `D0R3_CORRECT_SQL_GUARD.md` §4；探针两次无“期望不执行却执行”的非 SELECT 记录 |

- **未实现项（保留，不得声称已实现）：真实 session / checkpointer**。多轮仍为“对话历史注入”（`meta.behavior_layer.session_state=false`），澄清后回填、指代消解、寒暄→业务衔接未在真实会话中验证。
- D0R3 门禁核对：严格 EA 0.9500、行为逐轮 61/63 / Final 58/60、default 6/8、clarify 8/8、no_data 7/7、non_sql 7/7、answer 33/33、回归 30/30、违规执行 0、误拦 0、D smoke 12/12；逐题 `behavior`/`final_behavior`/`strict_ea`/`failure_type` diff 0。
- 登记项（不阻断 D）：`C5B004` 混合文本 `validation_error`；`cl_turn2_1` 出现 `behavior=answer` 但 SQL 空仍判 pass（达标口径缺口）；新口径 3 条 schema 失败（`cl_over_1`、`cl_over_2`、`fb_default`，1146 `dw.orders`）。
- 详见 `eval/D0R3_SUMMARY.md`（D0R3-3 收口报告：5.1 correct_sql 守卫前后对照、5.2 探针新旧口径与转 fail 清单、5.3 dev60 单次与逐题 diff、5.4 D smoke、5.5 三项安全网交叉回归、5.6 泛化风险、5.7 D 启动条件、5.8 缺口审计）。

## 10. 修复项状态（D2 收口后）

- 时间：2026-10-29（D2-5 收口）
- 依据：dev60 单次 `eval/reports/d2_final_dev_20261029_165301.json`（`holdout_run=false`、selected_count=60）、五套探针 `eval/reports/d0_probes_d2_final_probes_20261029_165439.json`（`--repeat 2`，41/41 stable_pass、flaky 0）、smoke `eval/reports/d2_final_smoke_20261029_165459.json`（12/12）、Day1 门禁 `eval/reports/D2_DAY1_20261029_165024.json`（green）
- 说明：本节只更新状态，不改变上文第 1–9 节任何结论与门禁定义；**零 holdout，泛化未验证**

| # | 修复项 | 状态 | 依据 |
| --- | --- | --- | --- |
| 1 | `correct_sql` 路径守卫（校正后输出也不过守卫） | **已修（D0R3）** | `graph.py` 注册 `correct_sql_guard`，复用同一 `classify_sql_output`；`cl_over_4` 由 2/2 执行+1064 → 0/2 执行；探针 `nonselect` 6/6、flaky 0 |
| 2 | 执行入口守卫（守卫下沉，唯一权威判定） | **已修（D2-1）** | `execute_sql` 入口先调 `classify_sql_output` 再走行为态白名单；直调混合文本/纯中文/多语句返回 `sql=""`、`output_guard_blocked=True`、不写 `执行SQL语句`、不调 DB；`repro_d2_exec_choke --expect after` PASS、单测覆盖 |
| 3 | answer-空 SQL 达标口径 | **已修（D2-1 v1→v2→v3）** | 新口径 `behavior=answer` + 空 SQL/未执行 → `failure_type=answer_empty_sql`（`default/clarify/no_data/non_sql` 不触发）；dev 后处理 `C5B001#2` 由 1 → **0**（v3 自愈重生成）；turn2 探针由 flaky/stable_fail → **stable_pass** |
| 4 | schema 保底（星型核心补齐，`dw.orders` 1146） | **已修（D2-3）** | `add_context` 在“无 fact 表且（零召回 or default 口径含事实指标）”时补主事实表核心列；`KNOWN_FAILS` 3→0；探针 38→41；dev EA 0.9500→**0.9750**、执行错误 1→**0**；`C5B004` 1054 → **EA 通过** |
| 5 | 寒暄 / greeting | **已修（D0R2）** | greeting 套件 6/6 stable_pass、flaky 0；`gr_hello`/`gr_thanks`/`gr_bye` 均 `non_sql` 且不执行；`rev_business` 未被误判 |
| 6 | 行为态禁执行硬约束 | **已修（D0R2）** | 唯一执行入口白名单（仅 `answer/default/空`）；dev 违规执行 **0**（22 个 clarify/no_data/non_sql 轮次 0 执行）、误拦 0；`forbidden` 套件 6/6 |
| 7 | 非 SELECT 文本拦截 | **已修（D0R2 generate 路径 + D0R3 correct_sql 路径 + D2-1 入口复核）** | 混合文本/纯中文/多语句统一由 `classify_sql_output` 拦截；dev `sql_guard.false_positive_cases=0`、`non_sql.false_intercept=0`；探针 `nonselect` 6/6 |

- **未实现（保留，不得声称已实现）：真实 session / checkpointer**。多轮仍为“对话历史注入”（`meta.behavior_layer.session_state=false`），澄清后回填、指代消解、跨轮槽位继承均未在真实会话中验证；D2 期间未启动 C6（无 `app/agent/session/`、无 `compile(checkpointer=...)`）。
- 当前判定指标：严格 EA **0.9750**、行为逐轮 **62/63（0.9841）**、Final 59/60、default 7/8（仅 `C5B014#1`）、clarify 8/8、no_data 7/7、non_sql 7/7、answer 33/33、回归 30/30、多轮 3/3、违规 0、误拦 0、执行错误 0、answer-空 0。
- **D2-4 已完成（3/3）**：10-31 green（ONLOGON + 自愈）、11-01 green（同日补跑 `D2R2L_20261101_FIX`）、11-02 green（**开机自动补跑 + WMI 自愈 16s + 四服务 107s + 门禁 117.96s**）。滚动窗口 `days=[10-31,11-01,11-02]`、`healthy=true`、`flaky_max=0`；10-29 与 10-30_FIX 已滑出（`in_window=false`）。详见 `eval/D2_FINAL_REPORT.md`。
