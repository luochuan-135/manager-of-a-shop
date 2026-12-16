# 掌柜问数（08-data-agent）面试手册

> 更新：2026-12-15。适用目录：`projects/08-data-agent`（下称「项目根」）。
>
> **2026-12-16 当前状态校正（优先于下文历史数字/历史局限）**：① 鉴权生产默认开启（APP_ENV=prod 缺 JWT_SECRET fail-closed），`QuerySchema.query` 已限 1–2000 字符，SSE error 帧已脱敏为 `error_code/message/request_id`；② `conf/app_config.yaml` 明文 DB 口令已移除，git 历史已重写清理并完成 Gitee 服务端 GC；T01 复扫（`sk-…` 与旧口令/`.env` 跟踪）0 命中，证据见 `eval/reports/prepush_gate_20261216.json`；③ 多轮会话已支持服务端状态（`thread_id` + `X-Thread-ID` + `InMemorySaver` checkpointer + 历史裁剪/时间继承），旧版 `对话历史：` 文本注入仅保留用于冻结 C5 评测兼容；④ CI 已新增 `.github/workflows/ci.yml`（GitHub 镜像 PR/push 执行 `uv sync --frozen --group dev` + `ruff check app main.py` + `pytest eval -q`）；Gitee 侧推送不执行该 GitHub Actions，仅 daily_gate_light 台账校验；⑤ 当前离线单测以 `uv run --frozen pytest eval -q` 最新输出为准（下文 246/299 等是历史快照）；⑥ T11 指标语义表已落地（`metric_info` 扩展 definition/aggregation/default_time_range/dimension_constraints/synonyms/owner 六列 + 12 个完整指标 seed + Qdrant payload/prompt 注入测试）；⑦ L13–L16 证据型爬虫管线已落地（manifest/离线回放/污染检测/契约门禁/外部指标证据），L16 人工复核仍为 `pending_human_review`（见 `eval/crawlers/evidence/external_metric_evidence/HUMAN_REVIEW_TODO.md`）；⑧ T12–T18/T24 已完成：T12 默认语义指标上下文注入（C5 dev60 on/off 均 0.975，默认 ON）；T13 `conflicts.json` 冲突种子接入 clarify + 治理台账 `external_evidence_status` + dev 冲突集 8/8 且 L14 污染检测 0 命中；T14 Wilson 95% CI/细分 failure_type/`code_hash`/`config_hash`/`crawler_manifest_sha256`；T16 `/metrics`（节点 P50/P95、LLM calls/query、tokens/query、guard_block_rate、forbidden_execution_count）+ 结构化日志 span/parent（OTel 可选不硬依赖）；T17 `/readyz` 实时探测（超时/短缓存/503）；T18 Prompt 示例组件 A/B（C5 dev60 baseline 0.9750 vs examples 0.9500、Token +30.7%，未采纳，默认关闭示例）；T24 新未见 holdout v2（EA n=108，Wilson 宽度目标 ≤20pp 最小 n=93，冻结后仅运行一次：strict EA 88/108=0.8148 [0.7312, 0.8768]，行为 141/164=0.8598，执行错误 0/违规 0；见 `eval/reports/c5v2_holdout_20261216_155004.{json,md}` 与 `eval/C5_V2_VERSION_LOCK.json`）；旧 C5 holdout30 保持 `consumed_legacy`（历史 2 次全量 + 1 次定向复测），不再用于新代码正式分数。最终验收记录见 `eval/reports/release_acceptance_20261216.md`。
> **数字口径**：标「本轮实测」的数字是 2026-12-15 在 `D:\develop\Anaconda\Anaconda\envs\kg\python.exe` 上实际跑出来的；
> 标「落盘证据」的数字来自 `eval/reports/`。**2026-12-15 晚已重跑 C5_dev60 + C5_holdout30，见下方 A08-011 更新**；测试与 smoke 仍有样本局限，不等于泛化通过。
>
> **B 波 P0 更新（2026-12-15 晚）**：A08-001 已接入 `sqlglot==30.40.0` AST 只读守卫（拒 `WITH … DELETE/UPDATE`、`INTO OUTFILE`、锁、SLEEP 等）+ execute 最后断言 + MySQL runtime 切 SELECT-only `dataagent_ro` + `SET SESSION TRANSACTION READ ONLY`，`DW_SQL_TIMEOUT_MS` 默认 5000ms；A08-002 部署前端全部 `textContent/createElement` 并移除 `?q=` 自动执行；离线测试 **267 passed**。下文旧描述如「守卫是启发式」「超时默认 0」「无只读账号」以本段为准。
>
> **B10 更新（2026-12-15 晚）**：生产默认启用安全中间件（APP_ENV=prod 默认开启；缺 JWT_SECRET fail-closed），`POST /api/login` 用 APP_API_TOKEN 换短期 JWT；`/api/query`、`/docs`、`/openapi.json` 401→登录→200，限流 429 实测；`QuerySchema.query` 限制 1..2000（strip 后）。离线测试 **283 passed**。
>
> **C 波更新（2026-12-15 晚）**：另修 A08-007 计划任务路径并重新注册（DryRun 通过）、A08-008 评测 ES 默认统一从 `eval/es_config.py` 读取 9200（75 docs）、A08-010 配置/部署/compose 明文 DB 口令改为 env 占位 + gitignored `deploy/.env`/`infra/docker/.env`；离线测试 **286 passed**。
>
> **D02 安全复核**：`/api/login` 增加按客户端 IP 的有界滑动窗口限流（默认 10 次/300s，超限 429+Retry-After；TRUST_PROXY 才采信 XFF；429 不回显 token）；离线测试 **292 passed**。
>
> **A08-011 C5 基线（2026-12-15，N08-001 修复前正式记录）**：dev60 n=60（EA 参与 40）strict EA **39/40 = 0.9750**，行为 62/63，exec_errors 0，违规 0；holdout30 n=30（EA 参与 9）strict EA **6/9 = 0.6667**，行为 28/33，exec_errors 0，违规执行 2。旧 2026-10-29 的 0.9750 只是历史同值基线；该次正式记录以 `eval/reports/c5_dev_20261215_225310.json` / `c5_holdout_20261215_225354.json` 与 `C5_baseline_20261215_summary.md` 为准；holdout 一次性验收，未据它调参。
>
> **N08-001 修复（2026-12-15 晚，基线之后）**：见 `eval/reports/N08_001_diagnosis_20261215.md`。C5B045 的 `no_data_reason` 是数据集金标不是 runtime state；真因是 `behavior_router` 漏抽「小米 14 这款商品」候选（`no_data_check candidates=0`）→ 已加通用商品指示词候选规则 + `no_data_reason` 硬 invariant（`execute_sql` 不执行、返回 no_data+原因）；定向复测 C5B045 变 no_data / 无 SQL / 无 forbidden。C5B017 是 rule 路由质量限制（非 LLM），未加过拟合规则，仍为 default（1 forbidden）。**修复后的正式指标待下一份未见 holdout；上面的 holdout 0.6667 是修复前记录。** 离线测试 **299 passed**。

## 0. 一页数字速查

| 项 | 数值 | 来源 |
|---|---|---|
| 离线单测（本轮实测） | **246 passed, 53 subtests passed**，约 10 秒，无真实 LLM 请求 | `eval/run_tests.py`，2026-12-15 |
| 修复前 kg 环境收集 | 50 passed + **5 个 collection error**（缺 `omegaconf` / `elasticsearch`） | 本轮 `pytest eval --collect-only -q` |
| 补依赖 path 后（改动前） | **220 passed** | 本轮 `PYTHONPATH=.;.venv\Lib\site-packages` |
| 新增聚焦测试 | 17 条取值绑定 + 8 条安全中间件 + 1 条行数上限回归 = 26 | 本轮 |
| 最近一次每日门禁（2026-12-15 落盘） | verdict **green**，exit 0，总耗时 **124.28s**，holdout_run=false | `eval/reports/daily_gate_20261215_222342.json` |
| 同一门禁 smoke | **12/12**，严格 EA 1.0000，语义 EA 1.0000，行为符合率 1.0000 | `eval/reports/D2R2L_20261215_smoke_20261215_222201.json` |
| 同一门禁探针 | 43 条（41 计分 + 2 record_only），**stable_pass 41 / stable_fail 0 / flaky 0**（repeat 2） | `eval/reports/d0_probes_D2R2L_20261215_probes_20261215_222341.json` |
| 最近一次 smoke 质量指标 | P@k **0.9167**、Schema Token **216.8**、Token/query **541.2**、LLM calls **0.50**；latency mean 990.8ms / P50 538.3 / P95 2454.5 / P99 2528.4ms | 同上 smoke 报告 summary |
| C5 dev60 完整基线（2026-12-15 重跑，N08-001 修复前正式记录） | 60/60 完成，EA 参与 40，strict EA **39/40 = 0.9750**，行为逐轮 **62/63 = 0.9841**，执行错误 0 | `eval/reports/c5_dev_20261215_225310.json` |
| C5 holdout30（2026-12-15 一次性验收，修复前正式记录） | 30/30 完成，EA 参与 9，strict EA **6/9 = 0.6667**，行为逐轮 28/33 = 0.8485，执行错误 0，违规执行 2 | `eval/reports/c5_holdout_20261215_225354.json` |
| C5 数据划分 | dev60 + holdout30（共 90 题） | `eval/split_C5_dev_holdout.json` |
| 滚动窗口 | 最近 3 个有效日期 [2026-11-06, 2026-12-01, 2026-12-14]，三个 green，healthy=true，flaky_max=0 | `eval/reports/D2R2L_DAYS.json` |

