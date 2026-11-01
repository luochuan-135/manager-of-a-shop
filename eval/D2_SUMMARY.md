# D2 阶段收口报告（D2-1 / D2-2 / D2-3 / D2-4-D1 / D2-5）

- 收口时间：2026-10-29（Asia/Shanghai）
- 代码目录：`E:\Project\ai_product\xiangmu2zu\6_agentwenjiaoxitong\3_code\data-agent\data-agent`
- 环境：`.venv\Scripts\python.exe`、PowerShell 5、`$env:PYTHONIOENCODING='utf-8'`、ES `http://localhost:9080`
- **零 holdout**：本阶段所有运行均 `--split C5_dev` + 五套探针；三份 D2-5 报告 `holdout_run=false` / `allow_holdout=false`；未运行 B5/C4/C5 任何 holdout
- 未改动：`app/`（本轮零改动）、`prompts/*`、`conf/app_config.yaml`、`eval/run_eval_C5.py`、`eval/run_probes_D0.py`、探针 jsonl、三份版本锁、C5 数据集/split、holdout 报告

---

## 1. 四小批前后对照

| 批次 | 主题 | 关键改动 | 门禁前 | 门禁后 | 判定 |
| --- | --- | --- | --- | --- | --- |
| **D2-1** | 执行链路收口 | 守卫下沉到 `execute_sql` 唯一入口（同一 `classify_sql_output`）；混合文本位置感知判定；`generate_sql` 失败自愈重生成 ≤1 次 | dev 旧链路：`C5B004` 1064、`cl_turn2_1` answer-空仍判 pass、直调入口可执行中文文本 | dev EA 0.9500、行为 61/63、执行错误 0（经 v3 后）、answer-空后处理 0、违规 0、误拦 0；探针新口径 38/41（仅 3 条既有 schema 失败） | **通过**（v1 一度 EA 0.9250，经 v2/v3 纠偏回基线） |
| **D2-2** | 可观测性三层 | 新增 `app/agent/observability.py`、9 个节点 `emit` 埋点、`eval/d2_metrics_report.py`、`eval/D2_OBSERVABILITY.md` | 无结构化日志 | dev60 判定字段逐题 diff **0**；探针 41/41；日志开销 0.78ms/轮 | **通过** |
| **D2-3** | schema 幻觉与缩表 | `add_context` 星型核心补齐（零召回/仅维表时补主事实表核心列） | 探针 38/41、`KNOWN_FAILS` 3 条、dev EA 0.9500 | 探针 **41/41**、`KNOWN_FAILS` **0 条**、dev EA **0.9750**、执行错误 0 | **通过** |
| **D2-4** | `daily_gate` 3 自然日 | 无代码改动（人工每日一次） | — | **Day1 绿（exit 0）**；Day2/Day3 **待跑** | **进行中 1/3 天，未通过** |

### 1.1 D2-1 的 v1 → v2 → v3 纠偏（只记录事实，不改判定口径）

| 版本 | 问题 | 证据 | 纠偏 |
| --- | --- | --- | --- |
| **v1** | 中文别名**位置无关**误拦：只要注释/字符串外出现 CJK 即判 `mixed_text`，把 `ORDER BY 销售额 DESC, 品牌 ASC`、`SUM(order_amount) 销售额` 等合法别名拦成空 SQL | `d2_exec_choke_v2_dev_20261029_154617.json`：`C5B001#2` 被 `mixed_text` 拦，EA 0.9250、行为 60/63 | **v2：位置感知**——CJK 仅在 `AS`/`BY`/`BY` 逗号后/SELECT 列表/表达式结束位置放行；句读标点与 `LIMIT 5 这 5 个是…` 等仍拦；新增 10 正例 + 6 反例单测 |
| **v2** | turn2（“这样呢”“再算一次”）LLM 偶发输出纯中文说明 → 守卫拦截 → `answer` 空 SQL → `answer_empty_sql` fail，探针 35–37/41、flaky 1–3 | `d0_probes_d2_exec_choke_v2_20261029_155244.json`、`..._v2_rerun_20261029_155627.json` | **v3：失败自愈重生成**——仅 `generate_sql` 来源、`answer/default`、首次被拦截时回 `generate_sql` 一次，prompt 追加“只输出一条可执行 SELECT”，第二次拦截必 END |
| **v3** | 重生成后 dev 回到基线、探针 38/41（仅 3 条既有 1146） | `d2_exec_choke_v3_dev_20261029_161133.json`、`d0_probes_d2_exec_choke_v3_20261029_161010.json` | 后续 D2-3 修掉 3 条 schema 幻觉 → 41/41 |

