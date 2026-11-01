# D2-2 可观测性三层

- 完成时间：2026-10-29
- 代码目录：`E:\Project\ai_product\xiangmu2zu\6_agentwenjiaoxitong\3_code\data-agent\data-agent`
- 范围：新增结构化日志埋点 + 只读聚合报告；**不改判定逻辑、不改返回值语义、不改 prompts/conf/runner/数据集/split/版本锁/holdout/`add_context.py`/`daily_gate.py`**
- 未运行任何 holdout（`holdout_run=False`）

---

## 1. 变更文件

| 类型 | 文件 | 内容 |
| --- | --- | --- |
| 新增 | `app/agent/observability.py` | `emit` / `elapsed_ms` / `classify_error` / `redact_text`，纯辅助、无副作用、内部 try/except |
| 新增 | `eval/d2_metrics_report.py` | 读 dev60 报告 + 可选探针报告，聚合三层指标，输出 `eval/reports/d2_metrics_<ts>.json/.md` |
| 新增 | `eval/D2_OBSERVABILITY.md` | 本文件 |
| 埋点 | `app/agent/nodes/behavior_router.py` | 节点开始/结束 |
| 埋点 | `app/agent/nodes/generate_sql.py` | 节点开始/结束（含重生成 retry 标记） |
| 埋点 | `app/agent/nodes/sql_output_guard.py` | 节点开始/结束（含 `output_guard_blocked`、拦截原因、来源） |
| 埋点 | `app/agent/nodes/sql_value_binding_guard.py` | 节点开始/结束（含 missing / repaired） |
| 埋点 | `app/agent/nodes/validate_sql.py` | 节点开始/结束（含 error_code） |
| 埋点 | `app/agent/nodes/correct_sql.py` | 节点开始/结束（含 attempt） |
| 埋点 | `app/agent/nodes/execute_sql.py` | 节点开始/结束 + `db_exec`（DB 执行耗时、行数） |
| 埋点 | `app/agent/nodes/no_data_check.py` | 节点开始/结束（含 no_data / bound_values） |

> 埋点调用全部经过 `emit` 内部 try/except；即使日志 sink 抛异常也不会影响节点返回值。

---

## 2. 日志字段字典

固定字段（每条都存在，缺失写 `null`）：

| 字段 | 类型 | 语义 | 示例 |
| --- | --- | --- | --- |
| `ts` | str | 本地时区 ISO 时间（毫秒） | `2026-10-29T16:39:12.628+08:00` |
| `event` | str | 事件名：`node_start` / `node_end` / `db_exec` | `node_end` |
| `trace_id` | str/null | 复用 `request_id_ctx_var`（评测时为 `eval_C5` / `d0_probes`） | `eval_C5` |
| `step_id` | str/null | 稳定步骤名：`behavior_router` / `generate_sql` / `sql_guard` / `value_guard` / `validate_sql` / `correct_sql` / `execute_sql` / `no_data_check` | `generate_sql` |
| `tool_name` | str/null | 节点/工具名（DB 调用为 `dw_mysql_repository.execute_sql`） | `generate_sql` |
| `error_code` | str/null | `classify_error` 结果：`db_syntax_error` / `db_schema_error` / `db_connection_error` / `llm_error` / `llm_rate_limit` / `llm_server_error` / `graph_error` / `guard_block` / `no_data` / `unclassified_error` | `guard_block` |
| `behavior` | str/null | 当前/结果行为态 | `answer` |
| `output_guard_blocked` | bool/null | 是否被 SQL 输出守卫/执行入口拦截 | `true` |

常用扩展字段：

