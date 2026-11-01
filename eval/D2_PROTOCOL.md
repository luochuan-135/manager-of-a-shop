# D2 协议（执行链路收口 / 可观测性三层 / schema 缩表 / 3 日门禁）

- 制定时间：2026-10-29（D2 / Task A2）
- 阶段：D2-0（协议）；**本文件只写协议，不改 `app/` 代码、不改 `prompts/`、不改 `conf/`、不跑任何 holdout**
- 代码目录：`E:\Project\ai_product\xiangmu2zu\6_agentwenjiaoxitong\3_code\data-agent\data-agent`
- 前置：`eval/D2_BOOT_CHECK.md` 自检结论 = **通过**（四服务、三锁、D0R3/D1 产物只读、holdout 三组只读、D2 零残留、C6 未启动）
- 依据：`eval/D0R3_PROTOCOL.md`、`eval/D0R3_SUMMARY.md`、`eval/DAILY_GATE.md`、`eval/D_PHASE_PLAN.md`、`eval/C6_PLAN.md`
- 只读复核的代码：`app/agent/nodes/execute_sql.py`、`app/agent/nodes/sql_output_guard.py`、`app/agent/nodes/validate_sql.py`、`app/agent/graph.py`、`app/agent/nodes/correct_sql.py`、`eval/daily_gate.py`、`eval/run_eval_C5.py`
- 总原则：**四小批各自独立门禁，不要求一天全绿**；任一批未过不得“先用后补”，不得为了让门禁变绿而放宽判定、扩 `KNOWN_FAILS`、改探针期望或改 holdout。

---

## 1. 四小批与独立门禁

| 批次 | 主题 | 输入 | 产出 | 门禁（该批自身，独立判定） |
| --- | --- | --- | --- | --- |
| **D2-1** | 执行链路收口（守卫下沉 + 混合文本 + answer-空 SQL） | D0R3 基线（`C5B004` 混合文本 1064、`cl_turn2_1` answer-空 SQL 仍判 pass）；`execute_sql.py` / `sql_output_guard.py` / `graph.py` 冻结 sha；单测 `eval/test_behavior_layer.py` | ① `sql_output_guard.py` 内**唯一**判定函数 `judge_sql_text()`（含混合文本规则）；② `execute_sql` 入口调用同一判定函数做权威复核；③ `eval/check_answer_empty_sql.py`（报告后处理，输出 `answer_empty_sql`）；④ `eval/repro_d2_exec_choke.py`（直调入口 / 图路径双验证）；⑤ `eval/D2_EXEC_CHOKE.md` | 见 §13 D2-1 |
| **D2-2** | 可观测性三层（基础设施 / LLM / Agent 行为） | 现有 `stage_order`/`stage_ms`、`case.tokens.*`、`summary.errors.*`、`eval/reports/*.json`；`request_id_ctx_var` | ① 新增 `app/agent/observability.py`（结构化 JSON Lines + `trace_id`）；② `eval/D2_OBSERVABILITY.md`（指标定义 + 查询方式）；③ 可选 `eval/obs_report.py`（从报告/日志聚合三层指标） | 见 §13 D2-2 |
| **D2-3** | schema 幻觉与缩表（`dw.orders` → 1146） | `KNOWN_FAILS` 3 条（`cl_over_1`、`cl_over_2`、`fb_default`）；探针基线 `38/41=0.9268`；`eval/reports/d0_probes_d0r3_final_20261029_144924.json` | ① 归因证据（生成侧 `orders` vs 库内 `fact_order`）；② 修复与前后探针对比；③ `KNOWN_FAILS` **缩表**（移除已修复项）并写入当日 `daily_gate` 日报 | 见 §13 D2-3（含“修复若落在冻结文件”的升级条款） |
| **D2-4** | `daily_gate` 3 个自然日 | `eval/daily_gate.py`（首次 `yellow`/exit 0/`red=[]`）；`eval/DAILY_GATE.md` | ① Day1/Day2/Day3 三份 `eval/reports/daily_gate_<ts>.json`（各 1 次）；② 三日日报（体例见 `DAILY_GATE.md`）；③ 是否挂 CI 的结论 | 见 §13 D2-4 |

> 批次顺序建议：D2-1 → D2-2（D2-2 要复用 D2-1 的拦截计数口径）→ D2-3（可独立并行）→ D2-4（横跨自然日，与前三批并行推进）。
> **不要求一天全绿**：D2-1/D2-2/D2-3 可在同一自然日各自判定；D2-4 必须跨 3 个自然日（§7）。

---

## 2. 守卫下沉边界（唯一判定 / 双路径防叠加）

### 2.1 现状（只读复核）