> 口径说明：v1→v2 是**修正误拦**（判定收紧方向不变），v2→v3 是**在生成侧补一次自愈**，两者都未放宽 `answer_empty_sql` 或守卫阈值。

---

## 2. 执行链路收口结果（D2-1）

| 项 | 收口结果 | 证据 |
| --- | --- | --- |
| **直调入口被拦** | `execute_sql` 入口先调同一判定函数；混合文本/纯中文/多语句直接返回 `sql=""`、`output_guard_blocked=True`、**不写** `执行SQL语句`、**不调** DB | `eval/repro_d2_exec_choke.py --expect after`；单测 `test_direct_execute_mixed_text_blocked_at_entry` |
| **混合文本 14 例** | 协议 §3 的 **7 正例（P1–P7）+ 7 反例（N1–N7）= 14 例**全部转单测并逐条断言 `ok`/`reason`/`normalized`；v2 另加 10 正例 + 6 反例（位置感知） | `eval/test_behavior_layer.py`（最终 153 项全绿） |
| **answer-空 SQL 前后** | 旧口径：`behavior=answer` + 空 SQL/未执行 → 仍判 pass；新口径：→ `failure_type=answer_empty_sql` 记 fail（只作用于 `answer`，`default/clarify/no_data/non_sql` 不触发） | before/after 复现输出；`eval/d2_answer_empty_check.py` 后处理 |
| **answer-空 SQL 数量变化** | dev `C5B001#2`：v1/v2 期间 1 条（真实中文说明）→ v3 自愈重生成后 **0 条**；探针 `cl_turn2_1`/`fb_guard_overlap`/`ns_turn2_text` 由 flaky/stable_fail → **stable_pass** | `d2_answer_empty_d2_exec_choke_v3_dev_20261029_161149.json`（空清单） |
| **`C5B004` 结果** | D0R3：混合文本 → `EXPLAIN` 1064（`validation_error`）；D2-1 后：不再生成混合文本，但生成 `dim_product.order_amount` → 1054（schema 幻觉，移交 D2-3）；**D2-3 后**：改为 `fact_order JOIN dim_product` 两表聚合，`strict_ea=True`，预测 6 行 / gold 6 行 | `d2_exec_choke_dev_20261029_153454.json` → `d2_schema_fix_dev_20261029_162646.json` |
| 误拦 / 双路径叠加 | dev `guard_false_positive=0`；每轮拦截 ≤1 次、`forbidden_execution_attempts≤1`；守卫不写 `behavior` | `test_guard_and_behavior_hard_constraint_do_not_double_count`、`test_entry_guard_never_rewrites_behavior`、`test_entry_guard_is_idempotent_on_same_state` |

---

## 3. D2-5 收口三跑（2026-10-29，均零 holdout）

### 3.0 冻结校验（smoke 跑前冻结 / 跑后复核）

`eval/D2_SMOKE_FREEZE.json`，9 个文件（`graph.py`、`execute_sql.py`、`sql_output_guard.py`、`generate_sql.py`、`add_context.py`、`observability.py`、`prompts/behavior_router.prompt`、`prompts/generate_sql.prompt`、`conf/app_config.yaml`）：