> 不要混用口径：12 题 smoke 的严格 EA 1.0000 / P95 2.3s 与 dev60 的 0.9750 不是同一个样本；
> 更早文档里的 1.0000 如果来自 12 题 smoke，引用时必须说明是 smoke 而不是 dev60。2026-10-29 的旧 dev60 报告只作历史；12-15 新报告是 N08-001 修复前正式记录（值与旧基线恰好同值）。N08-001 修复后只做 2 题定向诊断，不重算正式分；下一份未见 holdout 才能更新上述数字。

## 1. 一句话定位

**面向电商数据仓库的 Text2SQL 数据问答 Agent**：自然语言问题 → 行为路由 / 元数据召回 / SQL 生成 →
多层确定性守卫 → 只读 SQL 执行 → SSE 分阶段返回。

## 2. 30 秒项目介绍

「我做的是掌柜问数，一个 Text2SQL 的数据问答 Agent。用户在前端输入自然语言问题，后端用 LangGraph
串起行为路由、维度值校验、字段/取值召回、SQL 生成、多层守卫和校验执行，最后用 SSE 把每个阶段推给前端。
它不只是让大模型写一句 SQL：先用规则判断该不该查、能不能查，再拿 MySQL 元数据、Qdrant 向量和
Elasticsearch 取值约束生成；生成的 SQL 还要过 SELECT 白名单、取值绑定、`EXPLAIN` 校验和最多 2 次纠错；
如果都不行就明确告诉用户，不返回错误的聚合。项目有 60 题 dev 集、12 题 smoke 和 43 条探针的每日门禁；
最近一次门禁是 green，12 题 smoke 全过、41 条计分探针 0 flaky。」

## 3. 架构 / 数据流

### 3.1 系统架构（Mermaid）

```mermaid
flowchart LR
  U["浏览器 / curl"] --> N["Nginx :8099<br/>静态前端 + /api/ 同源反代"]
  N --> A["FastAPI main.py :8000<br/>POST /api/query（SSE）"]
  A --> S["ChatService.stream_chat"]
  S --> G["LangGraph StateGraph<br/>17 个节点 + 条件边"]
  G --> DB[("MySQL :13307<br/>meta 元数据 / dw 数仓")]
  G --> ES[("Elasticsearch :9200<br/>字段值索引")]
  G --> Q[("Qdrant :6333<br/>column / metric 向量")]
  G --> T["TEI embedding :8081<br/>bge-large-zh-v1.5"]
  G --> L["DeepSeek LLM<br/>生成 / 修复 / 可选路由"]
  A --> H["/healthz · /readyz · /docs"]
  A -.->|可选 SECURITY_ENABLED=1| SM["SecurityMiddleware<br/>HS256 JWT + 限流"]
```

同一张图的 ASCII 版（面试白板可直接抄）：

```text
浏览器 :8099 → Nginx（同源反代 /api/）→ FastAPI :8000
  → main.py → chat_router.date_query → ChatService.stream_chat → LangGraph
     ├─ behavior_router（规则优先，LLM 兜底）
     ├─ no_data_check → extract_keywords → 三路召回（Qdrant / ES / TEI）
     ├─ merge_retrieved_info → filter_* → add_context（星型核心补齐）
     ├─ generate_sql → sql_output_guard → value_binding_guard
     ├─ validate_sql → correct_sql（≤2 次）→ execute_sql（唯一入口）
     └─ 数据：MySQL meta/dw 13307 · ES 字段值 9200 · Qdrant 6333 · TEI 8081 · DeepSeek
```

### 3.2 LangGraph 状态机（条件边是重点）

```mermaid
flowchart TD
  START([START]) --> BR[behavior_router]
  BR -->|clarify / no_data / non_sql| ENDX([END])
  BR -->|answer / default / needs_value_check| NDC[no_data_check]
  NDC -->|behavior=no_data| ENDX
  NDC -->|通过| EK[extract_keywords]
  EK --> CR[column_recall]
  EK --> VR[value_recall]
  EK --> MR[metric_recall]
  CR --> MG[merge_retrieved_info]
  VR --> MG
  MR --> MG
  MG --> FT[filter_table_info]
  MG --> FM[filter_metric_info]
  FT --> AC[add_context · 星型核心补齐]
  FM --> AC
  AC --> GS[generate_sql]
  GS --> OG[sql_output_guard]
  OG -->|放行| VG[value_binding_guard]
  OG -->|被拦且可重试 ≤1 次| GS
  OG -->|仍被拦| ENDX
  VG -->|behavior=no_data| ENDX
  VG -->|通过| VS[validate_sql · EXPLAIN]
  VS -->|error 为空| EX[execute_sql · 唯一入口]
  VS -->|有 error 且 attempts < 2| CO[correct_sql]
  CO --> CG[correct_sql_guard]
  CG -->|放行| VS
  CG -->|拦截| ENDX
  VS -->|attempts ≥ 2| EX
  EX --> ENDX
```

关键条件边（都在 `app/agent/graph.py`，都是纯函数，可单测）：

- `route_after_behavior`：`clarify / no_data / non_sql` 直接 END；其余先走 `no_data_check`。
- `route_after_no_data_check`：探测成 `no_data` → END；否则 `extract_keywords`。
- `route_after_sql_output_guard`：放行 → `value_binding_guard`；被拦且 behavior ∈ {answer, default}、
  `output_guard_retries == 1` 且未置 `output_guard_retry_done` → 回 `generate_sql`；否则 END。
- `route_after_value_binding`：behavior 变 `no_data` → END；否则 `validate_sql`。
- `route_after_validate`：`error is None` → `execute_sql`；否则若 `correction_attempts < 2` → `correct_sql`；
  到 2 次还错 → 仍去 `execute_sql`（由执行层兜底报错）。
- `route_after_correct_guard`：correct 之后单独一条边：拦截 → END，放行 → 回 `validate_sql`；
  不复用 output guard 的出边，避免多走一次取值绑定守卫。

其他要知道的事实：

- `MAX_CORRECTION_ATTEMPTS = 2`；`sql_output_guard` 同时注册在 `generate_sql` 与 `correct_sql` 之后，
  另有一个节点叫 `correct_sql_guard`，**复用同一个 `sql_output_guard` 实现**。
- **没有摘要/润色节点**：执行后 `execute_sql` 用 `writer({"result": result})` 推结果就结束。
- 默认 `conf/app_config.yaml` 的 ablation 打开了 4 个开关：`skip_metric_recall`、`skip_filter_metric`、
  `skip_keyword_extend`、`skip_filter_table` 都为 true（节点仍在图里，只是 early return）；`skip_value_recall` 仍为 false。
  所以图看着长，实际 LLM 调用被压到很低：最近 smoke 是 **LLM calls 0.50 / 题**。

### 3.3 SSE 事件流

```text
POST /api/query  {"query": "..."}
  → data: {"stage": "行为路由"}
  → …（答案题典型共 15 个 stage，落盘 smoke 的 stage_order 长度就是 15）
  → data: {"stage": "执行SQL语句"}
  → data: {"result": [{"...": 1}]}
```

- `chat_router.date_query` 用 `StreamingResponse(media_type="text/event-stream")`，逐块 `data: {json}\n\n`；
  流内异常会 yield 一个 `{"error": str(e)}` 帧（这是诚实局限，见第 9 节）。