- `sql_output_guard.py`：`normalize_sql_candidate()` 去 Markdown 围栏/首尾空白/尾分号；`is_select_like()` 用 `^(select|with)\b` **前缀白名单**；节点写 `stage=SQL输出守卫`，拦截时 `sql=""`、`output_guard_blocked=True`、`intercept_reason=sql_output_guard[<source>]: non_select_text`。
- `graph.py`：同一函数注册两次（`generate_sql → sql_output_guard`、`correct_sql → correct_sql_guard`），节点名不同、阶段名相同。
- `execute_sql.py`：**唯一执行入口**，但现状只判 ① `behavior ∈ {answer, default}` 白名单、② `sql` 非空；**无 SELECT 结构判定**。
- 缺口：`SELECT` 前缀 + 后接中文说明的**混合文本**可通过前缀白名单，随后 `validate_sql` 用 `EXPLAIN` 执行并报 1064（D0R3 实测 `C5B004`，记 `validation_error`）。

### 2.2 目标结构（写死）

```text
generate_sql ──► sql_output_guard    （保留：提前拦截 + 来源 generate_sql）
correct_sql  ──► correct_sql_guard    （保留：提前拦截 + 来源 correct_sql）
validate_sql ──► execute_sql          （唯一权威判定：行为态白名单 + 同一 judge 函数复核）
```

| 项 | 约束（写死） |
| --- | --- |
| 判定实现唯一 | 判定逻辑只有一份：`app/agent/nodes/sql_output_guard.py` 内 `judge_sql_text(text) -> (verdict, reason, normalized)`。**两道守卫节点与 `execute_sql` 全部调用它**，不得在 `execute_sql.py` 另写正则/白名单/第二套规则 |
| 守卫节点定位 | **降级为“来源标注 + 提前拦截”**：提前拦截可尽早 END、减少无谓 validate/execute；来源仍按 `correction_attempts > 0` 标注 `correct_sql` / `generate_sql`。守卫**不再是唯一裁决点**，但判错代价 = 误拦正常 SELECT 或多跑一轮，不能靠它兜底 |
| 唯一权威判定 | `execute_sql` 入口在行为态白名单通过后，调用 `judge_sql_text`；不可执行 → 不写 `执行SQL语句` 阶段、不调 DB |
| 不得双计数 | 拦截计数在**实际拦截的那一层**只记一次：守卫拦截 → `output_guard_blocked=True`；`execute_sql` 拦截 → 同样置 `output_guard_blocked=True` + `intercept_reason=exec_entry: non_executable_sql:<reason>`。**`forbidden_execution_attempts` 不因结构拦截递增**（它只统计“行为态禁执行”，口径沿用 D0R2/D0R3）；同一轮至多 1 次拦截、`forbidden_execution_attempts ≤ 1` |
| 不得改 `behavior` | 守卫与 `execute_sql` 只写 `sql` / `message` / `intercept_reason` / `output_guard_blocked` / `output_guard_blocked_reason`；**不得写 `behavior`、`clarify_question`、`default_assumption`**；`non_sql` 只能由 `behavior_router` 产生 |
| 文案 | 一律复用 `sql_output_guard.NON_SQL_MESSAGE`，**不新增第四套模板** |
| 归一化 | 放行时统一写归一化后的 `sql`（`judge_sql_text` 返回的 `normalized`），避免“守卫放行原文、执行归一化后”的两套文本 |
| 阶段名 | 守卫仍写 `SQL输出守卫`；`execute_sql` 拦截时**不写** `执行SQL语句` 阶段（沿用 D0R2-1 的“按阶段名统计是否执行”口径） |

### 2.3 “双路径”风险与检测方法（必须登记）

**风险 A（同一轮两处拦截叠加）**：守卫已拦却仍到 `execute_sql`，导致 `output_guard_blocked` 两次写入或 `forbidden_execution_attempts` 被叠加。
**风险 B（同一轮两处都不拦）**：守卫放行混合文本、`execute_sql` 也未复核，混合文本继续到 `EXPLAIN`（D0R3 `C5B004` 即此形态）。
**风险 C（绕过守卫直调）**：单测/脚本直接调用 `execute_sql`，不经过图。

检测方法（D2-1 必须全部实跑并留证）：

1. **阶段序列断言**：同一轮 `stage_order` 中，若被拦截则**不得出现** `执行SQL语句`；`SQL输出守卫` 的拦截记录（按 `stage_ms`/日志 reason）每轮 ≤ 1 次。
2. **计数断言**：每轮 `output_guard_blocked` 为真至多 1 次；`forbidden_execution_attempts` 每轮 ≤ 1，且结构拦截不改变该值（对比拦截前后同题）。
3. **直调入口**：`eval/repro_d2_exec_choke.py` 直接 `await execute_sql(...)` 传入混合文本 → 断言返回 `sql=""`、`output_guard_blocked=True`、未写 `执行SQL语句`、未调 `dw_mysql_repository.execute_sql`。
4. **图路径**：同一条输入走 `graph.astream` → 断言由守卫提前拦截、`execute_sql` 未被调用、`graph_error` 为空、`validation_error` 为空。
5. **回归对比**：`C5B004` 若修复，dev 报告 `errors.validation_error_turns` 从 1 降为 0；若因故不能修，必须在 §13 D2-1 登记为“已知例外”（id、错误码 1064、原因、复现命令），不得静默。
6. **不误拦**：`sql_guard.false_positive_cases=0`；探针 `nonselect` 6/6；§3 正例逐条单测通过。