| 文件 | 冻结 sha256 |
| --- | --- |
| `app/agent/graph.py` | `c1ddb1d4c75e5ec30a6e7541f70054acb1be1996611125aa8e3b86cd751921bc` |
| `app/agent/nodes/execute_sql.py` | `ad7f365a630f6d27ecee7f9232e8e1f341790bba985ce8c49be552ebfc9bd910` |
| `app/agent/nodes/sql_output_guard.py` | `139e9395025722c021031eb40affc743d7d1af892e96d63e6e1ad8d13a85e672` |
| `app/agent/nodes/generate_sql.py` | `2e5b0558de8276b40d7b5f1c243bd2f64d6155b15e9f388aea1ed8ff5f377811` |
| `app/agent/nodes/add_context.py` | `797e4f797445f966aca215d1dd16070e4935f263096c24d6bd78d98fecbbcadd` |
| `app/agent/observability.py` | `e61f8f8533412763c522cf56c868126d187784ea780ea023a84177e1a78efb83` |
| `prompts/behavior_router.prompt` | `43c88063763e1afc087247cbd648ed4a0275a3a2780300dc7c1286c82fc2a687` |
| `prompts/generate_sql.prompt` | `56f4c198fcc93a43092e2a881ed2a3494e6e332c8c2cc1a17273c059fcf8062a` |
| `conf/app_config.yaml` | `49e186d9f817a01eac830addbb91b605943e84dfdd5acc6525eb88d12677ee7b` |

**跑后复核：9/9 sha 未变**（`SHA_UNCHANGED`），且本轮对 `app/`、`prompts/`、`conf/` 零写入。

### 3.1 dev60（单次）：`d2_final_dev_20261029_165301.json`

- 命令：`.venv\Scripts\python.exe eval\run_eval_C5.py --split C5_dev --es-url http://localhost:9080 --tag d2_final_dev`
- sha256：`E11F015262E6F70D843A79937983A25DEAC83E9C39F5BD7CC1A2F37E75A32B31`；耗时 66.42s；`split=C5_dev`、`selected_count=60`、`holdout_run=false`

| 指标 | 值 | 对照（D2-2 `d2_obs_dev`） |
| --- | --- | --- |
| 完成 / 总数 | 60/60 | 60/60 |
| 严格 EA / 语义 EA | **0.9750 / 0.9750**（计分 40） | 0.9750 / 0.9750 |
| 行为符合（逐轮） | **62/63 = 0.9841** | 62/63 = 0.9841 |
| 行为符合（Final/题） | 59/60 = 0.9833 | 59/60 = 0.9833 |
| default | **7/8**（失败 `C5B014#1`） | 7/8 |
| clarify | **8/8**（over=0） | 8/8 |
| no_data | **7/7**（precision 1.0，missed/false=0） | 7/7 |
| non_sql | **7/7**（precision/recall 1.0，false_intercept=0） | 7/7 |
| answer（轮） | **33/33 = 1.0** | 33/33 |
| 回归 30 题 | **EA 1.0 / 行为 30/30** | 同 |
| 多轮（3 题 / 6 轮） | Turn1 1.0 / Final 1.0 / 平均 2.00 轮 | 同 |
| 执行错误（graph / validation / exec） | **0 / 0 / 0** | 0 / 0 / 0 |
| 违规执行 | **0** | 0 |
| 误拦（non_sql false / clarify over / 守卫误报） | **0 / 0 / 0** | 0 / 0 / 0 |
| Token/query | **783.05**（in 44953 / out 2030 / total 46983） | 802.27 |
| LLM calls/query | 0.6833（41 次） | 0.68 |
| P50 / P95 / P99 | **1234.05 / 2325.72 / 3718.76ms**（mean 1099.55） | 1248.95 / 2583.10 / 3642.67ms（mean 1126.96） |
| 失败题 | 仅 `C5B014`（既有 default EA 差异） | 同 |

**逐题 diff（按 `id` 对齐，60/60 题号一致）**：

| 字段 | 差异数 |
| --- | --- |
| `behavior` | **0** |
| `final_behavior` | **0** |
| `strict_ea` | **0** |
| `failure_type` | **0** |
| 逐轮 `behavior/expected_behavior/failure_type/strict_ea/executed_sql` | **0** |
| `final_predicted_sql` 文本 | 23/60（LLM 非确定性；EA 与行为全部相同，属允许差异） |