- clarify / no_data / non_sql 的行为会先 `writer({"message": ...})` 再 END；没有 `result`。
- 15 个 stage 的顺序（answer 题）：行为路由 → 维度值探测 → 抽取关键词 → 召回字段信息 → 召回指标信息 →
  召回字段值 → 合并召回信息 → 筛选指标信息 → 筛选表信息 → 添加上下文信息 → 生成SQL → SQL输出守卫 →
  取值绑定守卫 → 验证SQL语句 → 执行SQL语句。被 ablation 跳过的节点也会打自己的 stage。

## 4. 核心模块代码导览（文件 + 函数）

建议读码顺序：`main.py` → `chat_router.py` → `chat_service.py` → `graph.py` → `state.py`/`context.py` →
`behavior_router.py` → `generate_sql.py` + 三个 guard → `validate_sql.py` / `execute_sql.py` → repositories。

| 文件 | 入口（函数） | 一句话 |
|---|---|---|
| `main.py` | 模块级 `app`；`healthz()`、`readyz()`、`swagger_ui_html()` | 挂 `chat_router` + `RequestIDMiddleware` + 可选 Security；`docs_url=None` 自托管离线 Swagger；`/readyz` 只读 `app.state.dependencies`，不重新远程探测 |
| `app/api/routers/chat_router.py` | `date_query()` 里的 `event_stream()` | 输入 `QuerySchema {query: str}`；`StreamingResponse` 逐块发 `data: {...}\n\n`；except → error 帧 |
| `app/service/chat_service.py` | `ChatService.stream_chat()` | 每请求 new `DataAgentState(query=query)` + `DataAgentContext(...)`；`graph.astream(..., stream_mode="custom")` |
| `app/api/deps.py` | `get_dw_session()`…`get_chat_service()` | FastAPI `Depends` 组装 session / repo / embedding / graph |
| `app/agent/graph.py` | `route_after_behavior`、`route_after_no_data_check`、`route_after_sql_output_guard`、`route_after_value_binding`、`route_after_validate`、`route_after_correct_guard`；`graph_builder.compile()` | 编排 17 个节点 + 条件边；`MAX_CORRECTION_ATTEMPTS=2` |
| `app/agent/state.py` / `context.py` | `DataAgentState` / `DataAgentContext` | State：query、keywords、三路召回、table/metric_infos、sql/error、behavior、bound_values、纠错计数；Context：6 个 repo/client 注入 |
| `app/agent/nodes/behavior_router.py` | `pre_route()`、`parse_llm_result()`、`behavior_router()` | 规则优先判 5 类 behavior（另有内部态 needs_value_check）；规则返回 None 才调 LLM，解析失败 fallback answer；同时抽 entity_candidates |
| `app/agent/nodes/no_data_check.py` | `no_data_check()`、`_collect_candidates()`、`build_no_data_message()` | 显式实体取值是否真在维表；存在 → `bound_values`；不存在 → no_data；同维表组合为空只记录不判 no_data；探测异常降级 answer |
| `app/agent/entity_values.py` | `extract_entity_candidates()`、`check_value_binding()`、`_filter_context_text()` | 目录/gazetteer/pattern 三路抽取值；**本轮修复：绑定校验只在 WHERE/HAVING/JOIN ON 过滤上下文里匹配（F-115）** |
| `app/agent/nodes/extract_keywords.py` | `extract_keywords()` | jieba 按词性抽词 + 原句，过滤纯数字 → `keywords` |
| `app/agent/nodes/column_recall.py` | `column_recall()` | Qdrant 字段向量召回（threshold 0.7 / limit 5）；LLM 关键词扩展默认被 ablation 关掉 |
| `app/agent/nodes/metric_recall.py` / `value_recall.py` | `metric_recall()` / `value_recall()` | 指标向量（0.6 / 5，默认 ablation 关）；ES 字段值全文（0.6 / 5，保持开） |
| `app/agent/nodes/merge_retrieved_info.py` | `merge_retrieved_info()`、`_value_table_allowed()` | 合并三路：value → column examples；metric 的 relevant_columns 也进列；补主/外键；value_recall 新维表按关键词门控 |
| `app/agent/nodes/filter_table_info.py` / `filter_metric_info.py` | `filter_table_info()` / `filter_metric_info()` | LLM 筛表 / 筛指标；默认 ablation 关闭（早返回） |
| `app/agent/nodes/add_context.py` | `add_context()`、`ensure_fact_core()`、`needs_fact_backfill()` | 注入 date_info / db_info；上下文没 fact 表时按列、外键、默认口径补「星型核心」 |
| `app/agent/schema_renderer.py` | `render_schema()`、`_render_compact()` | verbose / compact 两种渲染；compact 逐行化、按 `max_examples` 裁例（当前 config：compact、3） |
| `app/agent/nodes/generate_sql.py` | `generate_sql()`、`repair_sql_columns_once()`、`_clean_sql()`、`build_prompt_query()` | PromptTemplate→llm→StrOutputParser；先 `check_sql`，有违规最多修一次（ORDER BY 不变式）；守卫重生成时追加「只输出 SELECT」约束 |
| `app/agent/sql_column_guard.py` | `check_sql()`、`format_violations()`、`normalize_order_by()`、`order_by_preserved()` | 确定性列纪律：select_star、extra_id、missing_name、missing_measure、group_granularity |
| `app/agent/nodes/sql_output_guard.py` | `classify_sql_output()`、`_scan_sql()`、`_has_non_alias_cjk()`、`sql_output_guard()` | 唯一判定纯函数：去围栏 → 首 token 必须 SELECT/WITH → 顶层分号/尾随文本 → 中文只能在别名的合法位置 |
| `app/agent/nodes/sql_value_binding_guard.py` | `sql_value_binding_guard()`、`repair_value_binding_once()` | bound_values 没进过滤上下文 → LLM 修一次 → 还不行：behavior=no_data、sql 清空、不执行、写 message |
| `app/agent/nodes/validate_sql.py` / `correct_sql.py` | `validate_sql()` / `correct_sql()` | `EXPLAIN <sql>`；错误进 error → correct 用错误文本重写 SQL，累计 correction_attempts/history |
| `app/agent/nodes/execute_sql.py` | `execute_sql()` | **唯一执行入口**：先 `classify_sql_output` 复核，再 behavior 白名单（answer/default/空）；拒绝时不写「执行SQL语句」、不调 DB；成功时 `writer({"result": result})` |
| `app/repositories/mysql/dw_mysql_repository.py` | `execute_sql()`、`validate_sql()`、`dimension_value_exists_any()`、`dimension_combination_exists()`、`get_dimension_catalog()` | 参数化维度查询（表/列白名单）；**本轮修：`fetchmany(max_rows+1)` 判定截断**；`DW_SQL_MAX_ROWS` 默认 2000，`DW_SQL_TIMEOUT_MS` 默认 0（关） |
| `app/repositories/mysql/meta_mysql_repository.py` | `get_column_by_id()`、`get_columns_by_table_id()`、`get_tables_by_role()` | 元数据查询，星型核心补全用 |
| `app/core/lifespan.py` | `_check_dependencies()`、`lifespan()` | 启动探测 MySQL×2（SELECT 1）、ES /_cluster/health、Qdrant /collections、TEI /info，单项 2s timeout；失败 RuntimeError；写 app.state.dependencies |
| `app/core/middleware.py` | `RequestIDMiddleware.dispatch()` | X-Request-ID 或 uuid4 → contextvar → response header |
| `app/core/security_middleware.py` | `add_security_middleware()`、`SecurityMiddleware.dispatch()`、`issue_token()`、`verify_token()`、`InMemoryBucket.allow()` | 可选：HS256（标准库 hmac）、401/429、prod 缺 JWT_SECRET 启动报错；prod 的 /docs 也要 token、dev 放行 |
| `app/agent/observability.py` | `emit()`、`redact_text()`、`classify_error()` | 单行 JSON：ts / trace_id / step_id / tool_name / error_code / behavior / output_guard_blocked；中文脱敏、SQL 只留 len/head/hash；埋点异常吞掉 |
| `app/scripts/build_meta_knowledge.py` → `app/service/meta_knowledge_service.py` | `build()`、`MetaKnowledgeService.build_meta_knowledge()` | 建元数据（MySQL meta）+ Qdrant 字段/指标向量 + ES 字段值索引（首次或配置变更后） |
| `eval/run_tests.py`（本轮新增） | `main()` | kg 缺包时把 `.venv` 的 site-packages 补到 sys.path 前面再 `pytest.main`：免安装入口 |
| `eval/daily_gate.py`、`eval/run_eval_C5.py`、`eval/run_probes_D0.py`、`eval/ci_check_reports.py` | 命令行入口 | 每日门禁：12 条 smoke + 43 条探针（repeat 2）→ JSON → 3 日滚动窗口 → 报告 |

