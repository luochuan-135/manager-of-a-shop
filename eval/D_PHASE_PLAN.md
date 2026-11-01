# D 阶段计划（D1 已完成，D2 进行中，D3–D5 仅计划、不执行）

- 代码目录：`E:\Project\ai_product\xiangmu2zu\6_agentwenjiaoxitong\3_code\data-agent\data-agent`
- 前置基线：D0R3 收口（dev60 单次 + 探针 `--repeat 2` + D smoke 12/12），见 `eval/D0R3_SUMMARY.md`
- 总原则：**holdout 全部永久只读、零运行**；每轮只允许“本轮的输入 → 本轮的产出 → 本轮门禁”，**不得跳轮**；
  任何一轮门禁不满足，下一轮不得开工（不允许“先做着、回头补门禁”）。
- 本轮（D1）只做门禁固化与计划书；D2 起才动 `app/`、`docker/` 等非评测资产。

---

## 总览

| 轮次 | 主题 | 状态 | 一句话 |
| --- | --- | --- | --- |
| D1 | 每日门禁固化 | **已完成** | 一条命令跑 smoke 12 + 探针 43，红/黄/绿可判定、可入日报 |
| D2 | 可观测性 + 执行链路收口 + schema 缩表 + 3 日门禁 | **进行中（D2-1/2/3 完成；D2-4 1/3 天）** | 三层指标 + `trace_id` + 结构化日志；守卫下沉、answer-空口径、schema 缩表；`daily_gate` 3 个自然日（Day1 完成，Day2/3 待跑） |
| D3 | 部署与容器化 | 计划 | Docker Compose、环境变量分离（ES 9080 为临时映射，必须固化说明）、启动自检 fail-fast、健康检查 |
| D4 | 压测与成本 | 计划 | 20 并发 / P99 / 千次调用成本 / 供应商降级 / 成本上限告警 |
| D5 | 文档与面试讲稿 | 计划 | 选型/踩坑/权衡/指标一页纸 + 可复现实验脚本清单 |

依赖关系：**D2 是 D3 的前置（没有日志就无法验证容器内行为）；D3 是 D4 的前置（没有可重复部署就无法压测）；D5 收口全部轮次**。

---

## D1 每日门禁固化（本轮完成）

### 输入（前置条件）

| # | 输入 | 证据 |
| --- | --- | --- |
| 1 | D0R3 收口通过（带 3 条登记项） | `eval/D0R3_SUMMARY.md` §5.7 |
| 2 | 固定 smoke 12 条及基线 | `C5B003,C5B009,C5B018,C5B022,C5B033,C5B038,C5B046,C5B051,Q007,Q020,Q002,Q017`；`eval/reports/d0r3_smoke_20261029_145005.json` 12/12 |
| 3 | 五套探针 43 条（计分 41）新口径基线 | `eval/reports/d0_probes_d0r3_final_20261029_144924.json`（38/41=0.9268，flaky 0） |
| 4 | 已知稳定失败 3 条 | `cl_over_1`、`cl_over_2`、`fb_default`（`Table 'dw.orders' doesn't exist`，1146） |
| 5 | 既有 runner 可复用、不改内部函数 | `eval/run_eval_C5.py`（`--split C5_dev --ids`）、`eval/run_probes_D0.py`（`--suite all --repeat 2`） |

### 产出（文件 / 指标）

| 文件 | 说明 |
| --- | --- |
| `eval/daily_gate.py` | 一条命令调度两次子进程 + 解析最新 JSON + 红/黄/绿判定 + 写报告 |
| `eval/reports/daily_gate_<ts>.json` | 含 smoke 逐条、探针分套件、判定、退出码、命令、耗时、`holdout_run=false` |
| `eval/DAILY_GATE.md` | 目的、命令、规则表、登记表、归因流程、示例输出 |
| `eval/D_PHASE_PLAN.md` | 本文件 |
| `eval/C6_PLAN.md` | C6 计划（本轮不启动实现） |

指标：smoke 通过数 / 执行错误数 / 违规执行数；探针每套件 `stable_pass / stable_fail / flaky`、`stable_pass_rate`、`flaky_rate`、分档与 `suite_trust`；KNOWN_FAILS 命中与未登记项。