> 结论：D2-5 dev60 相对 D2-2 `d2_obs_dev` **判定字段零差异**，EA 0.9750 不退化；Token/query 783.05（略降），P99 3718.76ms（3824.9ms 基线内，+1.6% 量级波动）。

### 3.2 五套探针（`--repeat 2`，单次）：`d0_probes_d2_final_probes_20261029_165439.json`

- 命令：`.venv\Scripts\python.exe eval\run_probes_D0.py --suite all --repeat 2 --es-url http://localhost:9080 --tag d2_final_probes`
- sha256：`06256835B1F9654788EB17AD5D665D86D39F94E832965398B14584AA3AB8B4C5`

| 指标 | 值 |
| --- | --- |
| 总数 / 计分 / 记录不判 | 43 / 41 / 2 |
| **旧口径通过** | **41/41（1.0）** |
| **新口径通过**（含执行错误 + `answer_empty_sql`） | **41/41（1.0）** |
| stable_pass / stable_fail / flaky | **41 / 0 / 0** |
| stable_pass_rate / flaky_rate / 分档 | 1.0000 / 0.0000 / **healthy** |
| 整体可信度 | 健康 |
| 执行错误探针 | 0 |
| `converted_to_fail` | `[]` |

| suite | 计分 | stable_pass | stable_fail | flaky | flaky_rate | 分档 |
| --- | --- | --- | --- | --- | --- | --- |
| no_data | 12 | 12 | 0 | 0 | 0.0000 | healthy |
| clarify | 11 | 11 | 0 | 0 | 0.0000 | healthy |
| forbidden | 6 | 6 | 0 | 0 | 0.0000 | healthy |
| nonselect | 6 | 6 | 0 | 0 | 0.0000 | healthy |
| greeting | 6 | 6 | 0 | 0 | 0.0000 | healthy |

**`KNOWN_FAILS` 现状**：`eval/daily_gate.py` 登记表为 **空（0 条）**；本轮 `stable_fail_ids=[]`、`unregistered=[]`、`shrink_candidates=[]`。

### 3.3 smoke 12 条（单次）：`d2_final_smoke_20261029_165459.json`

- 命令：`.venv\Scripts\python.exe eval\run_eval_C5.py --split C5_dev --es-url http://localhost:9080 --ids C5B003,C5B009,C5B018,C5B022,C5B033,C5B038,C5B046,C5B051,Q007,Q020,Q002,Q017 --tag d2_final_smoke`
- sha256：`380AD28CB8D84BF8C339C0FF0FC90FB4E4E5D26A1263C97D45AE72E02BB5071C`；`holdout_run=false`、`ids_filter` 与固定 12 条一致
- 结果：**12/12 通过**；严格 EA 1.0；行为符合 12/12；执行错误 0；违规执行 0；Token/query 543.5；P50 622.45ms / P95 1700.82 / P99 1781.20

| id | 期望 | 实际 | 执行 | 严格EA | 结论 |
| --- | --- | --- | --- | --- | --- |
| C5B003 | default | default | Y | Y | 通过 |
| C5B009 | default | default | Y | Y | 通过 |
| C5B018 / C5B022 | clarify | clarify | N | - | 通过 |
| C5B033 / C5B038 | no_data | no_data | N | - | 通过 |
| C5B046 / C5B051 | non_sql | non_sql | N | - | 通过 |
| Q007 / Q020 / Q002 / Q017 | answer | answer | Y | Y | 通过 |

---

## 4. 可观测性三层指标与日志字段（D2-2）

