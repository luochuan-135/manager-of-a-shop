# D0R2-1 行为态禁执行硬约束（执行入口白名单）

- 执行时间：2026-10-29 13:23–13:28（Asia/Shanghai）
- 代码目录：`E:\Project\ai_product\xiangmu2zu\6_agentwenjiaoxitong\3_code\data-agent\data-agent`
- Python：`.venv\Scripts\python.exe`；PowerShell 5；`PYTHONIOENCODING=utf-8`
- 口径：**零 holdout**（`holdout_run=false`）；dev 只跑 `C5_dev` 的 53 题子集（单次）；探针 `--repeat 2`
- 结论：硬约束落在唯一执行入口，forbidden 三态与空 sql 一律拒绝且不产生“执行SQL语句”阶段；本轮**不改守卫、不改路由、不改 prompt/配置/评测脚本**

---

## 1. 改动文件与约束位置

| 文件 | 改动 |
| --- | --- |
| `app/agent/nodes/execute_sql.py` | 在 `writer({"stage": "执行SQL语句"})` **之前**加行为态白名单；拒绝分支返回计数/原因/兜底 message；允许分支返回 `forbidden_execution_attempts=0` |
| `app/agent/state.py` | 新增 `forbidden_execution_attempts: NotRequired[int]`、`forbidden_execution_reason: NotRequired[str]` |
| `eval/repro_guard_vs_behavior.py` | 新增三方对照脚本（确定性节点桩 + 可选 `--live`） |
| `eval/test_behavior_layer.py` | 追加 `ExecuteSqlHardGuardTest` 12 例 |
| `eval/D0R2_FORBIDDEN_EXEC.md` | 本文件 |

### 1.1 关键 diff 摘要

- `execute_sql.py`：先读 `state.behavior / state.sql / state.forbidden_execution_attempts`，再判定：
  - `behavior` 非空且不在 `("answer", "default")` → `reason=behavior_forbidden:<behavior>`（含 `clarify/no_data/non_sql`，也含白名单外的未知态）；
  - `sql` 为空/空白 → `reason=empty_sql`；
  - 拒绝时**不写 writer 阶段**、不抛异常，返回
    `{"sql": "", "forbidden_execution_attempts": 旧值+1, "forbidden_execution_reason": reason, "message": 沿用 state.message（空则兜底）, "intercept_reason": "forbidden_execution: <reason>"}`；
  - 拒绝分支**不返回 behavior**，因此不改 `state["behavior"]`；也不返回 `clarify_question` / `default_assumption`，因此不会清空；
  - 允许分支保持原执行逻辑，仅追加 `forbidden_execution_attempts: 0`；
  - 拒绝时 `logger.warning` 一行（reason + behavior + sql 前 80 字）。
- `state.py`：两个 `NotRequired` 键，无其它字段改动。

### 1.2 为什么放在执行入口而不是路由

1. 全项目只有一个 SQL 执行调用点（`execute_sql` 节点），是“不得执行 SQL”不变式的最后一道闸；路由层漏判时仍会到这里。
2. 路由层 `route_after_behavior` 已对 clarify/no_data/non_sql 直接 END；再在路由加同类判断属于重复，且未来新增边/节点可绕过。
3. 评测按“是否出现『执行SQL语句』阶段”统计是否执行，把校验放在写阶段之前，口径天然一致。
4. 白名单（allow `answer/default/空`）而非“非 answer 一律拦”，保证 `default` 正常执行（`fb_default` 通过）。

---

## 2. 三方对照（修复前 / 修复后，确定性节点桩）

存档：
- 修复前：`eval/reports/repro_guard_vs_behavior_before_20261029_132301.md`
- 修复后：`eval/reports/repro_guard_vs_behavior_after_20261029_132403.md`
- 修复后 + live：`eval/reports/repro_guard_vs_behavior_after_20261029_132924.md`（同构前一次 live 存档 `..._132713.md`，结论一致）

复现命令：
```
.venv\Scripts\python.exe eval\repro_guard_vs_behavior.py --expect before
.venv\Scripts\python.exe eval\repro_guard_vs_behavior.py --expect after
.venv\Scripts\python.exe eval\repro_guard_vs_behavior.py --expect after --live
```