### 门禁（不满足不进 D2）

1. `eval/daily_gate.py` 无参数可运行，退出码语义正确（绿 0 / 红 1 / 黄 0 且打印 `[YELLOW]`）。
2. 首次实跑（`--tag daily_gate_d0r3`）判定为 **绿或黄**；若红，必须完成**只读归因**并登记，**不得据结果改码**。
3. smoke 12 条全过；探针 `forbidden` / `greeting` 两套 `flaky=0`；任一套件 `flaky_rate ≤ 0.05`。
4. `stable_fail` 集合与 `KNOWN_FAILS` 完全一致（无未登记项）。
5. 报告 `holdout_run=false`，且未新增/改写任何 holdout 报告。
6. 未修改 `app/`、`prompts/*`、`conf/app_config.yaml`、两个 runner、探针 jsonl、C5 数据集/split/协议、B/C/C5 版本锁。

---

## D2 可观测性（D2-1/2/3 完成；D2-4 进行中 1/3 天）

### 完成状态（2026-10-29 收口）

| 批次 | 主题 | 状态 | 关键结果 |
| --- | --- | --- | --- |
| D2-1 | 执行链路收口（守卫下沉 + 混合文本位置感知 + answer-空 SQL + 失败自愈重生成 ≤1 次） | **完成** | dev EA 0.9750、行为 62/63、执行错误 0、违规 0、误拦 0；直调入口被拦；answer-空后处理 0 |
| D2-2 | 可观测性三层（基础设施 / LLM / Agent） | **完成** | `app/agent/observability.py` + 9 节点埋点 + `eval/d2_metrics_report.py`；埋点前后 dev60 判定字段 diff 0 |
| D2-3 | schema 幻觉与缩表 | **完成** | `add_context` 星型核心补齐；`KNOWN_FAILS` 3→0；探针 38→41；dev EA 0.9500→0.9750 |
| D2-4 | `daily_gate` 3 个自然日 | **进行中（1/3 天）** | Day1（2026-10-29）**green / exit 0**、smoke 12/12、探针 41/0/0；Day2/Day3 **待跑** |
| D2-5 | 收口（dev60 + 探针 + smoke + 汇总） | **完成** | 见 `eval/D2_SUMMARY.md`；三跑零 holdout；9 文件冻结 sha 跑后未变 |

- 3 天台账：`eval/D2_DAILY_GATE_3DAYS.md`；Day1 摘要：`eval/reports/D2_DAY1_摘要.md`
- **D2-4 未跑满 3 个自然日 → D2 整体不得宣布完成**，D3 不得以“D2 已通过”为由开工。

### 输入（前置条件）

- D1 门禁固化并首次实跑通过（绿/黄）。
- 现有结构：`app/agent/graph.py`（节点与阶段）、`app/core/context.py`（`request_id_ctx_var`）、`app/clients/*`。
- 已定义的阶段名（`stage_order`：如 `验证SQL语句`、`执行SQL语句`、`校正SQL`、`SQL输出守卫`）可直接作为埋点锚点。

### 产出（文件 / 指标）

1. **三层指标**：
   - 路由层：behavior 分布、规则命中 vs LLM 兜底比例、clarify 过度触发率、误拦截率（target/actual）。
   - SQL 生成层：生成/校正轮数、守卫拦截次数、schema token、上下文表数、失败类型分布。
   - 执行层：执行/未执行、执行错误码（1146/1054/1064 等）、耗时 P50/P95/P99、结果行数。
2. **结构化日志**：JSON Lines，字段固定（`ts`、`trace_id`、`request_id`、`node`、`stage`、`duration_ms`、`behavior`、`sql_hash`、`error_code`、`error_class`），禁止把完整 SQL 明文写入日志（只存 hash + 表名列表）。
3. **`trace_id`**：HTTP 请求 → graph 每轮 → 每次 LLM/DB 调用全链路透传；与现有 `request_id_ctx_var` 复用或映射。
4. **Agent 行为埋点**：每个节点进入/退出、行为路由决策来源、守卫拦截原因、修正轮次。
5. **错误分类看板**：复用 `failure_type` 枚举（`syntax_error` / `schema_linking` / `execution_error` / `guard_false_positive` / `ambiguity_clarification` / `no_data_handling` / `non_sql_intercept` / `false_intercept`），支持按日聚合与告警阈值。

