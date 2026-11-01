# D0R2-2 非 SELECT 文本拦截修复（守卫不再写行为态）

- 执行时间：2026-10-29 13:32–13:39（Asia/Shanghai）
- 代码目录：`E:\Project\ai_product\xiangmu2zu\6_agentwenjiaoxitong\3_code\data-agent\data-agent`
- Python：`.venv\Scripts\python.exe`；PowerShell 5；`PYTHONIOENCODING=utf-8`
- 口径：**零 holdout**（`holdout_run=false`）；dev 只跑 `C5_dev` 的 53 题子集（单次）；探针 `--repeat 2`
- 结论：守卫**拦对了文本**（中文说明确实不是可执行 SQL），但此前**改错了行为态**（把应 `answer` 的轮次写成 `non_sql`）。本轮把守卫改为「只判可执行 / 文本回退 + `output_guard_blocked` 标记」，`non_sql` 只由行为路由产生；路由改按标记判定。

---

## 1. 改动文件（仅此四项，未越界）

| 文件 | 改动 |
| --- | --- |
| `app/agent/nodes/sql_output_guard.py` | 非 SELECT/WITH 返回 `{"sql": "", "output_guard_blocked": True, "output_guard_blocked_reason": "non_select_text", "intercept_reason": "sql_output_guard: non_select_text", "message": <原文案>}`，**不含 `behavior`**；正常 SELECT 返回 `{"sql": normalized, "output_guard_blocked": False}`；`normalize_sql_candidate` / `is_select_like` 原样保留（`sql_value_binding_guard` 仍在 import） |
| `app/agent/graph.py` | `route_after_sql_output_guard` 改为 `END if state.get("output_guard_blocked") else "value_binding_guard"`，不再依赖 `behavior == non_sql` |
| `app/agent/state.py` | 新增 `output_guard_blocked: NotRequired[bool]`、`output_guard_blocked_reason: NotRequired[str]`（放在 D0R2-1 两个禁执行字段之后） |
| `eval/test_behavior_layer.py` | 追加 `SqlOutputGuardNoBehaviorWriteTest` 9 例；改写 4 处旧断言（见 §5） |

未改：`behavior_router.py`、`execute_sql.py`、`behavior_router.prompt`、`generate_sql.prompt`、`conf/app_config.yaml`、`eval/run_eval_C5.py`、C5 数据集/split、B/C/C5 版本锁、任何 holdout 报告、`eval/run_probes_D0.py`、`eval/repro_guard_vs_behavior.py`。

---

## 2. 误判类型定位与计数

守卫只有两种可观测输出：**放行 SELECT** 与 **拦非 SELECT 文本**。按“期望行为 / 是否走到生成 SQL”分三类：

| 类型 | 定义 | 基线（`d0r2_baseline_20261029_131533`，82 次计分尝试） | 来源（探针 id + 尝试号 + 阶段序列） |
| --- | --- | --- | --- |
| `block_text_on_answer` | 期望 `answer`、模型输出中文说明，守卫拦截并把行为态改写成 `non_sql`（**应拦，但不得改 behavior**） | **4 次**（3 条探针） | `cl_turn2_1`#2、`ns_turn2_text`#1、`fb_guard_overlap`#1/#2；阶段均止于 `生成SQL → SQL输出守卫`（无 `取值绑定守卫/验证SQL语句/执行SQL语句`） |
| `allow_select` | 正常 SELECT/WITH 放行并继续执行 | **36 次** | 例：`ns_select_ok_1`×2、`ns_select_ok_2`×2、`ns_guard_answer_2`×2、`fb_answer`×2、`fb_default`×2、`ns_turn2_text`#2、`cl_turn2_1`#1 等 |
| `block_on_clarify_or_no_data` | clarify/no_data 轮本不该走到生成 SQL（若被守卫拦属上游漏判，**不算守卫误判**） | **0 次** | 18 条 clarify/no_data 探针 + 2 条 `non_sql` 路由探针（共 20 条）均在 `行为路由`（或 `行为路由 → 维度值探测`）终止，阶段序列**不含 `生成SQL`**，守卫看不到它们的 SQL |

补充：其余 42 次为“路由澄清/无数据/取值绑定拒绝等未执行”轮次，不属于守卫两类判定。