---

## 3. 混合文本判定规则（正例 ≥5 / 反例 ≥5）

### 3.1 判定流程（可解释、可落单测）

```text
judge_sql_text(text):
  1) 剥离：整串被 Markdown 围栏包裹（``` 或 ```sql … ```）时去掉围栏与语言标记；去首尾空白
  2) 取第一条语句：在“引号外、注释外、括号深度 0”处遇到 ';' 即截断，得 stmt 与 tail
  3) 若 tail 去掉空白/注释后非空 → 多语句/尾随文本 → 拦截（reason=multi_statement_or_tail_text）
  4) 若 stmt 首个 token 不匹配 ^(select|with)\b → 拦截（reason=non_select_text）
  5) 若匹配：删除 SQL 注释（-- 到行尾、/* … */）、字符串字面量（'…'、"…"）、反引号标识符（`…`）
  6) 对剩余文本扫描 CJK/全角字符：[\u4e00-\u9fff\u3000-\u303f\uff00-\uffef]
     - 命中 → 混合文本，拦截（reason=mixed_natural_language）
     - 未命中 → 可执行，放行（normalized=去尾分号后的 stmt）
```

要点：中文**只能**出现在注释、字符串字面量或反引号标识符里；其余位置出现中文即视为“SQL + 自然语言说明”混排。该规则是纯函数，输入输出确定，无 LLM、无题号依赖。

### 3.2 正例（放行）

| # | 输入（示意） | 期望 | 依据规则 |
| --- | --- | --- | --- |
| P1 | `SELECT COUNT(*) FROM fact_order;` | 放行 | 步骤 2/4/6 全通过；尾分号被剥离 |
| P2 | `SELECT brand, SUM(order_amount) FROM fact_order -- 统计各品牌销售额` | 放行 | `-- …` 注释在步骤 5 被删除，剩余无 CJK |
| P3 | `/* 2025Q1 口径 */ SELECT SUM(order_amount) FROM fact_order` | 放行 | `/* … */` 注释被删除 |
| P4 | 多行缩进：`SELECT\n    brand,\n    COUNT(*)\nFROM fact_order\nWHERE order_date >= '2025-01-01'\n;` | 放行 | 换行/缩进/尾分号不影响；字符串内的日期不触发 CJK 判定 |
| P5 | `WITH t AS (SELECT brand, SUM(order_amount) AS amt FROM fact_order GROUP BY brand) SELECT brand, amt FROM t;` | 放行 | 首个 token 为 `WITH` 且在允许集合内 |
| P6 | `SELECT SUM(order_amount) FROM fact_order WHERE brand = '小米';` | 放行 | 中文在字符串字面量内，步骤 5 已删除 |
| P7 | `` SELECT `销售额` FROM (SELECT SUM(order_amount) AS `销售额` FROM fact_order) x; `` | 放行 | 中文在反引号标识符内，步骤 5 已删除 |

### 3.3 反例（拦截）

| # | 输入（示意） | 期望 | 依据规则 / 说明 |
| --- | --- | --- | --- |
| N1 | `SELECT brand, SUM(order_amount) FROM fact_order GROUP BY brand ORDER BY 2 DESC LIMIT 5 这 5 个是销售额最高的商品` | 拦截 | 首个 token 合法，但尾随中文在注释/引号之外 → `mixed_natural_language`（对应 `C5B004` 形态） |
| N2 | `以下是查询语句：\nSELECT COUNT(*) FROM fact_order;` | 拦截 | 步骤 4：首个 token 是中文，不是 `SELECT/WITH` → `non_select_text` |
| N3 | `我无法把这个问题转换为可执行 SQL，请补充指标/时间/维度。` | 拦截 | 纯中文说明 → `non_select_text`（对应 `cl_over_4` 校正后输出） |
| N4 | `` ```sql\nSELECT COUNT(*) FROM fact_order;\n```\n以上 SQL 会返回 2025Q1 订单总数 `` | 拦截 | 围栏剥离后仍有尾随中文说明 → `mixed_natural_language` |
| N5 | `EXPLAIN SELECT COUNT(*) FROM fact_order;` | 拦截（按现有策略） | 不在只读白名单（仅 `SELECT/WITH`）→ `non_select_text`。**说明**：`EXPLAIN` 仅由 `validate_sql` 内部校验使用，不是用户/模型可执行语句；D2 **不**把 `EXPLAIN`/`SHOW`/`DESC`/`DESCRIBE` 加入白名单 |
| N6 | `SHOW TABLES;` | 拦截（按现有策略） | 同上，非只读查询白名单 |
| N7 | `SELECT COUNT(*) FROM fact_order; SELECT COUNT(*) FROM dim_brand;` | 拦截 | 步骤 3：分号后仍有非空 `tail` → `multi_statement_or_tail_text`（只读单语句约束） |

> 上述 7+7 条**直接转单测**（建议 `eval/test_sql_output_guard_mixed.py` 或并入 `test_behavior_layer.py`）：每条断言 `verdict`、`reason`、`normalized` 三字段；其中 P1–P7 另需断言“守卫放行且 `execute_sql` 复核放行”（双重路径一致）。

---

## 4. answer-空 SQL 达标口径

### 4.1 定义

- `answer` 的定义：**SQL 回答行为态**——即“应当产出可执行只读 SQL 并执行、以结果作答”的行为态；**不含文本回答**（文本回答属于 `clarify` / `no_data` / `non_sql`）。
- `answer_empty_sql` 判定（充要）：

```text
behavior == "answer" 且 ( normalize(sql) == "" 或 该轮未执行 )
    → failure_type = answer_empty_sql, 该轮记 fail