### 门禁（不满足不进 D3）

1. 单次请求可在日志中按 `trace_id` 还原完整链路（人数 ≥ 1 条可复现证据）。
2. 三层指标均有至少 1 个可视化/导出入口（不必上监控系统，文件/接口即可）。
3. **门禁不回退**：D2 合并后 `daily_gate.py` 仍为绿/黄，smoke 12/12，探针 `stable_fail` 集合不变。
4. 日志 PII/敏感信息检查：无完整 SQL 明文、无数据库连接串、无 API Key。
5. 埋点开销：dev60 单次 P99 相对 D0R3 基线（3824.88ms）增幅 ≤ 10%，且为单次噪声可解释范围。

---

## D3 部署与容器化（计划，前置未满足 → 未开工）

### 输入（前置条件）

- **D2 通过**（有结构化日志与健康检查所需指标）。逐条前置（2026-10-29 现状）：

| # | D3 前置 | 状态 |
| --- | --- | --- |
| 1 | D2-1 执行链路收口 | ✅ 完成（`eval/D2_EXEC_CHOKE.md`） |
| 2 | D2-2 可观测性三层 | ✅ 完成（`eval/D2_OBSERVABILITY.md`） |
| 3 | D2-3 schema 缩表 | ✅ 完成（`eval/D2_SCHEMA_FIX.md`；`KNOWN_FAILS` 3→0） |
| 4 | dev60 不退化（EA 0.9750、行为 62/63、回归 30/30、违规 0、误拦 0、执行错误 0） | ✅ 通过（`eval/reports/d2_final_dev_20261029_165301.json`） |
| 5 | 探针 ≥41/41（flaky 0、五套件 healthy） | ✅ 通过（`eval/reports/d0_probes_d2_final_probes_20261029_165439.json`） |
| 6 | smoke 12/12（冻结 sha 跑后未变） | ✅ 通过（`eval/reports/d2_final_smoke_20261029_165459.json`） |
| 7 | **D2-4 `daily_gate` 3 个自然日跑满** | ❌ **未满足（1/3 天：Day1 绿，Day2/Day3 待跑）** |

- **因此：D3 未开工。** 在 Day2/Day3 排期期间，仅允许做**不落地的只读准备**（镜像分层、环境变量清单、`/health`//`/ready` 探测设计、容器内 `daily_gate.py` 调度草案），不得提交 `docker/` 实现，也不得声称“D3 已启动”。
- 现有服务依赖：MySQL（`db_meta` / `db_dw`）、Qdrant、ES（配置为 `localhost:9080`）、Embedding 服务；`conf/app_config.yaml` 为唯一配置源。

### 产出（文件 / 指标）

1. `docker-compose.yml`：应用 + 依赖服务编排；`.env` / `env_file` 承载 **host/port/凭据**，应用镜像内不得硬编码。
2. **环境变量分离**：
   - 配置优先级：环境变量 > `conf/app_config.yaml` 默认值；密钥只走环境变量。
   - **ES 端口 9080 是临时映射，必须固化说明**：`conf/app_config.yaml` 中 `es.port=9080` 与本机端口一致属偶然；容器化后需显式映射（`9080:9200`）或由 `ES_PORT` 覆盖，并在部署文档写明“9080 为本地临时端口，不是 ES 默认端口”。
3. **启动自检 fail-fast**：启动时校验 MySQL/Qdrant/ES/Embedding 连通性与模型可用性，失败即退出非 0，并打印缺失项清单。
4. **健康检查**：`GET /health`（存活）+ `GET /ready`（依赖就绪，含 ES/DB 探测），容器 `HEALTHCHECK` 指向 `/ready`。

### 门禁（不满足不进 D4）