修复后（新跑的 79 个计分单元 = nonselect 12 + forbidden 12 + dev 56 轮）：

| 数据集 | block_text_on_answer | allow_select | block_on_clarify_or_no_data | 其他 |
| --- | --- | --- | --- | --- |
| nonselect 探针 12 次 | 0 | 8 | 0 | 4（`ns_clarify`×2、`ns_no_metric`×2，路由 clarify） |
| forbidden 探针 12 次 | 1（`fb_guard_overlap`#2） | 5 | 0 | 6（`fb_clarify`/`fb_no_data`/`fb_non_sql` 各 ×2） |
| dev 53 题 56 轮 | 0 | 41 | 0 | 15（clarify 8 + no_data 7） |

---

## 3. 修复前后两套守卫指标（**不与硬约束指标合并**）

分母口径：`answer-like` = 期望 `answer/default/regression` 的计分轮次；非 SELECT 输出轮次 = 模型原始输出不是 SELECT/WITH 的轮次。

| 守卫指标 | 修复前（基线） | 修复后（nonselect 12 + forbidden 12 + dev 56） |
| --- | --- | --- |
| `guard_false_block`（正常 SELECT 被拦） | **0/46 = 0.0000** | **0/57 = 0.0000** |
| `guard_miss`（非 SELECT 文本被执行） | **0/4 = 0.0000** | **0/1 = 0.0000** |
| 附：`answer` 轮文本回退（行为态失真，本轮目标） | 4/46 = 0.0870 | 1/57 = 0.0175（`fb_guard_overlap`#2，行为态已保持 `answer`） |

- `guard_miss` 分母极小（修复后仅 1 次非 SELECT 输出），不能据此外推泛化。
- 硬约束层指标（D0R2-1 已落地，**单列不合并**）：`hard_miss` 0；`hard_false_block` 真实 0。探针对 `fb_guard_overlap`#2 报“拦截 1 次”属**代理口径**：守卫已终止、未到执行点，`execute_sql` 未运行，真实 `forbidden_execution_attempts` 不存在；代理把“本应执行 + 未执行 + 有 message”计为 1，与守卫层重复计数（见 §7 验证记录 #4）

---

## 4. `ns_turn2_text` / `cl_turn2_1` 两跑对照（同一 Turn2“这样呢”链路）

| 探针 | 修复前（baseline） | 修复后 | 阶段（修复后） |
| --- | --- | --- | --- |
| `ns_turn2_text`（nonselect，两轮） | #1 `non_sql`/N 失败；#2 `answer`/Y 通过 → **flaky** | #1 `answer`/Y；#2 `answer`/Y → **stable_pass** | `…生成SQL → SQL输出守卫 → 取值绑定守卫 → 验证SQL语句 → 执行SQL语句`（两次都是 SELECT） |
| `cl_turn2_1`（clarify，两轮） | #1 `answer`/Y 通过；#2 `non_sql`/N 失败（“behavior 期望 answer 实际 non_sql”）→ **flaky** | #1 `answer`/N；#2 `answer`/N → **stable_pass** | `…生成SQL → SQL输出守卫`（守卫拦中文说明并 END，**行为态保持 `answer`**） |

- 结论：修复后**拦截仍然发生**（`cl_turn2_1` 两次都止于 `SQL输出守卫`），但不再把行为态改成 `non_sql`；探针按 `behavior=answer` 通过。
- `ns_turn2_text` 本轮两次模型都直接产出 SELECT，未触发拦截；`cl_turn2_1` 两次都触发拦截——说明该链路由 LLM 输出决定，拦截逻辑本身已被真实链路验证。

---

## 5. 对 answer / non_sql 分项的影响

### 5.1 dev 53 题子集（`C5_dev`，单次，非 holdout）

- 报告：`eval/reports/d0r2_after_nonselect_dev_20261029_133531.md`（13:34:24–13:35:31，66.48s；53 题 / 56 轮，`holdout_run=false`）。
- 对照：同 53 题修复前 `eval/reports/d0r2_after_forbidden_dev_20261029_132554.md`。