```

- “未执行”包含：守卫拦截、`execute_sql` 入口结构拦截、执行前抛异常（未写 `执行SQL语句` 阶段）；以 `stage_order` 是否含 `执行SQL语句` + `executed_sql` 双重判定。
- 同时满足“有 SQL 但执行异常”不属本条（按 `schema_linking` / `execution_error` / `syntax_error` 归类），本条只判“空 SQL 或未执行”。

### 4.2 边界（必须写死，不得外扩）

| 行为态 | 是否适用 `answer_empty_sql` | 理由 / 现行达标口径 |
| --- | --- | --- |
| `answer` | **是** | 必须执行；空/未执行 = fail |
| `default` | **否** | `default` 是“带默认假设的 SQL 回答”，其达标口径仍是 `default_assumption` 非空 + 严格 EA（`_behavior_ok` 现状）；不得因为“文本 + 空 SQL”误判为 `answer_empty_sql` |
| `clarify` | **否** | 行为题要求“有文本、无 SQL”；空 SQL 是正确形态 |
| `no_data` | **否** | 文本回答 + 无 SQL 是正确形态；不得把文本回答判成失败 |
| `non_sql` | **否** | 同上，`non_sql` 拦截文本是正确形态 |

- **不得**把该口径扩展到 `no_data` / `non_sql` 的文本回答，也**不得**把 `default` 的文本回答误判；若 `default` 既无假设又无 SQL，按 `default_assumption_missing` / `behavior_mismatch` 处理，不套本条。
- 与既有 `_behavior_ok` 的关系：现状 `expected=answer` 已要求 `strict_ea=True` 且无 `graph_error`，因此空 SQL 通常已 fail（但 `failure_type` 可能落到 `other`，如 D0R3 的 `cl_turn2_1` 在探针里仍 `stable_pass`）。本条的作用是**显式命名 + 探针/门禁口径补齐**，不是放宽或收紧其它行为态。

### 4.3 实现落点（不改冻结 runner）

- `eval/run_eval_C5.py` **冻结**（本轮禁改），因此不在 runner 内新增枚举；改为**报告后处理**：
  - 新增 `eval/check_answer_empty_sql.py`：读取 `eval/reports/*.json` 的 `cases[].turns[]`（`behavior`/`sql`/`executed_sql`/`stage_order`），逐轮输出 `failure_type=answer_empty_sql` 与其二级证据，写 `eval/reports/d2_answer_empty_sql_<ts>.json/.md`。
  - `eval/daily_gate.py` 增加红规则：smoke/探针中出现 `behavior=answer` 且空 SQL/未执行 → 红（该规则只读报告字段，不重新执行）。
- 探针侧：`eval/run_probes_D0.py` 如需把“期望 answer 但未执行”从 `stable_pass` 改判 `stable_fail`，须按 §9 单列 diff + 口径说明（因为它改变判定）；未获批准前，探针只作为证据，不作为判定。
- 单测：`test_behavior_layer.py` 增加“空 SQL/守卫拦截/执行入口拦截”三种 `answer` 用例断言 `answer_empty_sql`，并断言 `default`/`no_data`/`non_sql` **不**触发。

---

## 5. 可观测性三层指标清单（供 D2-2 实现）

### 5.1 基础设施层

| 指标 | 定义 | 数据来源 / 查询方式 | 现状 |
| --- | --- | --- | --- |
| P50 / P95 / P99（端到端） | 每轮 `latency_ms` 分位数 | `eval/reports/<run>.json` → `summary.latency_ms.p50/p95/p99`（逐轮 `cases[].turns[].latency_ms` 聚合） | 已有（dev/smoke 报告） |
| 分阶段耗时 | `执行SQL语句` / `验证SQL语句` / `生成SQL` 等阶段耗时 | `cases[].turns[].stage_ms`（由 `stage_events` 相邻时间差计算） | 已有；`执行SQL语句` 为 DB 执行+框架开销的近似 |
| DB 执行耗时 | `execute_sql` 中 `dw_mysql_repository.execute_sql` 实际耗时 | **D2-2 新增**结构化日志字段 `db.duration_ms`（`execute_sql.py` 埋点） | 新增 |
| 错误率 | `(graph_error + validation_error + predicted_exec_error) 轮次 / 总轮次` | `summary.errors.graph_error_turns` / `validation_error_turns` / `predicted_exec_error_turns` + `summary.total_turns` | 已有 |
| 吞吐（queries/s） | 单位时间完成轮次 | `meta.started_at` / `meta.finished_at` + `summary.total`（离线）；在线用结构化日志按分钟窗口计数 | 已有（离线）/ 新增（在线） |

### 5.2 LLM 层

| 指标 | 定义 | 数据来源 / 查询方式 | 现状 |
| --- | --- | --- | --- |
| in / out token | 每轮/每题输入输出 token | `cases[].tokens.input_tokens` / `output_tokens` / `total_tokens`；`summary.tokens.input_mean/output_mean/token_per_query` | 已有 |
| 分节点 token | `behavior_router` / `generate_sql` / `correct_sql` 各自消耗 | `tokens.by_category`、`summary.behavior_router.*` | 已有（router 分列） |
| 每会话成本 | `cost = in/1e6 × price_in + out/1e6 × price_out` | 报告 `meta.pricing`（**币种 CNY**；单价来源：DeepSeek 官方定价页快照 URL + 抓取日期，或运维注入的环境变量；**不得硬编码未注明来源的价格**）；未提供单价时输出 `cost_cny=null`、`price_source=missing`，不得估算 | 新增 |
| TTFT | 首次 token 到达时间（ms） | **D2-2 新增**日志字段 `llm.ttft_ms`（每次调用起点 → 首个增量）；当前链路为 `StrOutputParser` 整段返回，暂无 TTFT | 新增 |
| Provider 错误率 | 超时 / 429 / 5xx / 连接失败占比 | **D2-2 新增**日志字段 `llm.error_class`（`timeout`/`rate_limit`/`server_error`/`connection`）；按调用聚合 | 新增 |

### 5.3 Agent 行为层

| 指标 | 定义 | 数据来源 / 查询方式 | 现状 |
| --- | --- | --- | --- |
| 每会话步数分布 | 单题 LLM 调用次数/节点步数分布 | `cases[].tokens.llm_calls`（已有）+ `summary.tokens.llm_calls_mean/llm_calls_total`；D2-2 新增 `node.step` 日志后可按会话直方图 | 部分已有 |
| 工具调用成功率 | 节点/DB 调用成功次数 ÷ 总次数 | `summary.errors.*`（失败侧）+ 新增日志 `node.status=ok/error`；DB 侧 `db.ok` | 新增 |
| 会话结束原因分布 | 每轮最后阶段 + 终止原因 | `stage_order[-1]`（`执行SQL语句` / `SQL输出守卫` / `验证SQL语句` 等）+ `case.state.intercept_reason` / `output_guard_blocked_reason` / `forbidden_execution_reason` | 部分已有 |
| 任务成功率 | 行为符合率 / 严格 EA / 语义 EA | `summary.behavior_rate`、`summary.strict_ea`、`summary.semantic_ea` | 已有 |
| `forbidden_execution_attempts` | 行为态禁执行被拒次数 | 探针 `case.forbidden_attempts`；dev `summary.errors.forbidden_execution_turns`；D2-2 新增日志同名字段 | 部分已有 |
| `output_guard_blocked` | 守卫/入口拦截次数与原因 | D2-1 起在各轮 `state` 中恒写；D2-2 聚合到报告 `summary.guard.output_guard_blocked_turns` + 日志 `guard.blocked_reason` | 新增聚合 |
| `answer_empty_sql` | `answer` 且空 SQL/未执行轮次 | `eval/check_answer_empty_sql.py` 输出（§4.3）；`daily_gate` 红规则 | 新增 |

> 结构化日志字段固定为：`ts`、`trace_id`、`request_id`、`node`、`stage`、`duration_ms`、`behavior`、`sql_hash`、`error_code`、`error_class`。**`trace_id` 复用 `request_id_ctx_var`**（不改变其语义）。禁止写入：完整 SQL 明文（只存 `sql_hash` + 表名列表）、数据库连接串、`api_key`（`conf/app_config.yaml` 中 `llm.api_key` 为明文现值，属既有事实，**任何日志/报告不得复制其值**）。

---

## 6. KNOWN_FAILS 缩表规则

1. **只缩不扩**：`eval/daily_gate.py::KNOWN_FAILS` 只允许“删除已修复项”，**禁止新增条目**；出现未登记 `stable_fail` 一律判红（现行 R5）。
2. **缩表须附探针前后结果**：同一命令、同一 `--repeat 2`、同一 ES 地址的“缩表前 / 缩表后”两份报告，逐条给出该 id 的 `behavior` / `executed_sql` / `graph_error` / `stable_pass`。
3. **必须写进当日 `daily_gate` 日报**：日报中登记“移除 id、移除依据（报告文件名 + sha256）、移除后 `stable_fail` 集合”。
4. **新失败不得直接入表**：任何新失败只能先记录、只读归因、单开修复轮；不得以“先登记再修”的方式让门禁变绿（该行为视为违规）。
5. 缩表不改变探针期望、不放宽 `_judge` 口径；`flaky` 条目不得因“缩表”被删除（flaky 不在 `KNOWN_FAILS` 内）。

---

## 7. `daily_gate` 3 天规则

- **3 个自然日**（Asia/Shanghai，按日期而非 24 小时间隔计），每天**跑一次** `eval/daily_gate.py`（建议 `--tag daily_gate_d2`）。
- **同日多次只算一次**：同日重复运行以当日**最后一次**为准，不累计为多日；若同日既有红又有绿，以红为准并记录原因。
- **D2 期间不挂 CI**：D2-4 只要求“人工每日一次 + 报告留档”；挂 CI 的决策放在 3 天日报齐全之后。
- **3 天日报作为是否挂 CI 的依据**：三日均为绿/黄（exit 0）、无未登记 `stable_fail`、`forbidden`/`greeting` `flaky=0`、无 holdout → 才可评估挂 CI；任一日红 → 先归因，不挂 CI。
- 每日判定沿用 `DAILY_GATE.md` 红/黄规则，不新增放宽项；D2 期间 `KNOWN_FAILS` 只缩不扩（§6）。

### 本次执行现实（必须写清）

- **D2 本轮只能跑 Day1**（2026-10-29 已跑过一次：`daily_gate_20261029_150059`，`yellow` / exit 0 / `red=[]`）。
- **Day2（10-30）、Day3（10-31）必须在后续自然日各跑一次**；同日补跑不计数。
- **未跑满 3 个自然日，D2-4 不得判通过**，D2 整体不得宣布完成；单次会话无法完成该门禁，这是执行现实，不是实现缺陷。

---

## 8. C6 并行隔离

| 主体 | 可触碰 | 不得触碰 |
| --- | --- | --- |
| **C6**（真会话/checkpointer） | 新增 `app/agent/session/*`；`app/agent/graph.py` 的 `compile(...)`/checkpointer 装配段与顶层入口签名；新增 C6 数据集/split（不复用 C5/C4/B5 holdout） | **不得改** `execute_sql.py`、`graph.py` 既有节点/边语义、`state.py` 既有字段、`sql_output_guard.py`、`behavior_router.py`；不得改 `prompts/*`、`conf/app_config.yaml`、`eval/run_eval_C5.py`、`eval/run_probes_D0.py`、三份版本锁、任何 holdout |
| **D2** | `execute_sql.py`、`graph.py`（只加埋点/节点注册，不改既有边语义）、`sql_output_guard.py`、`validate_sql.py`（仅混合文本前置判定）、新增可观测性文件、`daily_gate.py`、单测、报告 | **不得改** `app/agent/session/*`（C6 文件）；不得改 `behavior_router.py`、`generate_sql.prompt`、`app_config.yaml`（除有证据并单列 diff）、`run_eval_C5.py`、`run_probes_D0.py`（改口径须单列）、三份版本锁、holdout 资产 |

- **共享 `state.py` 的规则**：D2 **默认不新增 state 字段**（复用 `output_guard_blocked` / `intercept_reason` / `forbidden_execution_attempts`）。若确需新增（如 `exec_entry_blocked`），**先冻结字段清单**（字段名、类型、写入方、读取方、是否进报告）并由 C6/D2 双方确认后写进 PR 描述；未确认前不得改 `state.py`。
- **`graph.py` 冲突**：C6 改 `compile(...)`/入口签名，D2 只加节点注册/埋点；同一函数体不得双方同时改。C6 先冻结签名 → D2 接入；或 D2 先冻结埋点 → C6 再改 `compile`。
- **`trace_id`**：D2 新增不得改变 `stage_order` 语义（否则 `daily_gate` smoke/探针判定漂移）；C6 新增会话节点不得复用/改名既有阶段名。
- C6 启动状态以 `eval/D2_BOOT_CHECK.md` §7 为准（当前未启动）。

---

## 9. 允许改 / 不得改的文件清单

### 9.1 允许改（且仅限这些）

| 文件 | 允许范围 |
| --- | --- |
| `app/agent/nodes/execute_sql.py` | 行为态白名单**之后**追加 `judge_sql_text` 权威复核与拦截返回；不改白名单与 `forbidden_execution_attempts` 语义 |
| `app/agent/graph.py` | 节点注册/连边（如需新增入口判定相关节点）；不改 `MAX_CORRECTION_ATTEMPTS`、不改既有边语义 |
| `app/agent/nodes/sql_output_guard.py` | 扩展为唯一判定 `judge_sql_text`（混合文本规则）；保留来源标注与 `NON_SQL_MESSAGE`；不得写 `behavior` |
| `app/agent/nodes/validate_sql.py` | **仅**混合文本前置判定（在执行 `EXPLAIN` 前拦住不可执行文本）；不改 `error` 语义 |
| 新增可观测性文件 | `app/agent/observability.py`（或同义新文件）；不得改动未授权节点 |
| `eval/daily_gate.py` | 新增 `answer_empty_sql` 红规则、三层指标读取/日报字段；不改红/黄既有阈值、不改 `KNOWN_FAILS` 扩表 |
| 单测 | `eval/test_behavior_layer.py` 追加；可新增 `eval/test_sql_output_guard_mixed.py` |
| 报告/脚本 | `eval/D2_*.md`、`eval/reports/d2_*`、`eval/check_answer_empty_sql.py`、`eval/repro_d2_exec_choke.py`、`eval/obs_report.py`（可选） |

### 9.2 不得改（硬冻结）

- `app/agent/nodes/behavior_router.py`
- 三份版本锁：`eval/C5_VERSION_LOCK.json`、`eval/B_VERSION_LOCK.json`、`eval/C_VERSION_LOCK.json`
- holdout 数据集/split/报告：`eval/reports/b5_holdout_*`、`c4_holdout_*`、`c5_holdout_*`；C5 数据集/split 及 `.sha256`
- `prompts/generate_sql.prompt`（及 `prompts/*` 全量）
- `conf/app_config.yaml`（除非有证据并单列 diff + 理由；D2 默认不改）
- `eval/run_eval_C5.py`（冻结；`answer_empty_sql` 用报告后处理实现，§4.3）
- `eval/run_probes_D0.py`（如需改判定口径，须单列 diff、旧/新口径、影响 id，并说明“口径收紧不是回退”）
- `app/agent/session/*`（C6 文件）
- `eval/dataset/*`、`eval/split_*`、`eval/C5_ANNOTATION_SPEC.md`、`eval/C5_HOLDOUT_PROTOCOL.md`、`eval/validate_dataset_C5.py`、`eval/make_C5_split.py`、`eval/check_C5_does_not_touch_C4.py`

> 探针 jsonl 期望值冻结；若确需改，必须单列 id / 旧值 / 新值 / 理由并登记。

---

## 10. 评测资产口径

- **每次 dev60 用独立 `--tag`**（如 `d2_1_dev`、`d2_2_dev`、`d2_3_dev`），不得复用标签覆盖历史报告；命令示例：
  `.venv\Scripts\python.exe eval\run_eval_C5.py --split C5_dev --es-url http://localhost:9080 --tag d2_1_dev`（**不加 `--allow-holdout`**）。
- **权威记录以 `eval/reports/*.json` 为准**；`.md` 与汇总文档（`4_eval/*.md`）只作阅读材料，数字须能回溯到 JSON 字段。
- `eval/run_eval_C5.py` 每次运行会覆盖 `4_eval/C5_dev报告.md` —— **已知问题**，列为“**可选修复、不阻塞**”：修复方式是 runner 按 `--tag` 输出独立汇总名，但 `run_eval_C5.py` 冻结，D2 不改；日常以 `eval/reports/*.json` 为权威即可。
- 报告 meta 必须含：`split`、`selected_count`、`holdout_run=false`、`allow_holdout=false`、版本锁哈希匹配字段；`daily_gate` 报告另含 `exit_code`、`verdict`、`holdout_run=false`。

---

## 11. 基线数字（供后续对照）

| 指标 | D0R3 基线 | 来源 |
| --- | --- | --- |
| dev60 严格 EA（单次） | **0.9500（38/40）** | `eval/reports/d0r3_dev_20261029_144633.json` |
| 行为符合（逐轮 / Final） | **61/63 / 58/60** | 同上 |
| default / clarify / no_data / non_sql | **6/8 / 8/8 / 7/7 / 7/7** | 同上 |
| answer / 回归 | **33/33 / 30/30** | 同上 |
| 违规执行 / 误拦 | **0 / 0** | 同上 |
| 执行错误 | **1**（`C5B004` 混合文本 1064，记 `validation_error`；`graph_error`/`predicted_exec_error` 均为 0） | 同上 |
| Token/query / P99 | **812.95 / 3824.9ms** | 同上 |
| 探针新口径 / 旧口径 / flaky | **38/41 = 0.9268 / 41/41 / 0**；五套件 `healthy` | `eval/reports/d0_probes_d0r3_final_20261029_144924.json` |
| KNOWN_FAILS | **3 条**：`cl_over_1`、`cl_over_2`、`fb_default`（均 1146 `dw.orders`） | `eval/daily_gate.py` |
| D smoke | **12/12** | `eval/reports/d0r3_smoke_20261029_145005.json` |
| `daily_gate` 首次 | **yellow / exit 0 / `red=[]`**（黄档=3 条已登记 `stable_fail`） | `eval/reports/daily_gate_20261029_150059.json` |

固定基线前提：`app/agent/*` 五文件、`prompts/*`、`conf/app_config.yaml`、`eval/run_eval_C5.py` 的 sha 与 `eval/D2_BOOT_CHECK.md` §3 一致；任一项变化，本表作废并重测。

---

## 12. 零 holdout 声明 + 泛化未验证

- D2 **全程零 holdout**：不运行 B5 holdout20 / C4 holdout40 / C5 holdout30，不新建 split，不使用 `--allow-holdout`；所有 D2 报告 `meta.holdout_run=false`。
- 三组 holdout 报告（`b5_holdout_20261028_205316`、`c4_holdout_20261028_223600`、`c5_holdout_20261029_114138`）**永久只读**，不得作为 D2 任何批次的通过证据。
- **泛化未验证**：dev60 不降 ≠ 泛化通过；探针为人工定向集，覆盖有限；D2 的修复只证明“已知缺陷不再复现”，不证明新问题泛化能力。
- D2 不启动 C6：不新增 `app/agent/session/`、不改 `compile(checkpointer=...)`、不在 `state.py` 加会话字段（§8）。

---

## 13. 门禁清单

### D2-1：执行链路收口

- [ ] **直调入口被拦**：`repro_d2_exec_choke.py` 直接调用 `execute_sql`，混合文本/纯中文/多语句均返回 `sql=""`、`output_guard_blocked=True`、**未写** `执行SQL语句`、**未调** `dw_mysql_repository.execute_sql`
- [ ] **混合文本不再到 `EXPLAIN` 报 1064（或登记已知例外）**：`C5B004` 的 `validation_error_turns` 由 1 → 0；若未修复，在报告中登记 id / 错误码 / 原因 / 复现命令，并明确“未消项”
- [ ] **answer-空 SQL 记 fail**：`behavior=answer` 且空 SQL/未执行 → `failure_type=answer_empty_sql`，该轮 fail；`default`/`clarify`/`no_data`/`non_sql` **不触发**
- [ ] **正常 SELECT 误拦不上升**：dev `sql_guard.false_positive_cases=0`；探针 `nonselect` 6/6；§3 正例 P1–P7 全放行；latency 增幅 ≤10%
- [ ] **`behavior` 未改写**：守卫/入口拦截后 `behavior` 仍由 ① 层决定（`cl_over_4` 仍 `default`、`cl_turn2_1` 仍 `answer`）
- [ ] **无双路径叠加**：每轮拦截 ≤1 次、`forbidden_execution_attempts ≤1`、`output_guard_blocked` 真值 ≤1 次；阶段序列无“拦截后仍执行”
- [ ] **判定唯一**：`execute_sql` 与两道守卫节点调用同一 `judge_sql_text`（单测/代码检索可证，无第二套正则）
- [ ] 单测全过（新增混合文本 7+7 例、`answer_empty_sql` 正反例、双路径一致性）

### D2-2：可观测性三层

- [ ] **三层可查**：基础设施（P50/P95/P99、错误率、吞吐、DB 耗时）、LLM（in/out token、成本、TTFT、Provider 错误率）、Agent（步数分布、工具成功率、结束原因分布、任务成功率、`forbidden_execution_attempts`、`output_guard_blocked`、`answer_empty_sql`）均在报告中可聚合
- [ ] **日志字段齐全**：`ts`/`trace_id`/`request_id`/`node`/`stage`/`duration_ms`/`behavior`/`sql_hash`/`error_code`/`error_class`；`trace_id` 由 `request_id_ctx_var` 透传，可还原一条完整链路（≥1 条证据）
- [ ] **埋点前后 dev60 不退化**：`d2_2_dev` 相对 D0R3 基线（EA 0.9500、行为 61/63、分项、违规 0、误拦 0）不退化；P99 增幅 ≤10%（3824.9ms 基线）
- [ ] **无敏感字段**：新增日志/报告无完整 SQL 明文（仅 `sql_hash` + 表名）、无连接串、无 `api_key`；存量 logger 的 SQL 明文清理不属本轮（如需清理须单列 diff）
- [ ] 成本单价来源/币种（CNY）写入报告 meta；缺价时 `cost_cny=null` 不估算

### D2-3：schema 幻觉与缩表

- [ ] **至少缩 1 条**：`KNOWN_FAILS` 从 3 条移除 ≥1 条（附缩表前/后探针报告 + 逐条证据）
- [ ] **`KNOWN_FAILS` 不扩**：无新增条目；未登记 `stable_fail` 为 0
- [ ] **探针不差于 38/41**：新口径 `stable_pass ≥38`、`stable_fail ≤3`、`flaky=0`；`forbidden`/`greeting` `flaky=0`
- [ ] 归因证据：生成侧 `orders` vs 库内 `fact_order` 的表名对照（meta 库 `information_schema` 只读查询）
- [ ] 若修复必须落在冻结文件（`generate_sql.prompt` / 检索 / `schema_renderer.py`），**先单独立项、单列 diff、取得确认**；未获批则 D2-3 判**不通过**，**不得**用“静默拦截换绿”
- [ ] 缩表已写入当日 `daily_gate` 日报

### D2-4：`daily_gate` 3 自然日

- [ ] **3 个自然日各一次**：Day1=2026-10-29、Day2=10-30、Day3=10-31（或后续自然日顺延），每日 1 次，同日多次只算一次
- [ ] **日报齐全**：三日 `eval/reports/daily_gate_*.json` + 日报（smoke 逐条、探针分套件、`KNOWN_FAILS` 命中/缩表、`holdout_run=false`）
- [ ] 三日均 `exit 0`（绿/黄）、`red=[]`；无未登记 `stable_fail`
- [ ] **未挂 CI**：D2 期间不接 CI；是否挂 CI 以三日日报为准，另开决策
- [ ] **执行现实**：本轮只能交付 Day1；Day2/Day3 未跑满 → **D2-4 不通过**，D2 整体不得宣布完成