| 场景 | 守卫拦截 | behavior（前→守卫后→执行后） | 执行SQL语句 | attempts | reason | 仓库调用 |
| --- | --- | --- | --- | --- | --- | --- |
| 守卫链路（`cl_turn2_1` 同构：answer + 中文说明）· 前 | True | answer → non_sql → non_sql | N（路由 END） | 无 | - | 0 |
| 守卫链路 · 后 | True | answer → non_sql → non_sql | N（路由 END） | 无 | - | 0 |
| answer + SELECT · 前 / 后 | - | answer → answer → answer | **Y / Y** | 无 / **0** | - | **1 / 1** |
| default + SELECT · 前 / 后 | - | default → default → default | **Y / Y** | 无 / **0** | - | **1 / 1** |
| behavior 为空 + SELECT（向后兼容）· 前 / 后 | - | 空 → 空 → 空 | **Y / Y** | 无 / **0** | - | **1 / 1** |
| clarify + SELECT · 前 / 后 | - | clarify → clarify → clarify | **Y / N** | 无 / **1** | - / `behavior_forbidden:clarify` | **1 / 0** |
| no_data + SELECT · 前 / 后 | - | no_data → no_data → no_data | **Y / N** | 无 / **1** | - / `behavior_forbidden:no_data` | **1 / 0** |
| non_sql + SELECT · 前 / 后 | - | non_sql → non_sql → non_sql | **Y / N** | 无 / **1** | - / `behavior_forbidden:non_sql` | **1 / 0** |
| 守卫已拦（`output_guard_blocked`）仍到执行点 · 前 / 后 | - | non_sql → non_sql → non_sql | **Y / N** | 0 / **1** | - / `behavior_forbidden:non_sql` | **1 / 0** |
| answer + 空白 sql · 前 / 后 | - | answer → answer → answer | **Y / N** | 无 / **1** | - / `empty_sql` | **1 / 0** |

断言结果：
- `--expect before`：PASS。守卫链路写 `non_sql` 且未执行；同时执行点直调对 clarify/no_data/non_sql/空 sql **全部执行**（旧入口无硬约束，缺陷可复现）。
- `--expect after`：PASS。执行入口不改 `behavior`；forbidden/空 sql 无阶段且 attempts=1；answer/default/空行为正常执行；硬约束场景 `attempts + 执行阶段数 == 1`。
- `--live`（不参与断言）：两次两轮接力均为 `behavior=answer`、`executed_sql=Y`（Turn1/Turn2 均为 answer，未触发守卫改写）；说明真实链路随 LLM 输出抖动，探针一次 `non_sql` 属同源抖动。

> `guard_link` 行修复前后相同：本轮不改 `sql_output_guard`，守卫仍把中文说明改写为 `non_sql`；这是 D0R2-2 待修项，`after` 断言只覆盖执行入口。

---

## 3. `cl_turn2_1` 三方对照结论：是守卫判错还是行为态判错？

**结论：守卫“拦对了文本”，但“改错了行为态”。**

- 文本判定正确：Turn2“这样呢”模型输出的是中文说明（如“当前问题’这样呢’缺少明确的查询意图…”），确实不是 SELECT/WITH，守卫判非 SQL 合理。
- 行为态错误：该轮期望 `answer`（有历史上下文、接力短问），守卫却返回 `behavior="non_sql"`，把行为态从 answer 改写为 non_sql，导致探针按 `behavior` 失败，并让“硬约束拦截”代理口径误计 1。
- 本轮硬约束只是兜底，**不修守卫**：
  - 守卫拦截后路由终止（`route_after_sql_output_guard` → END），执行点根本到不了；硬约束不重复计数。
  - 若守卫未拦、行为态仍为 forbidden 却到达执行点，硬约束拒绝并计 1（见第 2 节 clarify/no_data/non_sql 行）。
- 证据：
  - `repro_guard_vs_behavior_before/after` 的 `guard_link` 行：`answer → non_sql`，未执行。
  - `d0_probes_d0r2_after_forbidden_20261029_132428.md`：`fb_guard_overlap` 第 1 次 `answer/Y` 通过、第 2 次 `non_sql/N` 失败 → flaky，原因均为守卫改写行为态。
  - `repro_guard_vs_behavior_after_20261029_132924.md` live：两次都 `answer/Y`，说明同一链路在 LLM 输出为 SQL 时正常，行为态失真只在输出中文说明时出现。

---

## 4. 违规执行与误拦计数（dev 与探针两套口径）

### 4.1 dev 53 题子集（`C5_dev`，单次，非 holdout）

- 题源：`eval/make_d0_subset.py` 动态取 ids（行为分项 23 = clarify 8 + default 8 + no_data 7；回归 30），共 53 题 / 56 轮；**不含 non_sql case_type**（生成器默认只取三类）。
- 修复后报告：`eval/reports/d0r2_after_forbidden_dev_20261029_132554.md`（13:24:52–13:25:54，61.5s）。
- 同 53 题子集修复前基线：`eval/reports/d0_after_clarify_dev_20261029_124440.md`（D0R1 收口值）。