## 5. 关键技术决策与权衡（8 条）

### 5.1 用 LangGraph 显式状态机，不把控制流交给自由 Agent

- **做法**：`StateGraph(DataAgentState, context_schema=DataAgentContext)`，17 个节点 + 条件边；
  每个阶段产物显式放 state；依赖通过 `Runtime[DataAgentContext]` 注入，节点是可单测的 async 函数。
- **为什么**：Text2SQL 的典型失败是「不该查却查了」「胡列名」「丢过滤条件」，需要可枚举的边界；
  分支、重试次数、终止条件都是图上的边；前端还能逐节点收 SSE。
- **代价**：节点多，图比单个 prompt 复杂；但默认 ablation 让很多节点 early return，
  最近 smoke 的 LLM calls 是 0.50/题。
- **证据**：`app/agent/graph.py` 的 6 个 `route_after_*` 都是无副作用纯函数；
  `eval/test_behavior_layer.py` 162 条覆盖行为层与路由。

### 5.2 规则优先的行为路由，不确定才让 LLM 兜底

- `pre_route()` 纯函数按固定优先级：空问题 → 写操作/能力/客服/定义等 non_sql → 纯社交 → 多轮接力 →
  真歧义（最高级/比较/口径指代）→ catalog 里未确认取值 → 可默认的模糊问题 → answer/clarify。
  返回 `None` 才调 `_llm_route()`，`parse_llm_result()` 解析失败时 fallback answer。
- **为什么**：clarify/no_data/non_sql 决定「要不要调 LLM、要不要执行 SQL」，必须可回归、可解释。
- **代价**：词表规则对新说法会误判（新黑话/新句式）。所以用 dev60 行为分项 + 43 条探针（clarify、
  no_data、greeting、nonselect、forbidden 等）做回归。
- **证据**：最新 smoke `behavior_rate_turns=1.0000`，`router calls=0.00`（12 题都走规则，没调路由 LLM）。

### 5.3 默认 4 个消融开关：用「少调 LLM 也能答」换延迟和成本

- 默认 `conf/app_config.yaml`：`skip_metric_recall=true`、`skip_filter_metric=true`、
  `skip_keyword_extend=true`、`skip_filter_table=true`；`skip_value_recall` 仍是 false。
- **为什么**：逐项 ablation 后，指标召回、LLM 筛表、关键词扩展的边际收益不抵额外 LLM 调用；
  留下的是字段向量召回 + 字段值 ES + 精简 schema。
- **代价**：少了指标语义提示，更依赖 prompt 与默认口径；`add_context.ensure_fact_core` 的星型核心补齐用来
  兜底「零召回 / 默认口径落到 fact 指标」的题。
- **证据**：最新 smoke `Token/query 544.2`、`LLM calls 0.50`、`P@k 0.9167`；开关全部在
  `conf/app_config.yaml` 的 `ablation` 段，可一键回放完整链路。
- **话术**：被问「多阶段是不是浪费」时可以答：「流程能力都在，默认参数是 ablation 后的瘦身版，
  评测记录在 eval/reports 的历史消融报告里。」

### 5.4 多层确定性守卫 + 唯一执行入口（LLM 不直接碰 DB）

- 守卫顺序：
  1. `sql_column_guard.check_sql()`：SELECT 列表纪律（`select_star`、`extra_id`、`missing_name`、
     `missing_measure`、`group_granularity`）；有违规让 LLM 修一次，ORDER BY 的键/顺序改了就不采纳；
  2. `sql_output_guard.classify_sql_output()`：去围栏 → 首 token 必须 SELECT/WITH → 顶层分号后的
     非空 → 中文句读 → CJK 只允许出现在合法别名位置；
  3. `sql_value_binding_guard`：问题里的显式实体值必须出现在 SQL 的过滤上下文；
  4. `execute_sql` 入口：同一 `classify_sql_output` 再复核 + behavior 白名单（仅 answer/default/空）。
     被拒时不写「执行SQL语句」、不调 DB。
- **为什么**：prompt 不是安全边界。判定写成纯函数，在 generate 后、correct 后、execute 前各卡一次，
  任何路径都逃不过。
- **代价**：都是正则/字符串启发式，不是真正 SQL 解析器；例如 `WHERE 1=1 OR brand='华为'` 这样的
  语义绕过仍可能骗过。真安全要靠只读 DB 账号、SQL 分析器、限流与超时——这些未全部落地（见第 9 节）。

### 5.5 「值必须真实存在，而且真的绑定到过滤条件」

- `behavior_router` 用 `extract_entity_candidates()` 抽显式实体（catalog 命中 must_bind / gazetteer / pattern）；
  `no_data_check()` 用白名单 `DIMENSION_TARGETS` 的 `(表,列)` 做参数化 `lower(col)=lower(:value)` 查询：
  任一值查不到 → `behavior=no_data`；多个值的同维表组合为空只记录 flag；探测异常降级 answer 并记 `probe_error`。
- 存在的值进 `bound_values`。`sql_value_binding_guard` 看 SQL 有没有绑定它；没有 → `repair_value_binding`
  prompt 修一次 → 还不行 → `behavior=no_data` + message + 清空 sql，**绝不执行**。
- **本轮修复 F-115**：旧 `check_value_binding()` 对整条 SQL 做子串匹配，取值只出现在 SELECT 别名、注释、
  ORDER BY 里也算「已绑定」，可能放行全量聚合。新 `_filter_context_text()` 先**等长掩码**注释/字符串，
  再按括号深度找 WHERE / HAVING / JOIN … ON 子句，只在过滤上下文里匹配；子查询的 WHERE 也会覆盖。
- **代价**：多几次 DB 查询；更保守（如只在 CASE WHEN 里出现的值会被判未绑定）；仍是启发式。
- **证据**：新增 17 条边界测试；用落盘 47 条有 SQL 的轮次（smoke 6 + dev60 41）做新旧判定对比 0 差异。

### 5.6 Schema 压缩 + 星型核心补齐

- `schema_renderer.render_schema(mode="compact", max_examples=3)`：不再 `str(table_infos)`；
  一行表、一行列（name:type:role description | 别名 | 示例）；最新 smoke 平均 `Schema Token 216.8`。
- 同时 `add_context.ensure_fact_core()` 兜底：上下文没有 fact 表且（表上下文为空 / 默认口径含金额、数量、
  订单等 fact 指标）时，从 meta 库挑 fact 表并选「外键 + 度量列 + 时间列」，给已召回维表补主键，
  防止 LLM 编 `orders` 或在维表上聚合 `order_amount`。
- **代价**：examples 被裁剪可能丢取值；value_recall 会把 ES 命中的值 append 进 examples；配置能切回 verbose。
- **证据**：`app/agent/schema_renderer.py` 8 条单测；`eval/test_behavior_layer.py` 里 add_context 相关测试。

### 5.7 有界自愈：只给有限次机会，流程永远终止

- `validate_sql()` 用 `EXPLAIN` 验证；有错且 `correction_attempts < 2` → `correct_sql()`（带错误信息）→
  `correct_sql_guard` → 回 validate；2 次后仍错 → 仍去 execute（DB 会报错，SSE 有 error 帧，图内不会死循环）。
- `sql_output_guard` 被拦：只有 answer/default 且来自 generate 路径，才有一次重生成机会
  （`output_guard_retries` + `output_guard_retry_done` 双字段）；correct 来源或已重试则 END。
- **为什么**：LLM 纠错通常 1-2 次有效；无限重试烧钱且不可控；计数也让测试可断言。
- **代价**：2 次还错只能报错；`EXPLAIN` 不等价于执行（可能漏运行时错误）。

### 5.8 可运维工程骨架：fail-fast、可观测、每日门禁（+ 可选鉴权）

- `app/core/lifespan.py` 启动自检 5 个依赖（MySQL×2、ES、Qdrant、TEI，单项 2s）→ 任一失败 `RuntimeError`
  进程退出（配合 compose restart）；`/readyz` 只返回启动时 `app.state.dependencies` 快照，不再远程探测。
