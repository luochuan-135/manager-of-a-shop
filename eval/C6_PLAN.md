# C6 计划：真实 session / checkpointer 替代历史注入

- 状态：**计划冻结，本轮不启动实现**（D1 只做门禁固化，C6 无任何代码改动）
- 当前事实：C5 评测与探针的多轮全为**历史注入**（`meta.session_state=false`、
  `behavior_layer.note=“多轮仍历史注入，不是 session/checkpointer”`），
  Turn2+ 的 query 由“对话历史 + 当前问题”拼成，不是真实会话状态。
- 目标版本位：C6（不修改 C5 数据集/split/协议与 C4/B5/C5 版本锁）

---

## 1. 目标

用 **LangGraph checkpointer + `thread_id`** 承载真实会话状态，替换现有“历史注入”链路，使：

1. 澄清（clarify）后用户的**回填**能进入真实会话状态，而不是靠拼字符串；
2. 指代消解（“那上个月呢”“换成华东”等）基于真实上一轮 state；
3. 跨轮槽位继承（指标/时间/维度/过滤值）由 state 承载，可被单测断言；
4. 多轮评测的“是否真会话”从 `session_state=false` 变为 `true`，并在报告 meta 中显式标注。

**非目标**：不改行为路由规则、不改 SQL 生成 prompt、不改检索、不改守卫判定、不改任何 holdout。

---

## 2. 范围

| 项 | 内容 | 允许改动 |
| --- | --- | --- |
| 会话持久化 | LangGraph `checkpointer`（内存 saver 起步，可切 SQLite/Postgres saver） | `app/agent/graph.py` 的 `compile(...)` 与 checkpointer 装配 |
| 会话标识 | `thread_id` 生成/透传规则（HTTP 请求头或 session id → `config["configurable"]["thread_id"]`） | `app/agent/graph.py` 顶层入口签名 + 新增 `app/agent/session/` |
| 澄清回填 | clarify 轮后，用户回复如何合并进 state（`pending_clarification` 槽位） | 新增 `app/agent/session/*`（必要时在 `graph.py` 加一个合并节点） |
| 指代消解 | 基于 state 中的上一轮槽位重写当前 query（改写层，不替换生成层） | 新增 `app/agent/session/*` |
| 跨轮槽位继承 | `metric/time_range/dimensions/filters` 的结构化继承与覆盖优先级 | 新增 `app/agent/session/*` |
| 评测接线 | `run_eval_C5.py` 的 `_history_query` 与 `graph.astream` 调用方式**不在本轮改动范围**；C6 验收用**新的 C6 评测脚本** | 仅新增（不得改 `run_eval_C5.py`） |

**明确不改**：`prompts/*`、`conf/app_config.yaml`、`eval/run_eval_C5.py`、`eval/run_probes_D0.py`、
探针 jsonl、C5 数据集/split/协议、B/C/C5 版本锁、任何 holdout 报告。

---

## 3. 与 D 阶段的文件冲突隔离

C6 与 D2（可观测性）**都会触碰 `app/agent/graph.py`**，必须显式隔离：

| 主体 | 触碰文件 | 冲突点 |
| --- | --- | --- |
| C6 | `app/agent/graph.py`（`compile` + checkpointer 装配、顶层 entry 签名）、新增 `app/agent/session/*` | graph 拓扑与 `astream` 入口 |
| D2 | `graph.py`（节点埋点/日志）、`app/core/context.py`、`app/clients/*` | 节点函数体与日志上下文 |

**隔离原则（二选一，实施前在 PR 描述里写死）**：

- **方案 A（推荐，串行）**：**同一 PR 不并行**。C6 先落地并冻结 `graph.py` 顶层签名
  （`graph.astream(input, context, config)` 的入参与 `thread_id` 位置），合并后再由 D2 接入埋点；
  或 D2 先落地埋点，C6 再在埋点之上改 compile（此时 D2 必须先冻结节点函数签名）。