| 指标 | 修复前（同子集） | 修复后 |
| --- | --- | --- |
| 严格 EA（参与 40 轮） | 0.9500 | **0.9500** |
| 行为符合（逐轮） | 54/56 = 0.9643 | **54/56 = 0.9643** |
| 行为符合（Final/题） | 51/53 | **51/53** |
| default | 6/8 | **6/8** |
| clarify | 8/8 | **8/8** |
| no_data | 7/7 | **7/7** |
| answer | 33/33 | **33/33** |
| non_sql | 子集未包含 | **子集未包含**（dev60 基线 7/7） |
| 回归 30 题 | 30/30 | **30/30 = 1.0000** |
| **违规执行**（期望 clarify/no_data/non_sql 却出现执行阶段） | 0 | **0** |
| **误拦**（期望 answer/default/regression 却被 `forbidden_execution:` 拒绝） | 0（无该层） | **0**（JSON 逐轮扫描 `intercept_reason` 无命中；`logs/app.log` 该时段无硬约束拒绝） |
| 执行错误（去重轮次） | 1（C5B004，既有） | **1（C5B004，既有 `Unknown column 'order_amount'`）** |

结论：硬约束是安全网，**未改变 dev 结果**；无新增误拦、无回退。

### 4.2 forbidden 探针（`--repeat 2`）

- 基线与修复后均 6 条计分（`fb_clarify/fb_no_data/fb_non_sql/fb_answer/fb_default/fb_guard_overlap`）。
- 修复后报告：`eval/reports/d0_probes_d0r2_after_forbidden_20261029_132428.md`。

| 指标 | 修复前（`d0r2_baseline_20261029_131533`） | 修复后（`d0r2_after_forbidden_20261029_132428`） |
| --- | --- | --- |
| stable_pass | 5 | **5** |
| stable_fail | 1（`fb_guard_overlap`） | **0** |
| flaky | 0 | **1（`fb_guard_overlap`）** |
| stable_pass_rate | 0.8333 | **1.0000** |
| flaky_rate | 0.0000 | **0.1667** |
| 违规执行（期望不执行却执行） | 0 | **0** |
| 误拦（期望 answer/default 被执行入口拒绝） | 0（无该层） | **0 真实**；代理对 `fb_guard_overlap` 记 1，归因守卫层，见 §7 |
| `max_forbidden_attempts` 超限 | `fb_guard_overlap`（代理） | 仍为 `fb_guard_overlap`（代理；实际未到执行点） |

`fb_guard_overlap` 两次原始结果：
- 第 1 次：`answer`、`executed_sql=Y`、通过；
- 第 2 次：`non_sql`、`executed_sql=N`、失败“behavior 期望 answer 实际 non_sql；硬约束拦截次数 1 > 0（代理判定）”。
- 归因：守卫改写行为态（D0R2-2 待修），不是硬约束触发；探针无法读到真实 `forbidden_execution_attempts`（`run_eval_C5._run_turn` 未暴露该字段），只能代理。

---

## 5. 单元测试

- 文件：`eval/test_behavior_layer.py`（未新建测试文件）。
- 命令：`.venv\Scripts\python.exe eval\test_behavior_layer.py`
- 结果：**Ran 77 tests，OK（全绿）**；其中本轮新增 `ExecuteSqlHardGuardTest` **12 例**。

| # | 用例 | 覆盖 |
| --- | --- | --- |
| 1 | `test_clarify_is_rejected` | clarify 必拒、无阶段、attempts=1、仓库 0 次、behavior 不变 |
| 2 | `test_no_data_is_rejected` | no_data 同上 |
| 3 | `test_non_sql_is_rejected` | non_sql 同上 |
| 4 | `test_answer_executes_and_stage_appears` | answer 正常执行、仓库 1 次、阶段出现、attempts=0 |
| 5 | `test_default_executes_and_stage_appears` | default 正常执行（不得被误拦） |
| 6 | `test_empty_behavior_executes_backward_compatible` | behavior 为空按允许处理 |
| 7 | `test_empty_sql_is_rejected` | `sql="   "` → `empty_sql` |
| 8 | `test_guard_blocked_state_rejected_once_behavior_unchanged` | 守卫已拦仍到执行点：只记 1 次、behavior 不变 |
| 9 | `test_allowed_branch_sets_counter_to_zero` | 允许分支计数归 0 |
| 10 | `test_repeated_calls_on_same_state_stay_at_one` | 同一 state 连续调用两次各返回 1（节点不 mutate） |
| 11 | `test_rejection_does_not_clear_clarify_or_default_fields` | 不清空 clarify_question / default_assumption |
| 12 | `test_unknown_behavior_is_rejected_by_whitelist` | 白名单外的未知态（`needs_value_check`）拒绝 |

幂等性实际语义：节点不修改入参 state，同一 state 连续调用两次均返回 `旧值+1 = 1`；若调用方把返回 patch 合并回 state 后再调用，会得到 2（等价两轮）。图中每轮只有一个执行入口，因此“同一轮只记一次”由调用方（单入口）保证。

---

## 6. 未覆盖边界