- `observability.emit()`：单行 JSON 固定字段 `ts/trace_id/step_id/tool_name/error_code/behavior/`
  `output_guard_blocked`；`RequestIDMiddleware` 用 contextvar 串 request_id；`redact_text()` 只留 len/head/sha，
  `classify_error()` 固定错误码；埋点内部全部 try/except，绝不改业务。
- `eval/daily_gate.py`：固定 12 条 smoke + `run_probes_D0.py --suite all --repeat 2`；同日去重、
  invalidated / counts_toward_window、最近 3 个有效日期的 rolling window；报告 JSON 落 `eval/reports/`。
  最近一次 green，125.36s。
- 安全：可选 `SecurityMiddleware`（`SECURITY_ENABLED=1` 才挂）；HS256 用标准库 hmac；401/429；
  prod 缺 `JWT_SECRET` 直接 raise；prod 下 docs 也要 token，dev 放行。**默认关闭**以兼容
  `run/verify-all.sh` 的无 token 验收。本轮补了 8 条安全单测。
- **代价**：`readyz` 不是实时探测；日志还没有 metrics/tracing；每日门禁依赖本机 schtasks，云端 CI 历史记录是
  DEFERRED（Gitee/GitHub 当时不可用）。

## 6. 面试官可能追问的 17 个问题 + 可背诵回答

### Q1. 用一句话讲清：这个项目和「直接让 LLM 写一条 SQL」的区别？

**答**：差在「约束和可验收」。直接生成只有一个 prompt，出错不可见；我们是行为路由先决定该不该查、
要不要澄清（clarify）、是不是 no_data / 非 SQL；然后用元数据召回把表、列、值约束住，生成后过 SELECT 白名单、
取值绑定和 `EXPLAIN` 校验，最多 2 次纠错，失败就明确说不能答，不把错误聚合当结果。每一个决定都是图上的
一条边或一个纯函数，可以单测、可以回放。最近一次 12 题 smoke 全部通过、41 条计分探针 0 flaky。

### Q2. 一次问答多快、多贵？这些数怎么来的？

**答**：以 2026-12-14 的 12 题 smoke 为准（小样本）：mean 769.3ms、P50 510.0ms、P95 2319.5ms、
P99 3444.1ms；Token/query 544.2，LLM calls 0.50/题，Schema Token 216.8。还不是生产 SLA。
能低是因为默认 ablation 关了 metric_recall、filter_metric、keyword_extend、filter_table 四个 LLM 节点，
并且 schema 用 compact 渲染（`schema_renderer.render_schema`）。

### Q3. 行为路由有哪几种行为？规则会不会误伤正常问题？

**答**：面向用户的是 answer、clarify、default、no_data、non_sql，另有内部态 needs_value_check。
`pre_route()` 纯函数按优先级判：写操作等 non_sql → 纯社交 → 多轮接力 → 真歧义（最高级/比较/口径指代）→
目录里没确认过的取值 → 可默认模糊 → answer/clarify。规则返回 None 才 `_llm_route()` 调 LLM 并 `parse_llm_result`
解析，解析失败 fallback answer。误伤风险靠 dev60 行为分项和 43 条探针回归压。最新 smoke 的 router calls = 0.00，
说明这 12 题都靠规则解决了。

### Q4. 怎么保证 LLM 不会生成 DROP、多语句或者解释性文字？

**答**：`sql_output_guard.classify_sql_output()` 是唯一纯函数：去 Markdown 围栏，首 token 必须是 SELECT/WITH；
顶层分号后还有内容就拦；中文句读、非别名位置的 CJK 也拦。它挂在 generate 后、correct 后、`execute_sql` 入口
三处（后两处分别是 `correct_sql_guard` 与 execute 复用的同一实现）。还有 `execute_sql` 的 behavior 白名单：
只有 answer/default（或老链路空）才允许执行，其他 clarify/no_data/non_sql 直接拒绝并记 `forbidden_execution_attempts`。
写操作意图在 behavior router 的 `_WRITE_RE` 就会变 non_sql 的 safety 应答。
**补一句诚实的话**：这仍是启发式，我们不把它当唯一安全边界。

### Q5. 模型把「华为」这个过滤条件写丢了，会返回全量销售吗？

**答**：不会。`no_data_check` 先确认华为这个值在维表里存在，把值记进 `bound_values`；
`sql_value_binding_guard` 发现 SQL 没把它绑定进过滤上下文 → 用 `repair_value_binding` prompt 修一次 →
还不行就 behavior=no_data、清空 sql、写 message，不执行。
本轮我还修了 F-115：旧版 `check_value_binding` 是整条 SQL 子串匹配，别名/注释/ORDER BY 里出现也算绑定，
可能漏网；现在 `_filter_context_text` 先掩码注释与字面量、按括号深度截出 WHERE/HAVING/JOIN ON 才匹配。
补了 17 条边界测试（别名、注释、ORDER BY、子查询 WHERE、ON 等）。

### Q6. 模型编了不存在的列名、表名怎么办？

**答**：上下文只从 meta 库来（`add_context.ensure_fact_core` 的星型核心补齐也只用 meta 的 table/column）；
生成后用 `sql_column_guard.check_sql` 查 SELECT 列表纪律（`select_star`、`extra_id`、`missing_name`、
`missing_measure`、`group_granularity`），命中让 LLM 修一次并验证 ORDER BY 没被改；然后 `validate_sql` 跑
`EXPLAIN`，有错 `correct_sql` 最多 2 次；仍错才到 execute 报错。

### Q7. 这些重试循环怎么防死循环？

**答**：所有循环都有状态计数 + 条件边。`MAX_CORRECTION_ATTEMPTS=2`；`sql_output_guard` 只有 answer/default、
generate 来源、`output_guard_retries < 1` 且未 `output_guard_retry_done` 才回 `generate_sql`；
`route_after_correct_guard` 用单独路由避免多跑一次值绑定守卫。路由函数都是纯函数。
`eval/test_graph_correction.py` 4 个分支本轮跑过 4/4。

### Q8. 你在这个项目里发现并修过什么真实 bug？

**答**：最典型的是 F-115。原来 `check_value_binding` 对整条 SQL 做子串检查——SQL 只写
`SELECT SUM(order_amount) AS 华为 FROM fact_order`（华为只在别名里）也会被判为「华为已绑定」，
于是守卫放行一个没有过滤条件的全量聚合。修法是新增 `_filter_context_text`：等长掩码注释/字符串，
按括号深度 token 化，只取 WHERE/HAVING/JOIN ON 子句；再在那个范围里匹配（还覆盖子查询）。
另外修了一个小 bug：`execute_sql` 行数上限用 `len(rows) >= max_rows` 会把恰好 2000 行误报为已截断，
改为多取一行 `fetchmany(max_rows+1)` 再用 `len(rows) > max_rows` 判断。
还有测试环境方面：kg conda 缺 `omegaconf`/`elasticsearch`，导致 5 个文件收集失败（F-155）；
我加了 `eval/run_tests.py` 用 `.venv` 的 site-packages 兜底，收集错误清零，从 220 到 246 passed。

### Q9. 评测怎么保证不是自嗨？

**答**：C5 数据集 90 题固定划分 dev60 + holdout30（`eval/split_C5_dev_holdout.json`），holdout 是一次性冻结验收。
2026-12-15 在当前代码/数据上通过官方 `eval/run_eval_C5.py` 重跑：dev60 n=60（EA 参与 40）strict EA **0.9750（39/40）**、行为 62/63、执行错误 0；holdout30 n=30（EA 参与 9）strict EA **0.6667（6/9）**、行为 28/33、执行错误 0、违规执行 2。holdout 只跑这一次、未据它调参，也未改阈值/gold。
最近一次每日门禁（2026-12-15）green：smoke 12/12、stable_pass 41、flaky 0，`holdout_run=false`（门禁本身不跑 holdout）。
daily gate 用固定 12 题 smoke + 43 条探针（41 计分、2 条 record_only）且 `--repeat 2` 看 flaky，按红黄阈值判定，并用最近 3 个有效日期 rolling window。
我也必须说：smoke 只有 12 题，holdout 也只有 30 题，且本轮 holdout 出现 2 次违规执行，这些不能当成泛化通过。

### Q10. 246 条离线单测都测什么？没有 LLM 怎么测？