- **方案 B（并行）**：按“文件内区域”切分——C6 只改 `graph.py` 的 `compile(...)`/checkpointer 段与
  新增 `session/` 包；D2 只改节点函数体与日志调用。**禁止两个 PR 同时改同一函数体**。

无论 A/B：**`graph.py` 的顶层签名一旦冻结，另一侧只能“接入”，不得再改签名**；
D2 的埋点不得改变 `stage_order` 语义（否则 `daily_gate` 的 smoke/探针判定会漂移）。

---

## 4. 启动条件

| # | 条件 | 现状 |
| --- | --- | --- |
| 1 | D1 每日门禁固化完成（`eval/daily_gate.py` + `DAILY_GATE.md`），首次实跑绿/黄 | **本轮已满足** |
| 2 | 门禁可稳定复跑（smoke 12/12、探针 forbidden/greeting flaky=0） | 满足（D0R3 基线） |
| 3 | 与 D2 的冲突方案已选定并写进 PR | 待 C6 启动时确认 |
| 4 | C6 评测集就绪（见 §5） | 待新建 |

结论：**D1 完成后 C6 可与 D2 并行开**（按 §3 方案 A/B 串行化 `graph.py`）。

---

## 5. 验收方式

1. **新建 C6 评测集**：`eval/dataset/nl2sql_C6.jsonl` + 新 split（如 `split_C6_dev_holdout.json`），
   **不复用 C5 holdout30、C4 holdout40、B5 holdout20**（三组永久只读、零运行）。
2. **C6 dev 集**覆盖：clarify 回填、指代消解（“那上个月呢”）、跨轮槽位继承、多轮修正、会话隔离。
3. **验收指标**：
   - `session_state=true` 在报告 meta 与逐题证据中可核；
   - 多轮 Turn2+ 的槽位继承正确率、澄清回填成功率有分项；
   - 同 `thread_id` 连续对话结果可复现；不同 `thread_id` **互不串扰**（隔离用例 ≥ 3 条）；
   - 现有单轮指标不回退：C5 dev smoke 12 与探针仍为绿/黄（`daily_gate.py` 复跑）。
4. **holdout 纪律**：C6 holdout 只允许一次，跑后永久只读；结果不得回改代码。

---

## 6. 风险

| 风险 | 说明 | 缓解 |
| --- | --- | --- |
| 状态泄漏 | 同一 `thread_id` 复用到不同用户/会话，残留上轮槽位 | 强制会话级 `thread_id`（UUID/会话 id），新增“跨会话隔离”用例；checkpointer 不可跨用户共享 |
| 内存增长 | 内存 saver 无上限，长会话累积 messages/rows | 只持久化结构化槽位与摘要，不存完整 rows；设置会话 TTL/上限；生产切持久化 saver |
| 并发 thread 隔离 | 异步并发下 `config` 里的 `thread_id` 串线 | 每请求独立 `config`，禁止模块级可变全局；并发用例（≥20 并发）断言互不串扰 |
| 评测口径漂移 | 从历史注入切到真会话会改变多轮行为，可能拉低 dev 数值 | C6 用**新数据集**验收；C5 数值只作回归参考，不与之直接相减解释 |
| 与 D2 冲突 | 双方同改 `graph.py` | 见 §3：同 PR 不并行或先冻结签名 |
| stage_order 漂移 | 新增会话节点会改变阶段序列，影响 smoke/探针判定 | 新节点不得复用/改名既有阶段名；`daily_gate` 判定只依赖 behavior/执行/错误，不依赖阶段名 |

---

## 7. 本轮不做（显式声明）

- **不启动 C6 实现**：不改 `app/agent/graph.py`、不新增 `app/agent/session/`、不新建 C6 数据集/split。
- 不跑任何 holdout；不消耗 C5 holdout 次数。
- 不因 C6 计划调整 D1 门禁规则或 `KNOWN_FAILS` 登记表。