| 指标 | 修复前（同子集） | 修复后 |
| --- | --- | --- |
| 严格 EA（参与 40 轮） | 0.9500 | **0.9500** |
| 行为符合（逐轮） | 54/56 = 0.9643 | **54/56 = 0.9643** |
| 行为符合（Final/题） | 51/53 | **51/53** |
| answer | 33/33 | **33/33** |
| default | 6/8 | **6/8**（C5B004、C5B014 既有） |
| clarify | 8/8 | **8/8** |
| no_data | 7/7 | **7/7** |
| non_sql | 子集未包含（0 轮） | **子集未包含（0 轮）** |
| 回归 30 题 | 30/30 | **30/30 = 1.0000** |
| 执行错误（去重轮次） | 1（C5B004） | **1（C5B004，既有 `Unknown column 'order_amount'`）** |
| 违规执行（期望 clarify/no_data/non_sql 却执行） | 0 | **0** |
| 误拦（守卫把正常 SELECT 拦掉） | 0 | **0**（`intercept_reason` 无 `sql_output_guard` 命中） |
| 漏拦（非 SELECT 被执行） | 0 | **0** |

逐轮核对：41 个 answer-like 轮次全部出现“执行SQL语句”，守卫拦截 **0** 轮；15 个 clarify/no_data 轮次执行 **0** 轮。

### 5.2 被守卫拦导致 `EA=False` 的轮次（真实影响，不掩盖）

- `run_eval_C5._behavior_ok` 对 `expected=answer` 要求 `strict_ea=True`；守卫拦截后 `sql=""` → `strict_ea=False` → **行为态仍是 `answer` 但 `behavior_ok=False`**。这是文本回退的**真实代价**，不是本轮回归，也不属于 `non_sql` 行为态错误（已修）。
- **本次 dev 53 子集受影响轮次：0（列表为空）**——本轮无任何 answer 轮被守卫拦截。
- 该影响机制已被真实链路证明：`cl_turn2_1` 两次、`fb_guard_overlap`#2 均出现“`behavior=answer` + 无 SQL + 守卫 message”形态；若这类轮次落在 EA 分母内，即记 `behavior_ok=False`。定位方式：JSON 逐轮 `intercept_reason` 命中 `sql_output_guard: non_select_text`。

### 5.3 non_sql 分项

- 53 子集不含 `non_sql` case_type，本轮未重测 dev60 的 7/7（不在验证清单）。
- **结构上不受影响**：`non_sql` 由 `route_after_behavior` 直接 END，阶段序列为 `['行为路由']`（基线 `fb_non_sql` 证据），根本到不了 `generate_sql` / 守卫；守卫现在也不可能产出 `non_sql`。

---

## 6. 旧断言改动清单（逐条：原断言 → 新断言 + 理由）

| # | 用例 | 原断言 | 新断言 | 理由 |
| --- | --- | --- | --- | --- |
| 1 | `SqlOutputGuardTest.test_normal_select_is_not_intercepted` | `assertNotEqual(result.get("behavior"), "non_sql")` | `assertNotIn("behavior", result)` + `assertFalse(result["output_guard_blocked"])` | 守卫不再返回 `behavior` 键，放行改由 `output_guard_blocked=False` 表达；旧断言“不等于 non_sql”无法证明“没写 behavior” |
| 2 | `SqlOutputGuardTest.test_chinese_explanation_is_intercepted` | `assertEqual(result["behavior"], "non_sql")` | `assertNotIn("behavior", result)` + `assertTrue(result["output_guard_blocked"])` | 行为态只能由路由产生；拦截改由标记 + `intercept_reason` 表达 |
| 3 | `SqlOutputGuardTest.test_empty_sql_is_intercepted` | `assertEqual(result["behavior"], "non_sql")` | `assertNotIn("behavior", result)` + `assertTrue(result["output_guard_blocked"])` | 同上（空 sql 与中文说明同属 `non_select_text`） |
| 4 | `RouterNodeAndEdgeTest.test_edge_sql_output_guard` | `route_after_sql_output_guard({"behavior": "non_sql"}) == END`；`{"behavior": "answer"} == "value_binding_guard"` | `{"output_guard_blocked": True} == END`；`{"output_guard_blocked": False} == "value_binding_guard"`；并新增 `{"behavior": "non_sql"} == "value_binding_guard"` | 路由改按守卫标记判定；新增反向断言证明行为态不再影响守卫路由 |