| 字段 | 出现事件 | 语义 |
| --- | --- | --- |
| `duration_ms` | `node_end` / `db_exec` | 节点耗时 / DB 执行耗时（ms） |
| `status` | 全部 | `ok` / `blocked` / `error` / `degraded` |
| `sql` | 生成/守卫/执行/校正 | **脱敏对象**：`{len, head, sha256_12}` |
| `source` | `sql_guard` | `generate_sql` / `correct_sql` |
| `guard_reason` / `retryable` / `retries` | `sql_guard` / `execute_sql` | 拦截原因与自愈状态 |
| `guard_violations` / `guard_repaired` / `guard_rejected` | `generate_sql` | 输出列守卫结果 |
| `retry` | `generate_sql` | 是否守卫拦截后的重生成 |
| `candidates` / `bound_values` / `missing` / `no_data` / `combo_empty` | `no_data_check` / `value_guard` | 取值探测/绑定计数 |
| `row_count` | `db_exec` | 结果行数（**不输出结果行内容**） |
| `forbidden_execution_attempts` | `execute_sql` | 行为态禁执行计数 |

---

## 3. 脱敏规则

1. **SQL / 问题文本**：只输出
   - `len`：原文长度；
   - `head`：截断前 **80 字符**，其中中文/CJK 与全角字符逐字符替换为 `*`；
   - `sha256_12`：全文 sha256 前 12 位（可关联同一条 SQL，但不可还原）。
2. **连接串 / 密钥**：`emit` 对字符串字段再做一次正则清洗，`mysql://`、`postgres://`、`redis://` 等连接串与 `api_key=`、`password=`、`token=`、`bearer` 形态统一替换为 `***`。
3. **不输出**：数据库连接串、`conf/app_config.yaml` 中的 `llm.api_key` 明文、完整结果行、完整提问文本。
4. 例：`SELECT product_name FROM dim_product WHERE category = '手机数码'` → `{"len": 60, "head": "SELECT product_name FROM dim_product WHERE category = '****'", "sha256_12": "0a88b349374b"}`。

---

## 4. 三层指标清单与查询方式

### 4.1 基础设施层

| 指标 | 定义 | 查询方式（字段/文件） |
| --- | --- | --- |
| 端到端 P50/P95/P99 | 每轮延迟分位数 | `cases[].turns[].latency_ms`；单轮缺省回退 `cases[].latency_ms` |
| 分阶段耗时 | 每个 stage 相邻事件差值 | `cases[].turns[].stage_ms` |
| DB 执行耗时 | `执行SQL语句` 阶段 | `cases[].turns[].stage_ms["执行SQL语句"]`；日志侧 `event=db_exec.duration_ms` |
| 错误率 graph/validation/exec | 错误轮次 ÷ 总轮次 | `summary.errors.{graph_error_turns,validation_error_turns,predicted_exec_error_turns}` ÷ `total_turns` |
| 吞吐 queries/s | 完成题数 ÷ 评测耗时 | `meta.duration_s` + `summary.total`；日志侧按时间窗计数（在线） |

### 4.2 LLM 层

| 指标 | 定义 | 查询方式（字段/文件） |
| --- | --- | --- |
| in / out / total token | 合计与每题均值 | `summary.tokens.{input_total,output_total,total_total}`、`cases[].tokens.*` |
| 每会话 token | 单题 in/out/total | `cases[].tokens.*` 按题聚合（一题=一会话） |
| 每会话成本 | `in/1e6×价 + out/1e6×价`；未配置单价则为 `null` | 报告 `meta.pricing`；本仓库 `conf/app_config.yaml` **无** `llm.pricing` |
| 分节点 token | 生成/路由/校正占比 | `summary.tokens.by_category` |
| TTFT | **proxy**：`stage_ms["生成SQL"]` 分位数 | `cases[].turns[].stage_ms["生成SQL"]` |
| Provider 错误率 | **proxy**：`graph_error` 文本命中 provider/timeout/429/5xx | `turns[].graph_error` |

### 4.3 Agent 行为层