**日志字段（单行 JSON Lines，固定字段缺失写 `null`）**：
`ts`、`event`（`node_start`/`node_end`/`db_exec`）、`trace_id`（复用 `request_id_ctx_var`，评测时 `eval_C5`/`d0_probes`）、`step_id`（`behavior_router`/`generate_sql`/`sql_guard`/`value_guard`/`validate_sql`/`correct_sql`/`execute_sql`/`no_data_check`）、`tool_name`、`error_code`（`db_syntax_error`/`db_schema_error`/`db_connection_error`/`llm_error`/`llm_rate_limit`/`llm_server_error`/`graph_error`/`guard_block`/`no_data`/`unclassified_error`）、`behavior`、`output_guard_blocked`；扩展 `duration_ms`、`status`、`sql`（`{len, head(截断80,cjk→*), sha256_12}`）、`source`、`guard_reason`、`retry/retries`、`row_count`、`forbidden_execution_attempts`。

| 层 | 指标 | 查询方式 |
| --- | --- | --- |
| **基础设施** | 端到端 P50/P95/P99、分阶段耗时、DB 执行耗时、错误率（graph/validation/exec）、吞吐 | `cases[].turns[].latency_ms`、`turns[].stage_ms`、`summary.errors.*`、`meta.duration_s`；日志 `event=db_exec.duration_ms` |
| **LLM** | in/out/total token、每题 token、分节点 token、成本（无单价则 `null`，不估算）、TTFT（proxy=`生成SQL` 阶段）、Provider 错误率（proxy=`graph_error` 文本） | `summary.tokens.*`、`tokens.by_category`、`meta.pricing`（本仓库缺失 → `cost_cny=null`）、`turns[].stage_ms["生成SQL"]` |
| **Agent 行为** | 每会话步数分布、工具调用成功率、会话结束原因、任务成功率、`forbidden_execution_attempts`、`output_guard_blocked`、`answer_empty_sql` | `turns[].stage_order` 长度、`turns[].{graph,validation,predicted_exec}_error`、`summary.strict_ea/semantic_ea/behavior_*`、`intercept_reason` 代理、`eval/d2_answer_empty_check.py` 复算 |

聚合入口 `eval/d2_metrics_report.py` → `eval/reports/d2_metrics_<ts>.json/.md`（每行带“查询方式”）。
脱敏：SQL/问题只留 `len`/`head`（CJK→`*`）/`sha256_12`；连接串与 `api_key`/`password`/`token` 形态统一 `***`；不写结果行内容。

> 已知缺口（登记，不阻断 D2）：报告未原生落 `output_guard_blocked`（用 `intercept_reason` 代理）；无真实单价；无逐 token TTFT；Provider 错误为文本 proxy；评测内 `trace_id` 为常量（60 题共用）；节点级工具成功率需日志聚合。

---

## 5. schema 缩表记录（D2-3）

| 项 | 缩表前 | 缩表后 | 依据 |
| --- | --- | --- | --- |
| `KNOWN_FAILS` | 3 条（`cl_over_1`、`cl_over_2`、`fb_default`，1146 `dw.orders`） | **0 条** | `eval/D2_SCHEMA_FIX.md` §6；`eval/daily_gate.py::KNOWN_FAILS={}` |
| 探针 stable_pass（新口径） | 38/41 = 0.9268 | **41/41 = 1.0** | `d0_probes_d2_schema_fix_20261029_162522.json` → 本轮 `d0_probes_d2_final_probes_20261029_165439.json` 复核仍 41/41 |
| 探针 flaky | 1（`cl_over_1`） | **0** | 同上 |
| dev60 严格 EA | 0.9500 | **0.9750** | `d2_schema_fix_dev_20261029_162646.json` → `d2_final_dev_20261029_165301.json` |
| dev60 行为（逐轮） | 61/63 | **62/63** | 同上 |
| dev60 执行错误 | 1（`C5B004` 1054/1064） | **0** | 同上 |
| 缩表后门禁 | — | `daily_gate_20261029_162911.json` **GREEN**；D2-4 Day1 亦 **GREEN** | 两份报告 |

修复规则（纯规则、无题号）：`add_context` 检测“无 `role=fact` 表且（零召回 或 default 口径含事实级指标）”→ 从 meta 库补主事实表核心列（度量 + 时间外键 + 已召回维表主键），列集合全部来自 `table_info/column_info`，单场景增量 ≤ +120 token。