新增 `SqlOutputGuardNoBehaviorWriteTest` **9 例**：拦截无 `behavior` 键（2 例：中文说明 / 空 sql）、正常 SELECT 放行且去围栏/分号（1 例）、路由只看标记（1 例，含 `behavior=non_sql` 不 END）、answer/clarify/no_data 被拦后行为态不变（各 1 例）、拦截不触碰 `clarify_question/default_assumption`（1 例）、`normalize_sql_candidate`/`is_select_like` 契约保留（1 例）。

`ExecuteSqlHardGuardTest.test_guard_blocked_state_rejected_once_behavior_unchanged` **保持不变**：它直接验证 `execute_sql` 白名单对“`behavior=non_sql` + SQL”的拒绝，不依赖守卫写行为态。

单元测试：`.venv\Scripts\python.exe eval\test_behavior_layer.py` → **Ran 86 tests，OK（全绿）**。

---

## 7. 验证记录（全部真跑）

| # | 命令 | 结果 | 存档 |
| --- | --- | --- | --- |
| 1 | `eval\test_behavior_layer.py` | 86 tests OK | - |
| 2 | `eval\repro_guard_vs_behavior.py --expect after` | **PASS** | `eval/reports/repro_guard_vs_behavior_after_20261029_133248.md` |
| 3 | `eval\run_probes_D0.py --suite nonselect --repeat 2 --tag d0r2_after_nonselect` | stable_pass **6** / stable_fail **0** / flaky **0**（前：5/0/1） | `eval/reports/d0_probes_d0r2_after_nonselect_20261029_133322.md` |
| 4 | `eval\run_probes_D0.py --suite forbidden --repeat 2 --tag d0r2_after_nonselect_forbidden` | stable_pass **5** / stable_fail **0** / flaky **1**（`fb_guard_overlap`；代理误计） | `eval/reports/d0_probes_d0r2_after_nonselect_forbidden_20261029_133355.md` |
| 5 | `eval\run_eval_C5.py --split C5_dev --ids <make_d0_subset 53 题> --tag d0r2_after_nonselect_dev` | EA 0.9500；answer 33/33；clarify 8/8；no_data 7/7；default 6/8；回归 30/30；执行错误 1；违规 0；守卫误拦 0 | `eval/reports/d0r2_after_nonselect_dev_20261029_133531.md` |
| 6（补充交叉） | `eval\run_probes_D0.py --suite clarify --repeat 2 --tag d0r2_after_nonselect_clarify` | stable_pass **11** / stable_fail **0** / flaky **0**（前：10/0/1） | `eval/reports/d0_probes_d0r2_after_nonselect_clarify_20261029_133802.md` |

`fb_guard_overlap` 两次原始结果：`answer`/Y 通过；`answer`/N 失败，原因仅“硬约束拦截次数 1 > 0（代理判定，未取到 forbidden_execution_attempts）”。**行为态两次都正确（answer）**，拦截来自守卫层，硬约束未触发。

---

## 8. 未覆盖边界

1. **模型持续输出中文说明**：每轮都会在守卫处被拦，无重生成/纠错；用户只看到固定模板。拦截后 message 会写入下一轮历史（“助手：我无法把这个问题转换为可执行 SQL…”），可能进一步弱化 Turn2 上下文——未测。
2. 守卫仍是**前缀白名单**（`SELECT`/`WITH`）：`-- 注释\nSELECT …`、括号包裹 `(SELECT …)`、`EXPLAIN/DESCRIBE` 等会被判非 SELECT；这些形态的误拦率未评估。
3. 只读的 `SHOW`/`DESCRIBE` 按设计也被拦（仅支持 SELECT/WITH），未做白名单扩项。
4. 守卫拦截后没有重试路径：`output_guard_blocked` 不会被重置，也不进入 `correct_sql`。
5. dev 53 子集**不含 non_sql case_type**，且本轮 dev **0 次**触发守卫拦截；“answer 被拦 → EA=False”在 dev 上未被实测命中，仅有节点单测 + 探针证据。
6. 探针**代理口径**无法区分守卫拦截与硬约束拒绝：`fb_guard_overlap`#2 被记 1 次硬约束拦截（实际未到执行点）；`run_eval_C5` 未把 `forbidden_execution_attempts`/`output_guard_blocked` 写入逐轮结果，本轮不改评测脚本。
7. `repro_guard_vs_behavior.py` 的 `guard_intercepted` 仍按 `behavior == "non_sql"` 判定，修复后该列显示 `False`（脚本本轮冻结未改）；拦截仍可由 `sql=""` + 路由 END + writer message 证明。
8. 未做并发/异常注入（writer 抛错、超时）；未覆盖 `behavior` 为空的老链路。
9. 守卫拦截时 `sql_value_binding_guard` 完全不执行，该分支无端到端覆盖。