| 指标 | 定义 | 查询方式（字段/文件） |
| --- | --- | --- |
| 每会话步数分布 | 每轮 stage 数直方图 | `turns[].stage_order` 长度；日志侧 `node_start` 条数 |
| 工具调用成功率 | 轮次无错误占比（节点级需日志） | `turns[].{graph_error,validation_error,predicted_exec_error}`；日志 `node_end.status` / `db_exec.status` |
| 会话结束原因 | 终态 behavior、最后阶段 | `cases[].final_behavior`、`turns[].stage_order[-1]` |
| 任务成功率 | 严格/语义 EA、行为符合率 | `summary.{strict_ea,semantic_ea,behavior_rate_turns,behavior_case.rate}` |
| `forbidden_execution_attempts` | 行为态禁执行次数 | `summary.errors.forbidden_execution_turns`、`turns[].forbidden_execution`；探针 `forbidden_attempts` |
| `output_guard_blocked` | 守卫/入口拦截轮次 | **代理**：`turns[].intercept_reason` 含 `sql_output_guard[...]` |
| `answer_empty_sql` | `answer` 且空 SQL/未执行 | 报告未原生暴露；由 `eval/d2_answer_empty_check.py::analyze` 复算 |

> 聚合入口：`eval/d2_metrics_report.py`，表格每行均带“查询方式”列。

---

## 5. 成本口径

- **币种**：`CNY`（占位；单价未配置）。
- **单价来源**：`meta.pricing`（运行时注入）；当前报告 `meta.pricing` 缺失，`conf/app_config.yaml` 也无 `llm.pricing` 字段。
- **结论**：`total_cost=null`、`cost_per_session=null`；只输出 token 与相对成本。
- **相对成本**：按 `summary.tokens.by_category.total_tokens_mean × 题数` 的 token 占比；
  本次 dev60：`generate_sql=0.9754`、`correct_sql=0.0246`，其余节点 0。
- **禁止**：硬编码未注明来源/抓取日期的单价；若后续接入真实单价，必须在 `meta.pricing` 同时写
  `currency` 与 `source_url/date`。

---

## 6. TTFT proxy 说明

- 现行链路 `prompt | llm | StrOutputParser` 一次拿完整字符串，**没有逐 token 首包时间**。
- 因此用 `stage_ms["生成SQL"]` 作 proxy，它包含 schema 渲染、provider 排队、生成与解析，
  是“生成阶段总耗时”，**不是严格 TTFT**。
- 本次 dev60（n=41）：P50 `894.2ms`、P95 `1230.4ms`、P99 `1410.6ms`（proxy）。
- 若需真实 TTFT，需在 `app/agent/llm.py` 接入 streaming callback 并记录首个增量时间；本轮未授权修改该文件。

---

## 7. 验证与埋点前后 dev60 diff

### 7.1 单测

```text
.venv\Scripts\python.exe eval\test_behavior_layer.py
Ran 153 tests in 0.222s
OK
```

### 7.2 dev60（各 1 次，无 holdout）

| 报告 | 文件 | 时间 | 耗时 |
| --- | --- | --- | --- |
| 埋点前（D2-3） | `eval/reports/d2_schema_fix_dev_20261029_162646.json` | 16:25:40–16:26:46 | 65.29s |
| 埋点后（D2-2） | `eval/reports/d2_obs_dev_20261029_164018.json` | 16:39:10–16:40:18 | 68.1s |

逐题 diff（按 `id` 对齐，60/60 题号一致）：

| 字段 | 差异数 | 结论 |
| --- | --- | --- |
| `behavior` | **0** | 一致 |
| `final_behavior` | **0** | 一致 |
| `strict_ea` | **0** | 一致 |
| `failure_type` | **0** | 一致 |
| 逐轮 `behavior/expected_behavior/failure_type/strict_ea` | **0** | 一致 |
| `final_predicted_sql` | 18/60 | 文本不同（LLM 非确定性），**EA 与行为全部相同**，属允许差异 |

两轮核心指标（完全一致）：