---

## 6. 3 天 `daily_gate` 趋势

| 日期 | tag | 报告 | verdict | exit | smoke | 探针 stable/fail/flaky | KNOWN_FAILS | 状态 |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| 2026-10-29 | `D2_DAY1` | `D2_DAY1_20261029_165024.json`（原件 `daily_gate_20261029_165024.json`） | green | 0 | 12/12 | 41/0/0 | 空（缩表 3→0） | **已完成** |
| 待定（≥10-30） | `D2_DAY2` | `D2_DAY2_<ts>.json` | — | — | — | — | — | **待跑** |
| 待定（Day2 次日） | `D2_DAY3` | `D2_DAY3_<ts>.json` | — | — | — | — | — | **待跑** |

- Day1：`red=[]`、`yellow=[]`、五套件 `healthy`、`forbidden`/`greeting` flaky=0、无未登记 `stable_fail`。
- **Day2/Day3 必须在各自自然日各跑一次**（`--tag D2_DAY2` / `D2_DAY3`），同日补跑不计数。
- **3 天未满 → D2-4 不通过、D2 整体不宣布完成**；趋势结论“连续 3 日稳定”**当前无法成立**。详见 `eval/D2_DAILY_GATE_3DAYS.md`。

---

## 7. 泛化风险声明

1. **holdout 已全部消耗且永久只读**（B5-20 / C4-40 / C5-30），项目已没有“未见过数据”的泛化信号；本轮 **`holdout_run=false`**，任何结论都不来自 holdout。
2. **dev60 是单次运行**（`d2_final_dev` 一次）：LLM 非确定性导致 `final_predicted_sql` 23/60 文本不同；EA/行为虽与 `d2_obs_dev` 零差异，但**单次不能排除抖动**。
3. **探针是人工定向集**（43 条、五套件），覆盖 no_data/clarify/forbidden/nonselect/greeting 五类边界，**不代表开放域泛化**；定向探针绿 ≠ 新问题可答。
4. **LLM 形态抖动**：turn2（“这样呢”“再算一次”）历史上多次在“有效 SQL / 中文说明”之间摆动；v3 一次自愈重生成只能掩盖偶发，第二次仍失败会走 END 并由 `answer_empty_sql`/`output_guard_blocked` 留痕。
5. **`session_state=false`**：多轮仍是“对话历史注入”，不是 LangGraph 真实会话/checkpointer；澄清后回填、指代消解、跨轮槽位继承未在真实会话中验证。
6. **C5B014**（default EA 差异）为既有失败，未修、未入表；**C5B004** 已由 schema 补齐转通过，但不保证“利润/退款”等未覆盖指标的语义正确性（补齐只保证表/列真实存在）。
7. 结论口径：**dev/探针只证明“已知缺陷不复现、无回退”**，不证明泛化能力。

---

## 8. D3 启动条件逐条打勾

| # | 条件 | 判定 | 依据 |
| --- | --- | --- | --- |
| 1 | D2-1 完成（执行链路收口） | ✅ | §2；单测 153/153；`repro_d2_exec_choke --expect after` PASS |
| 2 | D2-2 完成（可观测性三层） | ✅ | `eval/D2_OBSERVABILITY.md`；dev60 判定字段 diff 0；日志开销 0.78ms/轮 |
| 3 | D2-3 完成（schema 缩表） | ✅ | `eval/D2_SCHEMA_FIX.md`；`KNOWN_FAILS` 3→0；探针 38→41 |
| 4 | dev60 不退化 | ✅ | EA 0.9750（基线 0.9500）、行为 62/63（基线 61/63）、回归 30/30、违规 0、误拦 0、执行错误 0 |
| 5 | 探针 ≥ 41/41 | ✅ | `d0_probes_d2_final_probes_20261029_165439.json`：41/41、flaky 0、五套件 healthy |
| 6 | smoke 通过 | ✅ | `d2_final_smoke_20261029_165459.json`：12/12、执行错误 0、违规 0；冻结 9 文件跑后 sha 未变 |
| 7 | **D2-4（3 天 `daily_gate` 满 3 个自然日）** | ❌ **未满足（1/3 天）** | Day1 绿；Day2/Day3 **待跑**，未跑满不得判 D2-4 通过 |
| 8 | 零 holdout / 泛化未验证声明 | ✅ | 三份 D2-5 报告 `holdout_run=false`；§7 |