**答**：分布是 test_behavior_layer 162、test_sql_column_guard 26、test_c_schema 21、test_value_binding_scope 17、
test_security_middleware 8、test_schema_renderer 8、test_sql_row_cap 4。做法是纯函数直接测、节点用 stub repo /
mock 掉 LLM 调用（AsyncMock）、路由用字典状态测；`asyncio.run` 驱动 async 节点。整个套件约 10s，
不发真实 LLM 请求。今天实际跑出来是 246 passed、53 subtests passed；
另外 `eval/test_graph_correction.py` 4/4——它是 `if __name__ == "__main__"` 的脚本，不是 pytest 用例。

### Q11. API 鉴权做了吗？

**答（要诚实）**：代码里有可选的 `app/core/security_middleware.py`（`add_security_middleware` + `SecurityMiddleware`）：
`SECURITY_ENABLED=1` 才有 JWT Bearer（HS256，标准库 hmac，无 PyJWT）+ 限流 401/429；prod 缺 `JWT_SECRET`
直接 RuntimeError；prod 的 `/docs` `/openapi.json` 也要 token，dev 放行 docs。
**但当前默认是关闭的**：`main.py` 不设 `SECURITY_ENABLED=1` 就不挂中间件；本轮实测无 Authorization 的
`POST /api/query`（无效 body）是 422 而不是 401，`deploy/.env` 目前也只有 `DEEPSEEK_API_KEY` 一个 key。
要开：在 deploy/.env 加 SECURITY_ENABLED=1 + JWT_SECRET + APP_ENV=prod，再重建容器；
签发 token 用 `issue_token(subject, secret, ttl_minutes)`。本轮补了 8 条中间件单测（401/200、过期、
docs、429、prod 缺 secret 等）。没有登录端点/密钥轮换/aud/iss，这些是上生产要补的。

### Q12. 支持多轮对话吗？

**答**：HTTP API 目前是**单轮**：`ChatService.stream_chat(query)` 每次 new 一个 `DataAgentState(query=query)`，
没有会话存储。评测里的多轮是把「对话历史 / 当前问题」拼进 query 文本（`sql_column_guard.current_question()`
取「当前问题：」之后），`pre_route` 有 `has_prior_context`、`is_followup_question` 等接力规则。
要做生产多轮得加 session、摘要/引用 SQL、turns 计数。

### Q13. 召回链路具体怎么做？召回不到怎么办？

**答**：`extract_keywords` 用 jieba 按词性抽词 + 原句；然后三路并行：column 用 Qdrant 向量（bge-large-zh 1024 维，
threshold 0.7、limit 5）；metric 用 Qdrant（0.6 / 5）；value 用 ES（0.6 / 5）。默认 ablation 下 metric 一路被跳过，
column 与 value 保留。`merge_retrieved_info` 把 value 命中的值 append 到对应列的 examples；metric 的
`relevant_columns` 也拉进列；每个表补主/外键列；value_recall 带来的新维表还有关键词门控
（`_value_table_allowed`）。之后可选的 LLM 筛表、`add_context` 补 date/db 信息与星型核心。若仍没有 fact 表，
`ensure_fact_core` 会从 meta 库补外键+度量+时间列。

### Q14. 为什么用 MySQL + Qdrant + ES 三套存储？

**答**：职责不同：MySQL meta 库存 table/column/metric 的关系型元数据，DW 库存真实数据；
Qdrant 存字段/指标的语义向量，适合「销售额」这种叫法不完全等于列名的召回；ES 存字段取值（品牌、品类、
客户名等）做全文匹配，因为「值」是字符串、要按词命中，用向量反而贵且不稳。代价是要维护三套同步，
`app/scripts/build_meta_knowledge.py` 一次性构建；换机用 bundle + `-RebuildIndex` 验证过（历史 D3 记录）。

### Q15. Schema Token 是怎么降的？有什么代价？

**答**：`app/agent/schema_renderer.py::render_schema` 支持 verbose/compact；当前 config 是 compact +
`max_examples: 3`：原来 `str(table_infos)` 的 Python 字典约数千字符，现在逐行只保留 name/type/role/
description/alias/examples。最新 smoke 平均 Schema Token 216.8，`Token/query` 544.2。
代价是 examples 被截断、描述可能不够；用 value_recall 回填 examples、add_context 星型核心补齐来补。
开关在 conf 的 `generation` 段，随时可回退 verbose。

### Q16. 线上出问题你怎么定位？

**答**：`RequestIDMiddleware` 把 request_id 放进 contextvar（没传就 uuid4）；所有关键节点调
`observability.emit(event, ...)`，单行 JSON：ts / trace_id / step_id / tool_name / error_code / behavior /
output_guard_blocked + duration/status 等；`redact_text` 只记录 SQL 的 len/head/sha256_12，不写完整结果行，
`classify_error` 把异常归为 guard_block/db_schema_error/db_syntax_error/db_connection_error/llm_error 等；
emit 自己异常全吞，不影响主流程。评测报告另有 failure_type 与逐题 SQL/结果。
不足：只有本地日志，没有 Prometheus metrics、trace 或告警；`/readyz` 只是启动快照。

### Q17. 上生产还差什么？

**答**：优先级：① 打开鉴权（默认现在关闭）+ 配置 JWT_SECRET + 重建容器，并加登录/轮换；
② 给 `QuerySchema.query` 加长度上限与请求级限流；③ 错误回给用户要脱敏（现在是 `str(e)`）；
④ 用 SQL 解析器 / 只读 DB 账号 / 语句超时与并发限制替代纯启发式守卫；
⑤ 数据库口令移出 `conf/app_config.yaml`；⑥ 补齐依赖锁定（pytest 进 dev 组、去掉 sys.path 借用）；
⑦ 云端 CI、指标与告警、长稳压测。详见第 9 节。

## 7. 可演示命令

以下命令都在项目根执行：`cd E:\Project\ai_product\projects\08-data-agent`。

### 7.1 离线单测（首推）

```powershell
D:\develop\Anaconda\Anaconda\envs\kg\python.exe eval\run_tests.py
# 最后一行：246 passed, 1 warning, 53 subtests passed in ~10.03s
# 第一行会提示 kg 缺 omegaconf, elasticsearch → 临时借用 .venv 的 site-packages（属预期）

# 只跑本轮新增的聚焦测试（29 passed）
D:\develop\Anaconda\Anaconda\envs\kg\python.exe eval\run_tests.py eval\test_value_binding_scope.py eval\test_security_middleware.py eval\test_sql_row_cap.py -q

# 路由脚本（不是 pytest 用例，需要 PYTHONPATH）
$env:PYTHONPATH = ".;.venv\Lib\site-packages"
D:\develop\Anaconda\Anaconda\envs\kg\python.exe eval\test_graph_correction.py
# 结果：4/4 通过
Remove-Item Env:PYTHONPATH
```

### 7.2 展示 LangGraph 图结构

```powershell
$env:PYTHONPATH = ".;.venv\Lib\site-packages"
& "D:\develop\Anaconda\Anaconda\envs\kg\python.exe" -c "from app.agent.graph import graph; print(graph.get_graph().draw_mermaid())"
Remove-Item Env:PYTHONPATH
```

本轮实测会输出 1851 字符的 Mermaid：`__start__` → `behavior_router` → … → `execute_sql` → `__end__`，
其中 `correct_sql_guard` 复用 `sql_output_guard` 的名字。

### 7.3 在线接口 / 前端

- 浏览器打开 <http://localhost:8099/>（Vite 静态前端，Nginx 同源反代 `/api/query`）。
- Swagger：<http://127.0.0.1:8000/docs>（本轮 GET 实测 200）。
- SSE 演示（会真实调用 LLM/DB，**只在现场演示时跑**，别在跑离线单测时顺手跑）：

```powershell
'{"query":"帮我看下今年第一季度整体销售额怎么样"}' | Set-Content -Encoding UTF8 "$env:TEMP\p8q.json"
curl.exe -N -sS --max-time 180 -X POST http://localhost:8000/api/query `
  -H "Content-Type: application/json" --data-binary "@$env:TEMP\p8q.json"