| 指标 | 埋点前 | 埋点后 |
| --- | --- | --- |
| 严格 / 语义 EA | 0.9750 / 0.9750（40 轮） | 0.9750 / 0.9750（40 轮） |
| 行为符合率（逐轮） | 62/63 = 0.9841 | 62/63 = 0.9841 |
| 行为符合率（Final/题） | 59/60 = 0.9833 | 59/60 = 0.9833 |
| default | 7/8（失败 `C5B014#1`） | 7/8（失败 `C5B014#1`） |
| clarify / no_data / non_sql | 8/8 / 7/7 / 7/7 | 8/8 / 7/7 / 7/7 |
| 回归 30 题 | 严格 EA 1.0 / 行为 1.0 | 严格 EA 1.0 / 行为 1.0 |
| 违规执行 / 执行错误 / 误拦 | 0 / 0 / 0 | 0 / 0 / 0 |

> `default` 的 6/8 说法以报告为准：本轮两报告均为 **7/8**（`C5B014#1` 默认口径结果差异）。

### 7.3 探针（`--repeat 2`，全 5 套）

| 指标 | 值 |
| --- | --- |
| 总数 / 计分 / 记录不判 | 43 / 41 / 2 |
| 新口径通过 / 失败 | **41 / 0**（pass_rate=1.0） |
| stable_pass / stable_fail / flaky | 41 / **0** / **0** |
| 执行错误探针 | 0 |
| 报告 | `eval/reports/d0_probes_d2_obs_probes_20261029_164216.json` |

### 7.4 三层指标报告（真实生成）

| 文件 | 内容 |
| --- | --- |
| `eval/reports/d2_metrics_20261029_164223.json` | 三层聚合原始数据 |
| `eval/reports/d2_metrics_20261029_164223.md` | 三层表格（每行带“查询方式”） |

三个抽样数字（证明三层都能查）：

- 基础设施：P99 = **3068.7ms**（逐轮）、DB 执行 P99 = 4.5ms、吞吐 0.881 题/s；
- LLM：总 token = **48136**（in 46078 / out 2058），每题 802.3；
- Agent：任务成功率严格 EA = **0.9750**，工具调用成功率 1.0000（63/63），`forbidden=0`。

### 7.5 日志样例（3 条，均为单行 JSON）

> 文件 `logs/app.log` 中每行前缀是 loguru 的 `时间 | 级别 | request_id | 模块`，其后是单行 JSON；文件 sink 无 ANSI 色码。

样例 1：`generate_sql` 结束（SQL 已脱敏）

```json
{"ts": "2026-10-29T16:39:12.628+08:00", "event": "node_end", "trace_id": "eval_C5", "step_id": "generate_sql", "tool_name": "generate_sql", "error_code": null, "behavior": "answer", "output_guard_blocked": null, "duration_ms": 972.9, "status": "ok", "retry": false, "sql": {"len": 60, "head": "SELECT product_name FROM dim_product WHERE category = '****'", "sha256_12": "0a88b349374b"}, "guard_violations": 0, "guard_repaired": false, "guard_rejected": null}
```

样例 2：`sql_guard` 拦截（`output_guard_blocked=true`，中文已脱敏）

```json
{"ts": "2026-10-29T16:41:21.517+08:00", "event": "node_end", "trace_id": "d0_probes", "step_id": "sql_guard", "tool_name": "sql_output_guard", "error_code": "guard_block", "behavior": "answer", "output_guard_blocked": true, "duration_ms": 0.3, "status": "blocked", "source": "generate_sql", "guard_reason": "non_select_text", "retryable": true, "retries": 0, "sql": {"len": 84, "head": "****“***”************************************** SQL ****************************", "sha256_12": "f7f4cf8e9abc"}}
```

样例 3：DB 执行（只记耗时与行数，不记结果内容）

```json
{"ts": "2026-10-29T16:40:49.928+08:00", "event": "db_exec", "trace_id": "d0_probes", "step_id": "execute_sql", "tool_name": "dw_mysql_repository.execute_sql", "error_code": null, "behavior": "answer", "output_guard_blocked": false, "duration_ms": 1.4, "status": "ok", "row_count": 1}
```