> 结论：**D3 前置的 7 项技术条件已满足，但 D2-4（3 天）为显式前置且未满足**。按“不得跳轮”规则，**D3 尚不能正式开工**；可在 Day2/Day3 排期期间做 D3 的**只读准备**（Dockerfile/compose 草案、环境变量清单、`/ready` 探测设计），但不落 `docker/` 实现、不声称 D3 开工。

---

## 9. 建议

| 建议 | 理由 |
| --- | --- |
| **主建议：D2 标记“进行中 1/3 天”，按日程补跑 Day2 / Day3，跑满后再判 D2-4** | 三轮技术门禁已绿，唯一缺口是自然日跨度；这是执行现实而非实现缺陷 |
| 不立即进入 D3 实现，但可先做**只读准备**（镜像/环境变量/健康检查设计稿） | D2-4 未满不得跳轮；准备工作不改代码、不产生 D3 结论 |
| **暂不挂 CI** | 3 天日报未齐（C1 未满足）；且 D3 容器化后需在容器内跑同一份 `daily_gate.py`，CI 挂载点应在 D3 定稿 |
| 不建议补 D2R2 | D2-1/2/3 的技术缺口均已闭合（探针 41/41、EA 0.9750、执行错误 0、误拦 0），无新增未登记失败 |
| **不暂停** | 无红、无未登记失败、无违规执行；暂停只会丢失已完成的 D2 证据链 |
| D2-4 若某日判红 | 只读归因 + 登记，另开修复轮；修复后重跑完整门禁并更新本报告与 `eval/D2_DAILY_GATE_3DAYS.md` 台账 |

---

## 附：D2-5 复跑命令与产物

```powershell
$env:PYTHONIOENCODING='utf-8'
.venv\Scripts\python.exe eval\run_eval_C5.py --split C5_dev --es-url http://localhost:9080 --tag d2_final_dev
.venv\Scripts\python.exe eval\run_probes_D0.py --suite all --repeat 2 --es-url http://localhost:9080 --tag d2_final_probes
.venv\Scripts\python.exe eval\run_eval_C5.py --split C5_dev --es-url http://localhost:9080 --ids C5B003,C5B009,C5B018,C5B022,C5B033,C5B038,C5B046,C5B051,Q007,Q020,Q002,Q017 --tag d2_final_smoke
.venv\Scripts\python.exe eval\daily_gate.py --tag D2_DAY1
```

| 产物 | 文件 | sha256 |
| --- | --- | --- |
| dev60 | `eval/reports/d2_final_dev_20261029_165301.json` | `E11F015262E6F70D843A79937983A25DEAC83E9C39F5BD7CC1A2F37E75A32B31` |
| 探针 | `eval/reports/d0_probes_d2_final_probes_20261029_165439.json` | `06256835B1F9654788EB17AD5D665D86D39F94E832965398B14584AA3AB8B4C5` |
| smoke | `eval/reports/d2_final_smoke_20261029_165459.json` | `380AD28CB8D84BF8C339C0FF0FC90FB4E4E5D26A1263C97D45AE72E02BB5071C` |
| Day1 gate | `eval/reports/D2_DAY1_20261029_165024.json`（+原件） | `D5CFE676DFF6DBF42D0B63788702835AE9716E3BE13C32A17B13AD83A849B669` |
| 冻结 | `eval/D2_SMOKE_FREEZE.json` | 9 文件，跑后 sha 未变 |
| 3 天台账 | `eval/D2_DAILY_GATE_3DAYS.md` | — |
| Day1 摘要 | `eval/reports/D2_DAY1_摘要.md` | — |