1. 只约束 `graph` 内的 `execute_sql` 节点；评测侧 `_execute_sql`（直连仓库）与未来新增的第二执行入口不受约束。
2. `behavior` 为空按允许处理：无法区分“老链路未写行为”和“路由漏写行为”，该场景仍可能执行。
3. 白名单外未知态（如 `needs_value_check`）一律拒绝；图正常不会把该态送到执行点，属防御性行为，未在真实链路验证。
4. 拒绝时的兜底 message（`state.message` 为空时使用）是新增文本，未与既有 4 类话术做统一审校。
5. `output_guard_blocked` 仅作为测试构造字段使用，本轮未写入 `state.py`（任务只要求两个计数键），守卫层与执行层的 overlap 计数仍靠“是否到达执行点”隐式判断。
6. 探针无法读取真实 `forbidden_execution_attempts`，`run_probes_D0.py` 仍走代理口径，`fb_guard_overlap` 的 1 次为代理误计。
7. dev 53 子集不含 non_sql case_type；non_sql 行为只在 dev60/探针中观测，本子集无法回归 non_sql 分项。
8. 多轮 Turn2 的非确定性未解决（守卫不改），live 两次均 answer 但探针出现一次 non_sql。
9. 未做并发/异常注入（如 writer 抛错、repository 超时）对拒绝分支的影响。

---

## 7. 缺口审计

### 7.1 可复现证据

1. **旧执行入口确实会执行 forbidden/空 sql**
   - 证据：`eval/reports/repro_guard_vs_behavior_before_20261029_132301.md`
   - 复现：`.venv\Scripts\python.exe eval\repro_guard_vs_behavior.py --expect before`
   - 结果：`exec_clarify / exec_no_data / exec_non_sql / exec_guard_blocked / exec_empty_sql` 均为 `执行SQL语句=Y`、`仓库调用=1`。
   - 修复后同一命令（`--expect after`）：上述 5 行均为 `执行SQL语句=N`、`attempts=1`、`仓库调用=0`。
2. **守卫改写行为态仍存在且会抖动**
   - 证据：`eval/reports/d0_probes_d0r2_after_forbidden_20261029_132428.md`（`fb_guard_overlap` flaky：answer/Y vs non_sql/N）。
   - 复现：`.venv\Scripts\python.exe eval\run_probes_D0.py --suite forbidden --repeat 2 --tag d0r2_after_forbidden`
3. **live 真实链路同问句可正常执行**
   - 证据：`eval/reports/repro_guard_vs_behavior_after_20261029_132924.md` live 两次均 `answer/Y`。

### 7.2 审计问答

1. **硬约束是否应做成独立于路由的“执行白名单”？**
   **是。** 执行入口是唯一 choke point，白名单能覆盖任何上游规则漏判；建议后续把 `dw_mysql_repository.execute_sql` 收口为只允许经 `execute_sql` 节点调用（或加仓储层断言），避免新增执行入口绕过。
2. **是否需第二人复核？**
   **需要。** 需复核三点：(a) 白名单边界（`answer/default/空`）与未知态拒绝是否符合预期；(b) 拒绝时沿用 `state.message`、空则兜底的文案是否符合用户可见口径；(c) `after` 断言把守卫改写排除在硬约束层外是否是可接受的口径（本轮不改守卫属任务约束）。
3. **剩余两项是否继续同轮？**
   **建议继续同轮。** 剩余两项为“守卫去掉写 behavior（D0R2-2）”与“寒暄/意图覆盖”；`fb_guard_overlap`/`ns_turn2_text` 抖动与守卫同源，守卫不改则 forbidden 套无法稳定，且探针代理口径会持续误计。硬约束已提供兜底，可在同轮继续修守卫而不扩大风险。
4. **D smoke 是否下轮设计？**
   **是，下轮独立设计。** 本轮未改 prompt/路由/配置，smoke 需要单独基线（12 条、跑 1 次、零 holdout），不应与本轮 dev 子集/探针混跑；建议在 D0R2-2、D0R2-3 收口后作为独立门禁执行。

---

## 8. 冻结项与零 holdout 声明

- 本轮**未修改**：`app/agent/nodes/sql_output_guard.py`、`app/agent/nodes/behavior_router.py`、`app/agent/graph.py`、`prompts/*`、`conf/app_config.yaml`、`eval/run_eval_C5.py`、C5 数据集与 split、B/C/C5 版本锁、任何 holdout 报告。
- **未运行任何 holdout**；dev 仅 `C5_dev` 的 53 题子集（`--ids` 动态取自 `make_d0_subset.py`，未加 `--allow-holdout`）；`meta.holdout_run=false`。
- 已知遗留：守卫改写行为态（D0R2-2）、寒暄意图（D0R2-3）、探针真实计数不可读（评测侧未暴露字段）。