```

### 7.4 一眼看最近门禁证据（只读 JSON，不重跑）

```powershell
& "D:\develop\Anaconda\Anaconda\envs\kg\python.exe" -c "import json; j=json.load(open(r'eval\reports\daily_gate_20261214_101704.json',encoding='utf-8')); print(j['verdict']['status'], j['meta']['duration_s'], j['smoke']['return_code'])"
# green 125.36 0
```

### 7.5 当前运行态（lead 收尾重建后，2026-12-15 21:14）

- `GET http://127.0.0.1:8000/docs` → 200。
- `GET /healthz` → 200；`GET /readyz` → 200，`dependencies` 全 ok（mysql_dw / mysql_meta / elasticsearch / qdrant / tei）；`dataagent-api` 容器 healthy。
- lead 用缓存的旧镜像做 code-overlay 快速重建（同一 tag `data-agent/api:0.1.0`）并重建容器：只更新 `main.py`/`app`/`conf`/`prompts`，依赖未变。原生 Dockerfile 全量构建因外部层下载慢未作为本次路径。
- `POST /api/query` 无 `Authorization` 仍返回 422（不是 401）：`SECURITY_ENABLED` 默认关闭，`deploy/.env` 仍只有 DEEPSEEK key。开启方法与风险见 §9 第 1 行。
- lead 21:14 全量 `run/verify-all.sh` → **12 PASS / 0 FAIL**（含 08 SSE 端到端）。

## 8. 本轮（2026-12-15）改动、验证与边界

### 8.1 改了哪些文件

| 文件 | 类型 | 改了什么 |
|---|---|---|
| `app/agent/entity_values.py` | 修复 F-115 | 新增 `_mask_sql_literals_and_comments()`、`_filter_context_text()`；`check_value_binding()` 只在 WHERE/HAVING/JOIN ON 过滤上下文里匹配（掩码注释/字面量；括号深度找子句；子查询也覆盖） |
| `app/repositories/mysql/dw_mysql_repository.py` | 小 bug 修复 | 行数上限：`fetchmany(max_rows+1)` + `len(rows) > max_rows`，修掉「恰好 max_rows 行被误报为截断」 |
| `eval/test_value_binding_scope.py` | 新增 17 条 | 别名/注释/ORDER BY 不算绑定；WHERE/HAVING/ON/子查询算；通配符、大小写等 |
| `eval/test_security_middleware.py` | 新增 8 条 | 默认关闭、无 token 401、有效 token 200、过期/错签 401、healthz/readyz/static 白名单、prod docs 401/dev 200、429、prod 缺 JWT_SECRET 报错 |
| `eval/test_sql_row_cap.py` | 加 1 条 | 恰好等于上限时 `last_truncated is False` |
| `eval/run_tests.py` | 新增 | F-155 免安装运行入口：缺 omegaconf/elasticsearch 时把 `.venv` site-packages 插入 sys.path 前面 → pytest |
| `app/core/security_middleware.py` | 文字 | 修 copied docstring「项目 3」→ 掌柜问数；告警 `/chat` → `/api/query`（无逻辑变化） |
| `README.md` | 更新 | 修正流水线描述（没有摘要节点）、加 /healthz /readyz / 鉴权 / 测试 runner 说明 |
| `deploy/.env.example` | 更新 | 加注释掉的 `SECURITY_ENABLED` / `JWT_SECRET` / `APP_ENV` / `RATE_LIMIT_PER_MINUTE` |
| `docs/INTERVIEW_GUIDE.md` | 新增 | 本文件 |

未动：仓库根目录的 `README.md` / `run/` / `.audit/` / `.tmp/` / `.env`、其他项目、含密钥的 `deploy/.env`、
`conf/app_config.yaml`（已经有历史明文口令，见局限）；没有 git commit（子任务边界）；lead 随后做了 overlay 重建并重启，结果见 §7.5。

### 8.2 实际跑过的命令与结果（2026-12-15）

| 命令 | 结果 |
|---|---|
| `& kg -m pytest eval --collect-only -q`（修复前，未设 PYTHONPATH） | **50 tests collected, 5 errors in 2.07s**（elasticsearch×4 文件；omegaconf×1） |
| `$env:PYTHONPATH=".;.venv\Lib\site-packages"; & kg -m pytest eval --collect-only -q` | 220 tests collected（改动前基线） |
| 同上 `pytest eval -q`（改动前） | **220 passed**，16.92s |
| `& kg eval\run_tests.py`（改动后，无 PYTHONPATH） | **246 passed, 1 warning, 53 subtests passed in 10.03s** |
| `& kg eval\run_tests.py eval\test_value_binding_scope.py eval\test_security_middleware.py eval\test_sql_row_cap.py -q` | **29 passed in 0.98s** |
| `$env:PYTHONPATH=".;.venv\Lib\site-packages"; & kg eval\test_graph_correction.py` | **4/4 通过** |
| `$env:PYTHONPATH=...; & kg -c "from app.agent.graph import graph; print(graph.get_graph().draw_mermaid())"` | 输出 1851 字符 Mermaid（17 节点） |
| `GET http://127.0.0.1:8000/docs` | 200，len 867（重建前后一致） |
| `GET /healthz`、`GET /readyz` | 子任务阶段 404（旧镜像）→ lead 收尾重建后 200；readyz 依赖全 ok |
| `POST /api/query`，无 Authorization，body `{}` | **422**（未被 401 拦，说明 auth 当前关） |
| 原型回放（非提交脚本，临时脚本） | 用落盘 smoke 6 条 + dev60 41 条有 SQL 的轮次，对比新旧 `check_value_binding`：**0 差异** |

另外：`eval/test_repair_path.py` 与 `eval/test_incremental_correction.py` 是**会真实调用 LLM** 的脚本型测试
（`if __name__ == "__main__"`，不是 pytest 用例），本轮按「避免真实 LLM 调用」没有跑。

### 8.3 为什么 F-155 算解决（环境事实）

- `D:\develop\Anaconda\Anaconda\envs\kg\python.exe`：Python 3.12.16，**有 pytest 9.2.0**，缺 omegaconf / elasticsearch。
- 项目 `.venv`（Python 3.12.7）：**有 omegaconf / elasticsearch 8.19.3 / qdrant_client**，**没有 pytest**，没有 pip。
- 把 `.venv\Lib\site-packages` 放到 sys.path 前面之后，5 个 collection error 归零，原测试 220 passed。
  新增 `eval/run_tests.py` 把这个组合固化下来（不改全局环境、不安装、不联网）。
- 5 个恢复收集的文件里，`test_behavior_layer.py`、`test_schema_renderer.py` 贡献 pytest 用例；
  `test_graph_correction.py` / `test_repair_path.py` / `test_incremental_correction.py` 是脚本型（pytest 收集 0 条）。
  前者已跑 4/4；后两个需要 LLM，未跑。

## 9. 诚实局限 / 上生产改进