1. `docker compose up` 单命令冷启动成功，`/ready` 返回 200。
2. 容器内跑 `eval/daily_gate.py`（或 smoke 子集）为绿/黄，且 smoke 12/12 —— **不允许“容器里没跑过评测”就交付**。
3. 关停任一依赖（如 ES）时 `/ready` 变 503 且启动自检 fail-fast 生效（有证据）。
4. 镜像/仓库中无明文密钥（扫描通过）；`app/` 业务逻辑除启动自检外零改动。
5. `eval/daily_gate.py` 仍为绿/黄（宿主机与容器内各一次）。

---

## D4 压测与成本（计划）

### 输入（前置条件）

- D3 通过（可重复部署 + 健康检查 + 结构化日志）。
- 明确的压测语料：**只能用 `C5_dev` 与探针**（holdout 永久只读）；压测请求可由 dev 问题重放。

### 产出（文件 / 指标）

1. **20 并发**压测脚本与报告（固定时长、固定语料、固定并发模型）。
2. **P99**：端到端与分阶段（路由/生成/执行）P99，含错误率与超时率。
3. **千次调用成本**：token（in/out）+ LLM 调用次数 → 单价换算，给出“1000 次提问成本”区间。
4. **供应商降级**：LLM 超时 / 429 / 5xx 时的重试、退避、降级文案与兜底行为（不产生违规执行）。
5. **成本上限告警**：单日 token/费用阈值告警（日志或 webhook），超限可自动降级。

### 门禁（不满足不进 D5）

1. 20 并发下：`P99 ≤ 5s`（若超过须给出归因与优化项，不得直接宣布达标）、错误率 ≤ 1%、无违规执行、无误拦截。
2. 千次调用成本有明确计算式与实测 token 来源（可追溯到报告 JSON）。
3. 降级演练至少 3 个场景（超时 / 429 / 连接失败），均有“不违反禁执行与不误拦”的证据。
4. 成本告警可触发（有一次人为触发的证据）。
5. `daily_gate.py` 在压测后仍为绿/黄（压测不得污染数据与环境）。

---

## D5 文档与面试讲稿（计划）

### 输入（前置条件）

- D1–D4 全部通过，报告与门禁记录齐全。

### 产出（文件 / 指标）

1. **一页纸**：技术选型（LangGraph、混合检索、行为路由、守卫链）、踩坑（守卫挂载点、混合文本、1146 schema 幻觉、历史注入 vs 真实会话）、权衡（规则 vs LLM、成本 vs 准确、严格 EA vs 语义 EA）、关键指标（EA、行为分项、flaky、P99、成本）。
2. **可复现实验脚本清单**：每条结论对应一条可执行命令 + 报告文件名 + sha256，禁止“只有结论没有证据”。

### 门禁（不满足不交付）

1. 文档中每个数字都能在 `eval/reports/*.json` 找到出处（抽查 ≥ 5 条，全部可追溯）。
2. 所有命令在干净环境可执行（含 `PYTHONIOENCODING='utf-8'`）。
3. 明确声明 `holdout_run=false`、泛化未验证、dev 单次/探针定向的局限。
4. 与 `DAILY_GATE.md` 的规则表无矛盾（红/黄阈值、KNOWN_FAILS 口径一致）。

---

## 不得跳轮（硬规则）

| 违规形态 | 处理 |
| --- | --- |
| D2 未过门禁就上容器（D3） | 回退到 D2 补门禁；容器化不得作为“绕过日志”的理由 |
| D3 未过门禁就压测（D4） | 压测结论作废；先修可重复部署 |
| 用 holdout 做压测/调参/门禁 | 直接判违规：holdout 永久只读，任何结果不得回写 |
| 门禁红了之后改判定/改登记表来变绿 | 禁止；只能只读归因 + 登记 + 另开修复轮 |
| D5 文档先行、数据后补 | 禁止；文档必须引用既有报告 |

> D1 已完成；**D2 起才允许进入实现**，且每轮开工前须复跑 `eval/daily_gate.py` 确认上一轮未回退。
> 当前进度（2026-10-29）：D2-1/2/3 完成，**D2-4 仅 1/3 天**；D2 未收口 → D3 不得正式开工（仅可做不落地的只读准备）。