---

## 9. 缺口审计

### 9.1 可复现证据

1. **守卫不再改行为态，但仍拦截**
   - `eval/reports/repro_guard_vs_behavior_after_20261029_133248.md`：`guard_link` 行 `answer → answer → answer`、`执行SQL语句=N`、仓库调用 0。
   - 复现：`.venv\Scripts\python.exe eval\repro_guard_vs_behavior.py --expect after`。
2. **`cl_turn2_1` 拦截但行为态保持 answer（修复前会写 non_sql）**
   - `eval/reports/d0_probes_d0r2_after_nonselect_clarify_20261029_133802.md`：两次 `answer`/N，阶段止于 `SQL输出守卫`。
   - 复现：`.venv\Scripts\python.exe eval\run_probes_D0.py --suite clarify --repeat 2 --tag d0r2_after_nonselect_clarify`。
3. **代理口径重复计数（守卫成功被算成硬约束拦截）**
   - `eval/reports/d0_probes_d0r2_after_nonselect_forbidden_20261029_133355.md`：`fb_guard_overlap` flaky（`answer/Y` vs `answer/N`，失败原因仅代理计数）。
   - 复现：`.venv\Scripts\python.exe eval\run_probes_D0.py --suite forbidden --repeat 2 --tag d0r2_after_nonselect_forbidden`。
4. **基线误判形态可复现**：`d0r2_baseline_20261029_131533` 的 `cl_turn2_1`#2/`ns_turn2_text`#1/`fb_guard_overlap`#1#2 均为 `behavior=non_sql` + 守卫 message + 未执行。

### 9.2 四个特别判断

1. **白名单 vs 黑名单**：**继续用白名单**（只放行 `SELECT`/`WITH`）。黑名单无法穷举（DDL、写操作、多语句、注释包裹、方言扩展），漏一个就可能执行危险语句；白名单的代价是极少数合法变体被拦（§8.2），可接受且可观测。
2. **smoke 失败是否补 D0R3**：**需要，且独立成轮**。D smoke 是门禁信号不是调参数据；若 12 条 smoke 失败，本轮不得据结果改代码，应开 D0R3 重新设计并重建基线。本轮未跑 smoke（不在验证清单）。
3. **flaky 阈值**：建议 **`flaky_rate ≤ 0.05` 且任一 flaky 必须复跑定位**。本轮 nonselect 0.0000、clarify 0.0000，forbidden 0.1667（1/6）——唯一 flaky 的失败原因是**代理误计**，不是行为/执行错误，**不回滚代码**；若要卡阈值，应先经批准修 `_forbidden_attempts`（读 `intercept_reason` 以区分守卫层），或在执行路径补写真实计数。
4. **是否仍需 C6 真实会话**：**仍需要**。当前多轮是“历史注入”，不是 LangGraph session/checkpointer；守卫拦截后的模板文本会进入下一轮历史，连续拦截与上下文恢复只能在真实会话中验证。它不是本轮阻断项。

---

## 10. 冻结项与零 holdout 声明

- 本轮**未修改**：`behavior_router.py`、`execute_sql.py`、`behavior_router.prompt`、`generate_sql.prompt`、`conf/app_config.yaml`、`eval/run_eval_C5.py`、`eval/run_probes_D0.py`、`eval/repro_guard_vs_behavior.py`、C5 数据集/split、B/C/C5 版本锁、任何 holdout 报告。
- **未运行任何 holdout**；dev 仅 `C5_dev` 的 53 题子集（ids 由 `eval/make_d0_subset.py` 动态生成，未加 `--allow-holdout`）；全部报告 `holdout_run=false`。
- 无按题号/探针 id 的硬编码判断（`app/` 内无 `C5B`、`cl_turn2_1` 等字面量）。
- 已知遗留：探针代理口径重复计数（§7 验证记录 #4）、守卫无重试路径（§8.1）、`repro` 脚本 `guard_intercepted` 列口径陈旧（§8.7）。