字段检查：三条均含固定字段 `ts / trace_id / step_id / tool_name / error_code / behavior / output_guard_blocked`；
无连接串、无 `api_key`、无结果行内容、无完整中文问题。

---

## 8. 埋点对 P99 的影响（前后 ms）

**日志量（dev60 实测）**：结构化日志 **679 行 / 259,681 字节（约 254KB）**，
平均 **10.8 行/轮、4,123 字节/轮**（`logs/app.log` 中 `request_id - eval_C5` + `app.agent.observability:emit` 计数）。

**单条成本（微基准）**：500 条 `emit` 共 36.2ms → **0.0724ms/条、442 字节/行**（含 loguru 格式化 + 控制台/文件 sink）。

**推算开销**：679 × 0.0724 ≈ **49.2ms / 63 轮 ≈ 0.78ms/轮**，占本轮 mean 1127.0ms 的 **0.069%**。

**P99 前后**：

| 口径 | 埋点前 | 埋点后 | 差值 |
| --- | --- | --- | --- |
| 逐轮 P99（metrics 报告） | 3315.7ms | **3068.7ms** | **-247.0ms（-7.45%）** |
| 报告 summary（题级） P99 | 3891.5ms | 3642.7ms | -248.8ms |
| 逐轮 P50 / P95 | 1203.8 / 2200.5ms | 1245.4 / 2566.3ms | +41.6 / +366.2ms |

**结论**：P99 **下降约 247ms**，不是埋点带来的；日志开销 <1ms/轮，被 LLM 非确定性波动完全淹没
（同轮 P95 +366ms、LLM 调用 41→42 次）。埋点本身**不构成 P99 风险**。

---

## 9. 未覆盖

1. **评测侧 gold SQL 执行不计**：`run_eval_C5.py` 的 gold 执行（`gold_rows`）不在本报告延迟/错误/成本口径内，避免把“评测器开销”算进服务延迟。
2. **无真实流量吞吐**：`queries_per_s` 是离线单次串行基准（0.881 题/s），不是生产 QPS；线上需按日志时间窗聚合。
3. **Provider 错误率是 proxy**：用 `graph_error` 文本匹配，不是 provider 原始错误码；429/5xx 未单独埋点。
4. **节点级工具成功率**：报告只到轮次级；节点级需从 `node_end.status` / `db_exec.status` 日志聚合。
5. **`output_guard_blocked` / `answer_empty_sql`**：报告不原生暴露，分别用 `intercept_reason` 代理与 D2-1 后处理复算。
6. **TTFT**：无逐 token 首包时间，仅为生成阶段耗时 proxy。
7. **真实成本**：无单价，只有 token 与相对占比。

---

## 10. 缺口审计（含证据）

### 10.1 已确认缺口

| # | 缺口 | 证据 | 影响 |
| --- | --- | --- | --- |
| G1 | 报告未落 `output_guard_blocked` 字段 | `python -c "import json; d=json.load(open('eval/reports/d2_schema_fix_dev_20261029_162646.json',encoding='utf-8')); print('output_guard_blocked' in d['cases'][0]['turns'][0])"` → `False`；`turns[0].keys()` 中无该键 | 只能用 `intercept_reason` 代理，可能漏计“入口拦截但未写 reason”的边缘轮次 |
| G2 | 无真实单价 / 币种来源 | `conf/app_config.yaml` 的 `llm` 段只有 `model_name`、`api_key`；报告 `meta` 无 `pricing` | 成本只能给 token 与相对占比，不能给金额 SLA |
| G3 | 无逐 token 首包时间 | `app/agent/nodes/generate_sql.py` 使用 `StrOutputParser`（整段返回）；`app/agent/llm.py` 无 streaming callback | TTFT 只能用 `生成SQL` 阶段代理 |
| G4 | Provider 错误无结构化字段 | 报告 `turns[]` 无 `llm.error_class`；`llm.py` 无错误分类 | Provider 错误率只能由 `graph_error` 文本代理，429/5xx 无法分型 |
| G5 | 评测内 `trace_id` 是常量 | `eval/run_eval_C5.py` 中 `request_id_ctx_var.set("eval_C5")`（每轮未重设） | 单次请求可还原链路，但 **60 题共用一个 trace_id**，跨题无法按 trace 切分；线上需按请求设置 |
| G6 | 节点级工具成功率未聚合 | `turns[]` 只有 `graph_error/validation_error/predicted_exec_error`，无 `node.status` | 只能给轮次级成功率；节点级需日志侧聚合 |