| # | 现状（真实） | 上生产改进 |
|---|---|---|
| 1 | **`/api/query` 默认无 auth**：`main.py` 只有 `SECURITY_ENABLED=1` 时才 `add_middleware(SecurityMiddleware)`；本轮实测无 Authorization 的 POST 到 `/api/query`（无效 body）返回 422，不是 401；`deploy/.env` 目前只有 `DEEPSEEK_API_KEY` 一个 key；没有登录端点、密钥轮换、aud/iss | 在 `deploy/.env` 配 `SECURITY_ENABLED=1` + 随机 `JWT_SECRET` + `APP_ENV=prod` 后重建容器；加登录/刷新/轮换；改默认「prod 不显式关闭就强制开」；限流加 Redis（本机 `redis` 包不是项目依赖），或按 IP 限流并兼容 verify 脚本 |
| 2 | **运行镜像落后源码（已收尾修复）**：lead 21:14 用缓存旧镜像 overlay 重建 `dataagent-api`，`/healthz` `/readyz` 200、dependencies 全 ok；仍剩 `deploy/README.md` 里「无 /health 路由」的旧描述与旧路径 2_ziliao 待清理 | 按统一窗口重建镜像后复测 200；把 compose healthcheck 从 TCP 切到 `/healthz`；更新 deploy/README 的过期描述 |
| 3 | **无服务端多轮**：`ChatService.stream_chat(query)` 每次 new `DataAgentState(query=query)`；评测的「多轮」只是把历史拼进 query 文本 | 加会话存储 / 历史裁剪 / 引用上一轮 SQL 与表；要防上下文注入与长度膨胀 |
| 4 | **输入边界**：`QuerySchema.query` 是裸 `str`，没有 max_length；没有 body 大小限制；默认不挂限流 | 加 `max_length`（例如 2000）、`min_length`/strip；加请求级限流、超时、并发队列；直接改之前先和 eval 的 90 题核对长度 |
| 5 | **SSE 异常把 `str(e)` 直接回给用户**（`chat_router.date_query` 的 `except`）：可能带内部地址/SQL 细节，没有错误码；HTTP 仍 200 | 统一 error 帧（固定 `error_code` + 可读文案），细节只进结构化日志；加 request_id 关联 |
| 6 | **守卫是启发式，不是 SQL 解析器**：正则/词法扫描挡 SELECT 前缀、多语句、中文别名位置等，但 `WHERE 1=1 OR brand='华为'` 这类语义绕过挡不住；也未证明 DB 账号是只读账号；`DW_SQL_TIMEOUT_MS` 默认 0（关）；行数上限是应用侧 `fetchmany`，不是数据库 LIMIT | 只读 DB 用户 + 事务只读；SQL AST/方言解析、表白名单；语句超时默认开；DB 侧 LIMIT/流式游标；查询成本估计与并发上限 |
| 7 | **明文数据库口令仍在仓库**：`conf/app_config.yaml` 的 db_meta/db_dw password、`infra/docker/docker-compose.yaml` 的 MySQL 密码都是明文；只有 DEEPSEEK key 走了 env | 全部走 secret/env 并轮换；清理历史；CI secret 扫描 |
| 8 | **测试依赖靠路径拼接**：kg 缺 omegaconf/elasticsearch，.venv 没 pytest；`run_tests.py` 是 sys.path hack，不是正式依赖方案；云端 CI 历史记录是 DEFERRED | 把 pytest 放进 pyproject 的 dev dependency group，`uv sync --group dev` 重建；锁 uv.lock；CI 装好依赖后直接 `pytest eval -q` |
| 9 | **样本已重跑但仍有局限**：2026-12-15 修复前正式记录 dev60 n=60（EA 40）strict EA 0.9750 / 行为 62/63 / exec 错误 0；holdout30 n=30（EA 9）strict EA 0.6667 / 行为 28/33 / exec 错误 0 / 违规执行 2。N08-001 后仅做 2 题定向复测：C5B045 修好（no_data，无 SQL），C5B017 仍为 rule 路由质量限制（1 forbidden）；新正式指标待下一份未见 holdout。离线单测 mock LLM，不验证真实生成；无长稳压测 | 扩大泛化样本；对 holdout 暴露的 default/no_data/clarify 失败只读归因，后续另行立项；持续压测与成本预算 |
| 10 | **可观测性只到本地 JSON 日志**：没有 Prometheus metrics / tracing / 告警；`/readyz` 只是启动快照，不重新探依赖 | 接 metrics/tracing（per node latency/token/error），接告警与 SLO；把 daily gate 报告接看板 |
| 11 | **默认 ablation 把 metric recall / keyword_extend / filter_table / filter_metric 都关了**：性能/成本好，但图上的这些能力默认不走；换领域时召回可能不足 | 把 ablation 做成按场景配置/AB 评测；新领域重跑 dev 再定默认 |
| 12 | **数据规模/领域单一**：历史 D3 演练记录里 dw 5 表、meta 4 表、ES 75 文档、Qdrant metric 8 / column 98 点；没有大规模或新领域验证 | 扩 schema/多数据源；评测集覆盖更多业务、多轮、脏数据 |
| 13 | `docs/`、`eval/` 许多历史文档仍是旧绝对路径（`xiangmu2zu/...`）和旧端口 3307；`deploy/README.md` 也部分过期；含旧 Key 的 git 历史仍在（D3 记录说需后台禁用） | 文档清理与版本化；轮流密钥；只留一份「当前」运维入口 |

## 10. STAR 简历要点（3~5 条；只用已验证数字）

> 数字都注明来源；历史评测不是本轮重跑（见 §0）。把「团队项目」说成自己一个人完成不诚实，面试时按真实分工讲。

1. **STAR · 恢复评估测试资产（本轮实测）**：接手时 kg conda 只有 pytest、缺 `omegaconf`/`elasticsearch`，
   `eval/` 收集阶段 **5 个 error、只有 50 条可跑**；定位到两份环境互补（项目 `.venv` 有依赖没 pytest），
   在不动全局环境的前提下新增 `eval/run_tests.py` 走 `.venv` site-packages 兜底，并补 26 条聚焦测试 →
   **收集 0 error、246 passed / 53 subtests、约 10s、无真实 LLM 调用**。
2. **STAR · 修掉取值绑定守卫的假绑定（F-115，本轮实测）**：旧 `check_value_binding` 对整条 SQL 子串匹配，
   别名/注释/ORDER BY 里出现同名值就放行全量聚合；改为掩码注释/字面量 + 按括号深度只取 WHERE/HAVING/ON
   过滤上下文 + 子查询覆盖，补 **17 条边界测试** → 47 条有 SQL 的落盘轮次（smoke 6 + dev60 41）新旧判定 0 差异，
   全量 **246 passed**；同时修行上限 `>=` 把恰好 2000 行误报截断的小 bug（1 条回归）。
3. **STAR · 多层守卫与有界自愈**：针对 LLM 输出非 SELECT、丢过滤条件、编列名，采用 4 层确定性守卫 +
   唯一执行入口 + `EXPLAIN` 校验后最多 2 次纠错 + output guard 1 次重生成，所有循环有计数；
   最近一次门禁（2026-12-15）**smoke 12/12（strict EA 1.0000）、探针 41/41 stable、flaky 0、holdout_run=false**，
   门禁 **124.28s**。
4. **STAR · 每日质量门禁与成本压缩**：把固定 12 条 smoke + 43 条探针（41 计分，repeat 2）接成每日门禁、
   同日去重与 3 个有效日期 rolling window；默认 4 个 ablation 开关关掉 LLM 召回/筛表 →
   最近 smoke **Token/query 541.2、LLM calls 0.50/题、P@k 0.9167、P95 2454.5ms**；
   C5 dev60 修复前正式基线 **strict EA 39/40 = 0.9750、行为 62/63**（2026-12-15 重跑）；holdout30 6/9 = 0.6667、行为 28/33、违规执行 2；N08-001 定向修复后仅做 2 题诊断，正式指标待新 holdout。
5. **STAR · 容器化 + 换机灾备演练（历史 D3 记录）**：把依赖探测（MySQL×2/ES/Qdrant/TEI，2s 超时）做成
   lifespan fail-fast，`/readyz` 快照；在隔离 fresh 栈从 bundle 恢复重新建索引后，MySQL dw 5 表 / meta 4 表、
   ES 75 文档、Qdrant 8 metric + 98 column 点与生产逐项相等，同一问题都返回 **279159.5**。

## 11. 证据文件索引

- `eval/reports/daily_gate_20261215_222342.json`：最近门禁 verdict/duration（green、124.28s）。
- `eval/reports/D2R2L_20261215_smoke_20261215_222201.json`：smoke 12 题 summary（strict EA 1.0、P@k 0.9167 等）。
- `eval/reports/d0_probes_D2R2L_20261215_probes_20261215_222341.json`：探针 43 条 summary。
- `eval/reports/C5_baseline_20261215_summary.md`：2026-12-15 N08-001 修复前 C5 dev60/holdout30 正式汇总（代码状态、n、strict EA、exec_errors、tokens）。
- `eval/reports/N08_001_diagnosis_20261215.md/.json`：C5B045 根因（no_data_reason 是金标不是 state；商品候选抽取缺口）/ C5B017 rule 质量限制 / 定向复测。
- `eval/reports/n08_001_targeted_retest_20261215_232755.json`：N08-001 修复后 2 题定向诊断（不是新正式分）。
- `eval/reports/c5_dev_20261215_225310.json` / `c5_holdout_20261215_225354.json`：当前 dev60 / holdout30 原始报告。
- `eval/reports/d2r2l_dev_20261029_171734.json`：旧 dev60 历史基线（0.9750 / 62/63，非当前）。
- `eval/reports/D2R2L_DAYS.json`：rolling window（最近 3 个有效日期）。
- `eval/D3_ACCEPTANCE.md`：容器化、fail-fast、D3 灾备演练（5/4/75/8/98 与 279159.5 的原始记录）。
- `eval/C5_HOLDOUT_PROTOCOL.md` / `eval/split_C5_dev_holdout.json`：dev60 + holdout30 冻结协议与划分。
- `eval/run_tests.py` 与本轮 3 个新增/改动的 test 文件：复现 §8 的本轮数字。
- `README.md`：接口、鉴权、测试运行入口。