### 10.2 回答：可观测性告警应 D3 前还是后？

**结论：字段/错误码/阈值定义与文件级导出必须在 D3 前完成；告警通道接入可放 D3 后、D4（压测与成本）前闭环。**

依据：
- `eval/D_PHASE_PLAN.md`：D2 是 D3 的前置（“没有日志就无法验证容器内行为”），D3 是 D4 的前置；
- D2 门禁要求“单次请求可按 `trace_id` 还原完整链路”和“三层指标均有至少 1 个可视化/导出入口”——本轮的 `d2_metrics_*.json/.md` 与单行 JSON 日志已满足“文件/导出”门槛；
- 但真实告警（Prometheus/Grafana、429/5xx 分型、成本上限）依赖 D4 的并发与成本口径，且 G2/G4 尚未闭环，**不建议**在 D3 前硬接监控系统，否则会告警噪声化；
- 最小 D3 前动作：固定字段字典（本文件 §2）、错误码（§4）、`daily_gate` 继续读报告字段（不改 runner），把 `output_guard_blocked` 代理口径写入值班手册。

### 10.3 回答：日志量对 P99 的影响

- 实测 dev60：679 行 / 254KB；10.8 行/轮、4.1KB/轮；
- 单条 `emit` 0.0724ms；全轮合计约 49.2ms，摊到 63 轮 **0.78ms/轮**，占 mean 1127ms 的 **0.069%**；
- P99 反而从 3315.7ms 降到 3068.7ms（-247ms），与日志量无关，属 LLM 抖动；
- 容量：按 4.1KB/轮，约 **2,400 轮**触及 `logs/app.log` 10MB 轮转；`retention=7 days` 下需在 D3/D4 评估集中式日志与采样（建议对 `node_start` 采样、`node_end`/`db_exec` 全量）。

---

## 11. 复现命令

```powershell
# 单测
.venv\Scripts\python.exe eval\test_behavior_layer.py

# dev60（1 次，无 holdout）
.venv\Scripts\python.exe eval\run_eval_C5.py --split C5_dev --es-url http://localhost:9080 --tag d2_obs_dev

# 五套探针（repeat 2）
.venv\Scripts\python.exe eval\run_probes_D0.py --suite all --repeat 2 --es-url http://localhost:9080 --tag d2_obs_probes

# 三层指标报告
.venv\Scripts\python.exe eval\d2_metrics_report.py `
  --report eval\reports\d2_obs_dev_20261029_164018.json `
  --probes eval\reports\d0_probes_d2_obs_probes_20261029_164216.json
```

---

## 12. 结论

1. 三层指标均有可落地的文件导出：基础设施（延迟/错误/吞吐/DB 耗时）、LLM（token/相对成本/TTFT proxy/Provider 错误 proxy）、Agent（步数直方图/工具成功率/结束原因/EA/违规执行/守卫/空 SQL）。
2. 埋点前后 dev60 **判定字段 0 差异**（`behavior`/`final_behavior`/`strict_ea`/`failure_type` 逐题逐轮均为 0）；18 条 `predicted_sql` 文本差异不影响结果。
3. 探针仍 **41/41**、`stable_fail=0`、`flaky=0`；单测 **153/153**。
4. 日志为单行 JSON、固定字段齐全、SQL/问题已脱敏；日志开销 **0.78ms/轮**，P99 变化被 LLM 抖动淹没。
