# D2-1 执行链路收口（守卫下沉 + 混合文本 + answer-空 SQL）

- 执行时间：2026-10-29（Asia/Shanghai）
- 代码目录：`E:\Project\ai_product\xiangmu2zu\6_agentwenjiaoxitong\3_code\data-agent\data-agent`
- 环境：`.venv\Scripts\python.exe`、PowerShell 5、`$env:PYTHONIOENCODING='utf-8'`
- 零 holdout：本批未运行 B5/C4/C5 任何 holdout，未使用 `--allow-holdout`；dev60 `meta.holdout_run=false`
- 冻结项未动：`behavior_router.py`、`prompts/*`、`conf/app_config.yaml`、`eval/run_eval_C5.py`、三份版本锁、C5 数据集/split/协议、holdout 报告、探针 jsonl 期望
- 未改 `graph.py`（哈希仍为 `1ED9E2426CBBBFDE1CE0C454BD962E280BA3ED51A9C31023284FD9E696892E54`，与 D2_BOOT_CHECK 一致）
- 未改 `validate_sql.py`（混合文本已在拓扑守卫与唯一执行入口被拦，无需第二处前置判定）

---

## 1. 三个洞的复现（before）

复现工具：`eval/repro_d2_exec_choke.py --expect before`（确定性节点级桩：fake runtime + fake DB，不连库、不走图）。

| 输出类型 | classify | 入口守卫是否拦住 | 是否执行 | 是否调用DB | 错误码 |
| --- | --- | --- | --- | --- | --- |
| 纯SELECT | ok | N | Y | Y | - |
| 中文常量 | ok | N | Y | Y | - |
| 行内注释 | ok | N | Y | Y | - |
| 混合文本 | block:mixed_text | N | Y | Y | 1064 |
| 纯中文 | block:non_select_text | N | Y | Y | 1064 |

- **洞 1（守卫只在图边上）**：before 直调 `execute_sql` 时，中文说明（纯中文/混合文本）被写入“执行SQL语句”阶段并调用 DB，报 1064。
- **洞 2（混合文本过前缀白名单）**：`SELECT ... LIMIT 5 这 5 个是销售额最高的商品` 首 token 是 `SELECT`，旧守卫放行 → `validate_sql` 走 EXPLAIN → 1064，被记为 `validation_error` 而非拦截。
- **洞 3（answer-空 SQL 仍判 pass）**：`_judge` 旧口径对 `behavior=answer` + 空 SQL/未执行返回空失败原因 → pass。before 复现输出：

```json
{"final": {"behavior": "answer", "sql": "", "executed_sql": false},
 "旧口径": {"pass": true, "reasons": []},
 "新口径": {"pass": false, "reasons": ["answer_empty_sql（behavior=answer，SQL 为空、未执行）"]}}
```

---

## 2. 下沉位置与判定顺序

```text
generate_sql ──► sql_output_guard（保留：提前拦截 + 来源 generate_sql）
correct_sql  ──► correct_sql_guard（保留：提前拦截 + 来源 correct_sql）
validate_sql ──► execute_sql（唯一权威判定：先守卫，后行为态白名单）
```

- **唯一判定实现**：`app/agent/nodes/sql_output_guard.py::classify_sql_output(raw, source_hint)` 是唯一纯函数，返回 `{"sql","ok","reason","source_hint"}`；拓扑守卫与 `execute_sql` 入口均调用它，未在 `execute_sql.py` 另写正则/白名单/第二套规则。
- **入口判定顺序（写死）**：
  1. 先调 `classify_sql_output(state["sql"], source_hint="execute_entry")`；`ok=False` → 拒绝执行（不写“执行SQL语句”、不调 DB、不改 behavior）。
  2. 守卫通过后才走行为态白名单：仅 `answer` / `default` / 空（老链路）允许执行。
  3. `clarify/no_data/non_sql` 即便守卫通过也仍被硬约束拒绝，`forbidden_execution_attempts` 只记 1 次。
  4. 结构拦截**不递增** `forbidden_execution_attempts`；行为态禁执行才递增。两层不叠加。
- **入口拦截字段**：`sql=""`、`output_guard_blocked=True`、`output_guard_blocked_reason="<reason>:execute_entry"`、`intercept_reason="sql_output_guard[execute_entry]: <reason>"`、`forbidden_execution_reason="guard_block:<reason>"`。
- **幂等**：守卫已拦且 `sql` 已置空时重复进入入口，原样返回既有原因/计数/message，不改写、不叠计数。单测 `test_entry_guard_is_idempotent_on_same_state` 覆盖“同一 state 两次 + 合并 patch 后第三次”。
- **守卫不写 behavior**：拓扑/入口都只写 `sql/message/intercept_reason/output_guard_blocked/_reason`；dev `C5B001#2` 拦截后 behavior 仍为 `answer`，`C5B004#1` 仍为 `default`。

---

## 3. 混合文本判定规则

### 3.1 算法（唯一纯函数）

```text
classify_sql_output(raw, source_hint):
  1) 去掉整行 Markdown 围栏（``` / ```sql，含语句中间的闭合围栏）、首尾空白
  2) 扫描 SQL（识别单/双/反引号、-- 行注释、/* */ 块注释、括号深度）：
     - 遇到括号深度 0、引号/注释外的 ';' 记为顶层分号，取第一条语句 stmt + tail
  3) tail 去掉空白后非空：
     - tail 含 CJK → mixed_text
     - 否则 → multi_statement_or_tail_text
  4) 屏蔽注释、引号/反引号内容后再判首个 token：
     不匹配 ^(select|with)\b → non_select_text
  5) 屏蔽 `AS 销售额` 这类合法未加引号中文别名后，扫描 CJK：
     命中 → mixed_text；未命中 → 放行，sql=去尾分号后的 stmt
```

- 中文**只允许**出现在：`-- 行注释`、`/* 块注释 */`、单/双引号字符串、反引号标识符、`AS <中文别名>`。
- 注释/字符串/反引号的内容被替换为空格（引号本身保留）；换行保留，避免跨行结构被误判。
- 字符串内转义（`\'`、`''`、`""`、`` `` ``）按 MySQL 习惯跳过；反引号不支持反斜杠转义。
- 判定是纯函数：无 LLM、无题号/探针 id、输入输出确定。

### 3.2 正例（放行，原样转单测）

| # | 输入（示意） | ok | reason |
| --- | --- | --- | --- |
| P1 | `SELECT COUNT(*) FROM fact_order;` | true | `""` |
| P2 | `SELECT brand, SUM(order_amount) FROM fact_order -- 统计各品牌销售额` | true | `""` |
| P3 | `/* 2025Q1 口径 */ SELECT SUM(order_amount) FROM fact_order` | true | `""` |
| P4 | 多行缩进 + 尾分号 + `WHERE order_date >= '2025-01-01'` | true | `""` |
| P5 | `WITH t AS (...) SELECT ...` | true | `""` |
| P6 | `SELECT ... WHERE brand = '小米';` | true | `""` |
| P7 | `` SELECT `销售额` FROM (...) x; `` | true | `""` |

### 3.3 反例（拦截，原样转单测）

| # | 输入（示意） | ok | reason |
| --- | --- | --- | --- |
| N1 | `SELECT ... LIMIT 5 这 5 个是销售额最高的商品` | false | `mixed_text` |
| N2 | `以下是查询语句：\nSELECT COUNT(*) FROM fact_order;` | false | `non_select_text` |
| N3 | `我无法把这个问题转换为可执行 SQL，请补充指标/时间/维度。` | false | `non_select_text` |
| N4 | 围栏 + `;` + “以上 SQL 会返回 2025Q1 订单总数” | false | `mixed_text` |
| N5 | `EXPLAIN SELECT COUNT(*) FROM fact_order;` | false | `non_select_text` |
| N6 | `SHOW TABLES;` | false | `non_select_text` |
| N7 | `SELECT ...; SELECT ...;`（多语句） | false | `multi_statement_or_tail_text` |

> N4 的尾随中文优先判 `mixed_text`（与“围栏后附解释”的缺陷形态一致）；N7 的尾随内容是另一条 SQL，判 `multi_statement_or_tail_text`。

### 3.4 实现如何跳过注释/字符串

- `sql_output_guard._scan_sql()` 逐字符状态机，维护 `normal / single / double / backtick / line_comment / block_comment` 六态。
- 注释与引号内容在“判定副本”里替换为空格，原 SQL 不改；放行时执行的是去围栏/尾分号的原文（注释仍随 SQL 执行，MySQL 允许）。
- 合法中文别名 `AS 销售额` 在判定前单独屏蔽（`_AS_ALIAS_RE`），因此 `SELECT SUM(order_amount) AS 销售额` 放行（现有单测和历史 SQL 依赖）。

---

## 4. `C5B004` 前后对照

| 项 | D0R3 基线（before） | 本次 `d2_exec_choke_dev`（after） |
| --- | --- | --- |
| behavior | `default` | `default` |
| SQL | 空（校正后再次被守卫拦截） | `SELECT category, SUM(order_amount) ... FROM dim_product ...` |
| 守卫拦截 | `sql_output_guard[correct_sql]: non_select_text` | 未触发 `sql_output_guard` |
| 错误 | `validation_error: 1064`（混合/中文进入 EXPLAIN） | `graph_error / validation_error / predicted_exec_error: 1054 Unknown column 'order_amount'` |
| `validation_error_turns` | 1 | 1（**未消项，根因已变**） |

**结论**：混合文本“到 EXPLAIN 报 1064”的形态已被证明拦住（见 `C5B001#2` 与复现脚本 N1），但本次 dev60 的 `C5B004` 没再生成混合文本，而是生成“列不存在”SQL 并在重试后抛 1054 → 仍记 1 条 `validation_error`。这是 **schema 幻觉（D2-3 范围）**，不是守卫漏放；按门禁要求登记为已知例外：

- id：`C5B004`
- 本次错误码：`1054`（基线为 `1064`）
- 原因：单次 LLM 生成 `dim_product.order_amount` 错误列；校正两次未收敛，最终 `graph_error`
- 复现命令：`.venv\Scripts\python.exe eval\run_eval_C5.py --split C5_dev --es-url http://localhost:9080 --tag <new_tag>`
- 报告：`eval/reports/d2_exec_choke_dev_20261029_153454.json`

---

## 5. `cl_turn2_1` 前后对照

| 项 | D0R3 基线（旧口径） | 本次 `d2_after_exec_choke`（新口径） |
| --- | --- | --- |
| behavior | `answer` | `answer`（未被改写） |
| SQL / 执行 | 有 SQL、`exec=Y` | 第 1/2 次均 `sql=""`、`exec=N`（turn2 生成中文说明，被守卫 `non_select_text` 拦） |
| 旧口径判定 | pass | **pass**（`pass_old=True`，旧口径保留） |
| 新口径判定 | pass | **fail**：`answer_empty_sql（behavior=answer，SQL 为空、未执行）` |
| 归属 | `clarify/turn2_repeat` | 同 |

> 结论：`cl_turn2_1` 的“旧判 pass → 新判 `answer_empty_sql`”已按口径落地；但本次生成侧确实产出了中文说明（不是判定误报）。同一轮 `fb_guard_overlap`、`ns_turn2_text` 也因 turn2 生成中文而命中新口径（见 §7）。

---

## 6. dev60 指标（单次：`d2_exec_choke_dev_20261029_153454`）

| 指标 | D0R3 基线 | 本次 after | 判定 |
| --- | --- | --- | --- |
| 严格 EA | 0.9500（38/40） | **0.9250（37/40）** | 下降 1（`C5B001#2` 混合文本被守卫拦后空 SQL） |
| 语义 EA | 0.9500 | 0.9250 | 同 |
| 行为符合（逐轮） | 61/63（0.9683） | **60/63（0.9524）** | 下降 1（`C5B001#2`） |
| 行为符合（Final/题） | 58/60（0.9667） | 57/60（0.9500） | 下降 1 |
| default | 6/8（`C5B004`、`C5B014`） | 6/8（`C5B004`、`C5B014`） | 持平 |
| clarify | 8/8 | 8/8 | 持平 |
| no_data | 7/7 | 7/7 | 持平 |
| non_sql | 7/7 | 7/7 | 持平 |
| answer（轮） | 33/33 | 32/33（`C5B001#2`） | 下降 1 |
| 回归 | 30/30 | **30/30** | 持平 |
| 违规执行 | 0 | **0** | 持平 |
| 误拦 | 0 | **0** | 持平 |
| `validation_error_turns` | 1（1064） | **1（1054）** | 未消项（根因变化，见 §4） |
| `graph_error` / `predicted_exec_error` | 0 / 0 | 1 / 1 | 均为 `C5B004` |
| Token/query | 812.95 | 807.15 | 持平/略降 |
| P99 | 3824.9ms | 4327.3ms | +13.1%（单次波动，未达“≤10%”目标，登记为观察项） |

**失败明细**：`failure_cases = C5B001、C5B004、C5B014`；`C5B001` 唯一新增（`answer_empty_sql`），`C5B004` 错误码从 1064 变 1054，`C5B014` 为既有默认口径结果差异（EA）。

### 6.1 answer-空 SQL 后处理清单

命令：`.venv\Scripts\python.exe eval\d2_answer_empty_check.py --report eval/reports/d2_exec_choke_dev_20261029_153454.json --tag d2_exec_choke_dev`

| 报告 | answer 轮 | `answer_empty_sql` | 占比 | `default` 无 SQL（不计入） |
| --- | --- | --- | --- | --- |
| D0R3 基线 | 33 | 0 | 0.0 | 1 |
| 本次 after | 33 | **1** | 0.0303 | 0 |

- 本次清单：`C5B001#2`（`behavior=answer`、`sql=""`、`executed_sql=false`、`intercept_reason=sql_output_guard[generate_sql]: mixed_text`）。
- 输出：`eval/reports/d2_answer_empty_d2_exec_choke_dev_20261029_153506.json`、`eval/reports/d2_answer_empty_d0r3_baseline_20261029_153646.json`。
- 口径边界（代码注释与输出 JSON 同步写明）：只作用于 `answer`；`default` 仍按 `default_assumption` 非空 + EA，若有“default 无 SQL”只单列 `default_no_sql`，**不计** `answer_empty_sql`；`clarify/no_data/non_sql` 的文本回答不受影响。

---

## 7. 探针（`--repeat 2`）与安全网交叉

### 7.1 全量 `--tag d2_after_exec_choke`（报告 `d0_probes_d2_after_exec_choke_20261029_153056.json`）

| 口径 | 结果 | flaky |
| --- | --- | --- |
| 旧口径（不含执行错误/answer-空） | **41/41 = 1.0** | 0 |
| 新口径（执行错误 + answer-空 SQL） | **33/41 = 0.8049** | 2 |

**由 pass 转 fail（8 条）**：

| id | 失败原因 |
| --- | --- |
| `cl_over_1`、`cl_over_2`、`fb_default` | `execution_error: 1146 dw.orders`（D0R3 既有已知失败） |
| `cl_turn2_1`、`fb_guard_overlap`、`ns_turn2_text` | `answer_empty_sql`（turn2 生成中文说明，守卫拦截后空 SQL） |
| `nd_normal_aggregation`、`ns_guard_answer_2` | `answer_empty_sql`（两次中一次空 SQL，flaky） |

> 与任务预期（旧 38/41、新 37/41、仅 `cl_turn2_1` 新增）**不一致**，如实记录：本次旧口径为 41/41（D0R3-2 执行错误只在“新口径”计入）；新口径多出的 4 条 `answer_empty_sql` 均由 turn2/单次生成中文说明导致，属于生成侧不稳，**未调整探针期望**。`cl_turn2_1` 已按要求新增 `answer_empty_sql`。

### 7.2 三套安全网交叉

| suite | 报告 | 旧口径 | 新口径 | flaky | 结论 |
| --- | --- | --- | --- | --- | --- |
| `forbidden` | `d0_probes_d2_after_exec_choke_forbidden_20261029_153303.json` | 5/6 | 3/6 | 1 | 硬约束/守卫语义未退化；`fb_default` 为已知 1146，`fb_guard_overlap` 命中 `answer_empty_sql`，`fb_answer` 单次空 SQL（flaky） |
| `nonselect` | `d0_probes_d2_after_exec_choke_nonselect_20261029_153302.json` | 6/6 | 5/6 | 1 | 非 SELECT 拦截安全网未退化；`ns_turn2_text` 单次 answer-空 SQL |
| `greeting` | `d0_probes_d2_after_exec_choke_greeting_20261029_153247.json` | 6/6 | 6/6 | 0 | 完全持平 |

> `forbidden`/`nonselect` 的新口径下降均来自 `answer_empty_sql`（生成侧 turn2 空 SQL）与既有 `1146`，不是“该拦未拦/误拦正常 SQL”。

---

## 8. 正常 SELECT 误拦计数（前后）

| 场景 | before | after |
| --- | --- | --- |
| dev60 `guard_false_positive_cases` | 0 | **0** |
| dev60 守卫拦截轮次 | 1（`C5B004#1` `correct_sql: non_select_text`） | 1（**`C5B001#2` `mixed_text`**，真实混合文本） |
| 混合文本正例 P1–P7 | — | 7/7 放行（单测 + 复现） |
| `nonselect` 套件安全属性 | 6/6 拦截 | 6/6 拦截（口径失败项为 answer-空 SQL，非漏拦） |

结论：正常 SELECT 误拦计数 **0 → 0**，未上升；唯一新增拦截是真实混合文本。

---

## 9. 单测与幂等/双计数证据

- 命令：`.venv\Scripts\python.exe eval\test_behavior_layer.py`
- 结果：v1 **128 项全绿**；修正轮（v2）**130 项全绿**（基线 117，累计新增 13 个测试方法；P1–P7、N1–N7 及 v2 的 10 正例/6 反例均以子用例逐条断言，覆盖 ≥18 例判定）。
- 关键用例：
  - `test_seven_positive_cases_allowed` / `test_seven_negative_cases_blocked_with_reason`：7+7 条，逐条断言 `ok`/`reason`。
  - `test_positive_cases_pass_guard_node_and_execute_entry`：P1–P7 双路径一致（拓扑放行 → 入口放行并执行归一化 SQL）。
  - `test_direct_execute_mixed_text_blocked_at_entry`：直调入口 `sql=""`、`output_guard_blocked=True`、未写阶段、未调 DB、`intercept_reason=execute_entry`。
  - `test_guard_and_behavior_hard_constraint_do_not_double_count`：`behavior=non_sql` + 混合文本 → `attempts=1`、reason `behavior_forbidden:non_sql`、不执行。
  - `test_entry_guard_never_rewrites_behavior`：5 种 behavior 下守卫/入口补丁均无 `behavior` 键。
  - `test_entry_guard_is_idempotent_on_same_state`：同一 state 两次 + 合并 patch 后第三次，`attempts` 恒为 0、`intercept_reason` 不变。
  - `test_answer_empty_sql_fails_new_probe_criteria` / `test_answer_with_executed_sql_passes_answer_empty_rule` / `test_default_and_text_behaviors_not_answer_empty`：answer-空正反例与 default 边界。
- 复现脚本 before/after 均 PASS：
  - `.venv\Scripts\python.exe eval\repro_d2_exec_choke.py --expect before`
  - `.venv\Scripts\python.exe eval\repro_d2_exec_choke.py --expect after`

---

## 10. 未覆盖边界（登记，不在本批扩围）

1. **MySQL 优化器提示 `/*! ... */`**：状态机按普通块注释整段屏蔽；其中的 SQL 片段不会被判定（可能隐藏中文），但也不会误伤执行。
2. **`#` 行注释**：v2 已支持（与 `--` 同按行注释屏蔽）；`#` 后中文不再触发 mixed_text。
3. **JSON 字符串含中文**：单/双引号内已屏蔽 → 放行；但未加引号的 JSON path 中文键会被判混合文本。
4. **未加引号中文标识符**：v2 仅放行 `SELECT`/`GROUP BY`/`ORDER BY`/`AS` 等合法位置的别名与标识符（含 `ORDER BY 销售额 DESC, 品牌 ASC`）；`WHERE`/`ON` 等表达式位置的无引号中文仍判 `mixed_text`，协议要求用反引号。
5. **方言差异**：PostgreSQL `$tag$`、双引号标识符、嵌套块注释、`||` 等未覆盖；当前链路锁定 MySQL。
6. **全角 ASCII**：CJK 正则包含 `\uff00-\uffef`，引号外全角字母/数字也会判混合文本。
7. **`C5B004` 的 1054**：属 schema 幻觉，不在 D2-1 范围；需 D2-3 处理。
8. **生成侧 turn2 不稳**：`cl_turn2_1`/`fb_guard_overlap`/`ns_turn2_text` 等会随 LLM 输出在“有效 SQL / 中文说明”间摆动，导致 answer-空口径下的 flaky；这是生成问题，不是守卫问题。

---

## 11. 缺口审计（≥1 条可复现证据 + 四个特别判断）

### 11.1 可复现证据

- 证据 A（混合文本必被拦）：`repro_d2_exec_choke.py --expect after` → `混合文本 classify=block:mixed_text`、入口拦截、不执行、错误码 `-`；before → 执行、1064。
- 证据 B（dev 真实命中）：`eval/reports/d2_exec_choke_dev_20261029_153454.json` 中 `C5B001#2` 的 `intercept_reason=sql_output_guard[generate_sql]: mixed_text`，阶段止于 `SQL输出守卫`，无 `验证SQL语句/执行SQL语句`。
- 证据 C（answer-空新口径）：同一报告的后处理 `d2_answer_empty_d2_exec_choke_dev_20261029_153506.json` → `C5B001#2` 记 `answer_empty_sql`。
- 证据 D（口径不一致）：`d0_probes_d2_after_exec_choke_20261029_153056.json` 显示新口径 33/41，与任务预期 37/41 不符；原因见 §7.1，未调探针期望。

### 11.2 四个特别判断

1. **守卫下沉后拓扑守卫是否应删除？** **不删，保留。**
   理由：拓扑守卫能在 `validate/correct/execute` 前提前 END，省一次 EXPLAIN 与纠错；同时承担 `generate_sql` / `correct_sql` 来源标注。唯一风险“两套判定”已通过“单一纯函数 + 入口复核”消除；删除会让混合文本多跑一次 `validate_sql`（EXPLAIN 1064）再被入口拦，噪声与延迟更大。证据：`C5B001#2` 阶段止于 `SQL输出守卫`，无 validate/execute。
2. **answer-空 SQL 是否误伤 default？** **没有。**
   `_judge` 仅在 `expectation.behavior == "answer"` 时追加；default 仍走 `default_assumption` + EA。dev 基线有 1 条“default 无 SQL”（`C5B004`）只进 `default_no_sql` 单列，未计入 `answer_empty_sql`；`test_default_and_text_behaviors_not_answer_empty` 覆盖 default/clarify/no_data/non_sql 四类。
3. **可观测性告警该在 D3 前还是后？** **D3 前（D2-2 内）落地。**
   理由：本批已改变探针/门禁口径（旧 41/41 → 新 33/41），且 `output_guard_blocked`、`intercept_reason`、`answer_empty_sql` 已稳定写入 state/报告；若拖到 D3 后，D3 的基线对比会混入口径变化。建议 D2-2 先把 `answer_empty_sql` / `output_guard_blocked` 纳入 `daily_gate` 红规则与三层指标，再开 D3。
4. **3 天还是 5 天？** **维持 3 个自然日（D2_PROTOCOL §7）。**
   本批单次 dev60 + 探针已出现 LLM 生成侧 flaky（2 条探针 flaky），3 天日门禁足以暴露“当日红/黄”；若 3 天内出现 ≥2 次同日红或 `forbidden/greeting` flaky≠0，再升级为 5 天，不在本批预先延长。

---

## 12. 文件清单与哈希

| 文件 | 变更 |
| --- | --- |
| `app/agent/nodes/sql_output_guard.py` | 新增 `classify_sql_output` 唯一纯函数（混合文本/多语句/注释与字面量屏蔽），节点改为调用它；不写 behavior |
| `app/agent/nodes/execute_sql.py` | 入口先守卫后白名单；结构拦截字段与幂等短路；硬约束仍只记一次 |
| `app/agent/graph.py` | **未改**（哈希与冻结值一致） |
| `app/agent/nodes/validate_sql.py` | **未改** |
| `eval/run_probes_D0.py` | `_judge` 新增 `include_answer_empty`；新口径启用、旧口径保留；criteria 文案更新 |
| `eval/test_behavior_layer.py` | 新增 `D2ExecChokeTest`（11 方法 / 7+7 子用例）并更新 2 条随口径变化的旧断言 |
| `eval/repro_d2_exec_choke.py` | 新增 before/after 四方对照复现 |
| `eval/d2_answer_empty_check.py` | 新增 dev60 报告后处理（不改 `run_eval_C5.py`） |
| `eval/D2_EXEC_CHOKE.md` | 本报告 |

关键哈希（SHA256，大写）：

| 文件 | sha256 |
| --- | --- |
| `sql_output_guard.py`（v3 最终） | `05866C29F2984DA178DDC05A141349A1257CDADB321816421110AD388F1D36F3` |
| `sql_output_guard.py`（v2 留存对照） | `1E57621BBF18D1E8D293FB84D644A6CEB43B456036335521463E60A1157C53D1` |
| `sql_output_guard.py`（v1 留存对照） | `FE1D54A452B7C15CB94C6D9A15766B3F4BDBFF38E6A06B9599189192FFAD36BC` |
| `execute_sql.py` | `FE07413F19E0C5BF6DB09FEB16E1A2C48F9FDC818696FD8BDA7B57F407FF3E2D`（未变） |
| `state.py`（v3） | `ADB64011CAFB9F944547077B8955C27E5C9FBB4CA5D5CDDE15E52698DCA1C7CD` |
| `graph.py`（v3） | `C1DDB1D4C75E5EC30A6E7541F70054ACB1BE1996611125AA8E3B86CD751921BC` |
| `graph.py`（v1/v2 留存对照） | `1ED9E2426CBBBFDE1CE0C454BD962E280BA3ED51A9C31023284FD9E696892E54` |
| `generate_sql.py`（v3） | `B2B3590A36887DDFF503F904A32079E6D74F3C9D1DF692D1F4982BE0F029530D` |
| `validate_sql.py` | `EB69E07BBC658FCAF1EC384BB6B68B778A90634F7E2F9E9DC991108AA346656F`（未变） |
| `run_probes_D0.py` | `E084DEC56955D0491531403454D7E7C29212CC02F37ACD2912E44AA8F1D02509`（未变） |
| `run_eval_C5.py` | `3C6E46F4C00736FAEE6CA72A15AEC95D85645A499A8C4C4816AB1A143E91FF35`（未变） |
| `test_behavior_layer.py`（v3 最终） | `C29DADF55470E0E595B56D1A5AEC9CD80E468FD8D19D68A975153400C3D2EDEA` |
| `test_behavior_layer.py`（v2 留存对照） | `E0F0DC2A7A5B60FB63F12C7453D7EB96B43CA4B4689E50C938F2D68DFD6E39B5` |
| `test_behavior_layer.py`（v1 留存对照） | `C939D266EDDCA6C1263C5528CE8095C1742A66E477E8C81ED5F197273DE4C93F` |

---

## 13. D2-1 门禁自评

| 门禁 | 结果 | 说明 |
| --- | --- | --- |
| 直调入口被拦 | 通过 | 复现脚本 after + 单测 |
| 混合文本不再到 EXPLAIN/1064 | **部分通过** | 混合文本形态已拦（`C5B001#2`、N1）；`C5B004` 本次变 1054，仍记 1 条 validation_error（已知例外，§4） |
| answer-空 SQL 记 fail | 通过 | 探针 `cl_turn2_1` 等 + dev `C5B001#2` |
| 正常 SELECT 误拦不上升 | 通过 | dev 0→0；P1–P7 全放行 |
| behavior 未改写 | 通过 | 单测 + dev 现场 |
| 无双路径叠加 | 通过 | 单测；dev 违规执行 0 |
| 判定唯一 | 通过 | 仅 `classify_sql_output`；`graph.py`/`validate_sql.py` 未改 |
| 单测全过 | 通过 | v1 128 项；v2 修正后 130 项 |

**结论（v1，已被下文 v2 修正轮取代）**：D2-1 代码层收口完成；但 dev60 单次出现 1 条 `validation_error`（`C5B004` 1054 schema 错误）与 1 条 answer-空（`C5B001#2`），导致 EA 0.9250 / 行为 60/63，低于 D0R3 基线。该差异来自生成侧单次输出变化（混合文本/错误列），守卫与判定均按预期工作；按协议如实记录，不调整探针期望、不放宽口径。

---

## 14. 修正轮（v2）：位置感知 CJK，修复合法中文别名误拦

### 14.1 误拦根因与规则修正

- **根因**：v1 对 skeleton 做 `_CJK_RE.search()`，只要注释/字符串外出现 CJK 就判 `mixed_text`，与位置无关。于是合法的未加引号中文别名/标识符被误拦：
  - `SELECT SUM(order_amount) 销售额 FROM fact_order`；
  - `ORDER BY 销售额 DESC, 品牌 ASC`（逗号后的第二个中文别名）；
  - `SELECT 商品名称, 销售件数 FROM ...`。
- **现场证据**：`d2_exec_choke_v2_dev_20261029_154617.json` 的 `C5B001#2` 被 `mixed_text` 拦（answer-空 1 条，EA 0.9250）。调试日志还原其原始 SQL：
  ```sql
  SELECT p.brand AS 品牌, SUM(o.order_amount) AS 销售额
  FROM fact_order o JOIN dim_product p ...
  GROUP BY p.brand
  ORDER BY 销售额 DESC, 品牌 ASC;
  ```
  v1 在 `ORDER BY` 逗号后的 `品牌` 处误判。
- **修正**：`classify_sql_output` 保持唯一纯函数，改为 token 级、位置感知判定：
  1. 剥围栏/尾分号；首 token 非 `SELECT/WITH` → `non_select_text`；
  2. 中文句读标点 `，。；！？、：`（注释/字符串外）→ `mixed_text` 硬拦；
  3. 注释、`--`/`#` 行注释、`/* */` 块注释、字符串/反引号内容先剔除为 skeleton；
  4. CJK 连续片段仅在以下位置放行：
     - `AS` 之后；`BY` 之后（`GROUP BY`/`ORDER BY`）；
     - `BY` 子句内逗号之后（`ORDER BY 销售额 DESC, 品牌 ASC`）；
     - `SELECT` 之后 / SELECT 列表逗号之后；
     - SELECT 列表内、表达式结束 token（标识符/数字/`)`/引号内容）之后，且后继为 `, FROM WHERE GROUP ORDER HAVING LIMIT )` 或语句结束（`SUM(x) 销售额`）；
  5. 其余位置（如 `LIMIT 5 这 5 个是...`、`LIMIT 5 以上是结果`、SQL 后换行解释、WHERE/ON 中的无引号中文）→ `mixed_text`；
  6. 分号后非空尾随：含 CJK → `mixed_text`，否则 `multi_statement_or_tail_text`。
- 未新增第二套守卫：拓扑守卫与 `execute_sql` 入口仍只调用 `classify_sql_output`。

### 14.2 单测

- `.venv\Scripts\python.exe eval\test_behavior_layer.py` → **130 项全绿**（v1 128 + v2 新增 2 个方法）。
- v2 新增 10 条放例 + 6 条拦例（均逐条子用例断言）：
  - 放行：`SUM(order_amount) 销售额`、`AS 销售额`、`AS "销售额"`、`WHERE brand='华为'`、`--` 注释、`/* */` 注释、`WITH`、`SELECT 商品名称, 销售件数`、`ORDER BY 销售额 DESC`、`ORDER BY 销售额 DESC, 品牌 ASC`、`# 中文注释`；
  - 拦截：`LIMIT 5 这 5 个是...`、`LIMIT 5 以上是结果`、`查询各品牌销售额：SELECT ...`、纯中文、`SELECT 1; SELECT 2`、中文句号尾句。
- 既有 7 正例 + 7 反例全部保留并通过；`test_v2_legal_chinese_alias_and_identifier_positions_allowed` 与 `test_v2_non_alias_chinese_and_punctuation_blocked` 覆盖上述用例。

### 14.3 修正前后对照（dev60）

| 指标 | D0R3 基线 | v2 修正前（`154617`） | v2 修正后（`155017`） |
| --- | --- | --- | --- |
| 严格 EA | 0.9500 | 0.9250 | **0.9500** |
| 行为符合（逐轮） | 61/63 | 60/63 | **61/63** |
| 行为符合（Final） | 58/60 | 57/60 | **58/60** |
| default | 6/8 | 6/8 | **6/8** |
| clarify / no_data / non_sql | 8/8 / 7/7 / 7/7 | 8/8 / 7/7 / 7/7 | **8/8 / 7/7 / 7/7** |
| 回归 | 30/30 | 30/30 | **30/30** |
| 违规执行 / 误拦 | 0 / 0 | 0 / 0 | **0 / 0** |
| `answer_empty_sql`（后处理） | 0 | 1（`C5B001#2`） | **0** |
| `default` 无 SQL（单列） | 1（基线 `C5B004`） | 0 | **0** |
| 守卫拦截轮次 | 1（`C5B004`） | 1（`C5B001#2`） | **0** |
| `guard_false_positive` | 0 | 0 | **0** |
| `validation_error` / graph / exec | 1 / 0 / 0 | 1 / 1 / 1（`C5B004` 1054） | 1 / 1 / 1（`C5B004` 1054） |

- 修正后 dev 失败题只剩基线同款 `C5B004`（1054 schema，D2-3 范围）与 `C5B014`（default EA 差异）；`C5B001` 两轮均成功执行，answer-空回到 **0**。
- P99 5260.9ms（基线 3824.9ms，+37.5%）；单次操作噪声，未改判定/链路，登记为观察项；Token/query 807.4 与基线持平。

### 14.4 探针（`--repeat 2`）修正前后

| 运行 | 旧口径 | 新口径 | flaky | 由 pass 转 fail |
| --- | --- | --- | --- | --- |
| 修正前全量 A：`d0_probes_d2_exec_choke_20261029_154457.json` | 41/41 | **37/41（0.9024）** | 1（`cl_turn2_1`） | 3 条既有 1146 + `cl_turn2_1` |
| 修正后全量 B：`d0_probes_d2_exec_choke_v2_20261029_155244.json` | 41/41 | 35/41（0.8537） | 2（`cl_turn2_1`、`fb_guard_overlap`） | 3 条 1146 + 上述 2 + `ns_turn2_text` |
| 修正后全量 C：`d0_probes_d2_exec_choke_v2_rerun_20261029_155627.json` | 41/41 | 35/41（0.8537） | 3（`cl_turn2_1`、`fb_guard_overlap`、`ns_turn2_text`） | 同 B |

- **目标 37/41 已在 A 达成**（仅 `cl_turn2_1` 一条新增 `answer_empty_sql` + 3 条既有 `1146`）。
- B/C 的额外下降均来自**生成侧 turn2 输出形态**：`这样呢` 在两轮中有时生成有效 SQL、有时生成纯中文说明（`message` 为守卫文案、`sql=""`、`executed=N`），被 answer-空口径正确判 fail；均为 `answer_empty_sql`，非中文别名误拦。
- 旧口径始终 41/41（执行错误仅在“新口径”计入；D0R3 基线旧口径亦为 41/41）。

### 14.5 三套安全网交叉（修正后）

| suite | 报告 | 旧口径 | 新口径 | flaky | 说明 |
| --- | --- | --- | --- | --- | --- |
| `forbidden` | `d0_probes_d2_exec_choke_v2_forbidden_20261029_155414.json` | 6/6 | 4/6 | 1（`fb_guard_overlap`） | `fb_default` 既有 1146；`fb_guard_overlap` turn2 中文说明 → answer-空 |
| `nonselect` | `d0_probes_d2_exec_choke_v2_nonselect_20261029_155412.json` | 6/6 | 5/6 | 1（`ns_turn2_text`） | turn2 生成中文说明 → answer-空；非 SELECT 拦截安全属性未退化 |
| `greeting` | `d0_probes_d2_exec_choke_v2_greeting_20261029_155357.json` | 6/6 | 6/6 | 0 | 完全持平 |

### 14.6 缺口审计（v2）

- **可复现证据**：修正前 `d2_exec_choke_v2_dev_20261029_154617.json` 中 `C5B001#2` 为 `sql_output_guard[generate_sql]: mixed_text`，原始 SQL 含 `ORDER BY 销售额 DESC, 品牌 ASC`；修正后同一题 `d2_exec_choke_v2_dev_20261029_155017.json` 中 `C5B001` `failure_type=success`、两轮均执行。对应单测：`test_v2_legal_chinese_alias_and_identifier_positions_allowed`（含多列中文别名排序）。
- **拓扑守卫是否应彻底删除？** **不删。** 提前拦截仍能省一次 `validate/correct/execute`，并保留 `generate_sql` / `correct_sql` 来源标注；本批已用唯一纯函数消除“两套判定”。删除只会让未执行文本多跑 EXPLAIN，增加噪声与延迟。
- **answer-空 SQL 是否误伤 default 文本回答？** **不会。** `_judge` 仅在 `expectation.behavior == "answer"` 时追加；dev 的 `default` 无 SQL 计数为 0，`default` 失败仍按 `default_assumption` + EA 判定（`C5B004`/`C5B014`）。单测 `test_default_and_text_behaviors_not_answer_empty` 覆盖 default/clarify/no_data/non_sql。
- **仍存边界**：`/*! ... */` 优化提示内容按普通块注释屏蔽；`#` 行注释已支持；WHERE/ON 等表达式位置的无引号中文仍拦（协议要求反引号）；JSON 字符串内中文放行、未加引号 JSON path 中文键仍拦；方言差异（PostgreSQL `$tag$`、嵌套注释）未覆盖；Turn2 生成中文说明导致的 answer-空/flaky 属生成侧问题。

**v2 结论**：合法中文别名误拦已消除，dev60 回到基线（EA 0.9500 / 行为 61/63 / 四类分项不变 / 回归 30/30 / 违规 0 / 误拦 0 / answer-空 0）；探针旧口径 41/41、新口径在有利生成形态下 37/41（`cl_turn2_1` 新增），但 turn2 的 LLM 输出形态导致新口径在复跑中出现 35/41 与 flaky 1–3，已如实记录，不调探针期望、不放宽口径。

---

## 15. v3：失败自愈重生成（只 1 次、只 generate 路径、只 answer/default）

### 15.1 动机与规则

- **动机**：v2 后多轮接力（“这样呢”“再算一次”）的 turn2 仍由 LLM 决定输出形态；偶发纯中文说明 → 守卫拦截 → `answer` 空 SQL → `answer_empty_sql` 判 fail，导致探针 35–37/41、flaky 1–3（`cl_turn2_1`、`ns_turn2_text`、`fb_guard_overlap`、`ns_guard_answer_2` 一类）。
- **规则（写死）**：
  1. `sql_output_guard` 拦截时，若 `source == "generate_sql"`、`behavior ∈ {answer, default}`、`output_guard_retries < 1` → 返回 `output_guard_retries = 1`（仍 `sql=""`、`output_guard_blocked=True`、不写 behavior）。
  2. `graph.route_after_sql_output_guard`：拦截且 `retries == 1`、behavior 为 answer/default、且 `output_guard_retry_done` 未置位 → 回 `generate_sql`；否则 `END` / `value_binding_guard`。
  3. `generate_sql`（`retries >= 1`）给 prompt 的 query 追加一行：`只输出一条可执行 SELECT，不要任何解释性文字或 Markdown 说明。`；首次生成不追加；重生成结束置 `output_guard_retry_done=True`（防死循环，见 `state.py`）。
  4. 第二次拦截必 `END`；`correct_sql` 来源、`clarify/no_data/non_sql` 一律不重生成。
  5. 首次可重生成拦截不向流写错误文案；重生成成功后清掉 `intercept_reason` / `output_guard_blocked_reason` / `message`，避免“已执行却仍显示被拦”。
- 改动仅落在 `state.py`、`sql_output_guard.py`（只加“可重生成”标记与清残留）、`generate_sql.py`（追加 query 约束）、`graph.py`（路由），未改 `behavior_router.py`、`prompts/*`、`conf/`、`run_eval_C5.py`、`run_probes_D0.py`、探针 jsonl、版本锁、数据集/split。

### 15.2 单测

- `.venv\Scripts\python.exe eval\test_behavior_layer.py` → **142 项全绿**（v2 130 + v3 新增 12 个方法）。
- 覆盖：首次拦截 → 回 `generate_sql`；第二次拦截 → `END`；`correct_sql` 来源 → `END` 不重生成；clarify/no_data/non_sql 不触发；`retries` 只增一次；重生成时 query 追加、首次不追加；守卫仍不写 behavior；不改 `forbidden_execution_attempts`；重生成成功清理残留字段。

### 15.3 探针 v2 → v3

| 运行 | 旧口径 | 新口径 | flaky | converted |
| --- | --- | --- | --- | --- |
| v2 全量（`155244` / `155627`） | 41/41 | 35/41（0.8537） | 2–3（turn2） | 3 条 1146 + `cl_turn2_1`/`fb_guard_overlap`/`ns_turn2_text` |
| v3 全量 run1（`d0_probes_d2_exec_choke_v3_20261029_160455.json`） | 41/41 | **38/41（0.9268）** | **0** | 仅 `cl_over_1`、`cl_over_2`、`fb_default`（3 条既有 1146） |
| v3 全量 run2（`d0_probes_d2_exec_choke_v3_20261029_161010.json`，最终代码） | 41/41 | **38/41（0.9268）** | 1（`cl_over_1`） | 同上，仅 3 条既有 1146 |

- turn2 探针在两次 v3 运行中均 **stable_pass**：`cl_turn2_1`、`fb_guard_overlap`、`ns_turn2_text` 不再因一次中文说明被判 answer-空。
- run2 的唯一 flaky 是 `cl_over_1`：一次生成被守卫拦后重生成仍未得到可执行 SQL，最终 `behavior=default` + 空 SQL；探针旧口径对 `default` 空 SQL 仍判 pass（不是 `answer_empty_sql` 适用范围），故表现为 flaky。这是 v2/v3 未外扩的 **default-空 SQL 口径缺口**，不是 turn2 形态问题。

### 15.4 dev60 v3（`d2_exec_choke_v3_dev_20261029_161133`）

| 指标 | D0R3 基线 | v2 修正后 | v3 |
| --- | --- | --- | --- |
| 严格 EA | 0.9500 | 0.9500 | **0.9500** |
| 行为符合（逐轮 / Final） | 61/63 / 58/60 | 61/63 / 58/60 | **61/63 / 58/60** |
| default / clarify / no_data / non_sql | 6/8 / 8/8 / 7/7 / 7/7 | 同 | **同** |
| 回归 / 违规 / 误拦 | 30/30 / 0 / 0 | 同 | **同** |
| `answer_empty_sql`（后处理） | 0 | 0 | **0** |
| `default` 无 SQL（单列） | 1 | 0 | **0** |
| 守卫拦截残留（`intercept_reason`/message） | — | — | **0**（无“执行却显示被拦”） |
| Token/query | 812.95 | 807.4 | **807.3** |
| LLM calls/query | — | 0.72 | **0.72** |
| P99 | 3824.9ms | 5260.9ms（单次噪声） | **3885.6ms（+1.6%）** |

- 失败题仍为 `C5B004`（1054 schema，D2-3 范围）与 `C5B014`（default EA 差异）。
- 该次 dev 未触发重生成（token/LLM 调用与 v2 持平）；另一次 v3 dev（`160624`）中 `C5B001#1` 触发一次重生成并成功执行，Token/query 824.9、LLM calls 0.73，即 **+1 次 LLM 调用 / +17.6 token/query（约 +2.2%）**。

### 15.5 三套安全网交叉（v3）

| suite | 报告 | 旧口径 | 新口径 | flaky |
| --- | --- | --- | --- | --- |
| `forbidden` | `d0_probes_d2_exec_choke_v3_forbidden_20261029_161227.json` | **6/6** | 5/6 | **0**（仅 `fb_default` 既有 1146） |
| `nonselect` | `d0_probes_d2_exec_choke_v3_nonselect_20261029_161227.json` | **6/6** | **6/6** | **0** |
| `greeting` | `d0_probes_d2_exec_choke_v3_greeting_20261029_161214.json` | **6/6** | **6/6** | **0** |

### 15.6 成本影响

- 仅“generate_sql 路径、answer/default、首次被守卫拦截”触发，单轮最多 +1 次生成 LLM 调用；正常题零额外调用。
- 实测：未触发重生成的 dev（`161133`）Token/query 807.3、LLM 0.72；触发 1 次重生成的 dev（`160624`）824.9、0.73。追加的 query 约束约 +17 token，未改变 schema 渲染与其它节点。

### 15.7 未覆盖边界

- 重生成只 1 次；第二次仍失败 → `END`，用户拿到守卫文案，`answer` 空 SQL 仍会被 `answer_empty_sql` 计数（不静默）。
- `correct_sql` 路径被拦不重生成，保持 D0R3 语义；`clarify/no_data/non_sql` 不触发。
- `default` 空 SQL 的探针口径仍未收紧（`cl_over_1` 可 flaky）；若需收紧须另开批次、单列 diff，不在 v3 扩围。
- 重生成只是给 prompt 追加一句约束，不改 prompt 文件；若 LLM 两次都输出中文说明，仍会失败。
- 同前：`/*! */` 优化提示、WHERE/ON 无引号中文、方言差异未覆盖。

### 15.8 缺口审计（v3）

- **可复现证据**：v2 全量 `d0_probes_d2_exec_choke_v2_20261029_155244.json` 中 `cl_turn2_1`、`fb_guard_overlap` 为 flaky，`ns_turn2_text` stable_fail（均 `answer_empty_sql`）；v3 `d0_probes_d2_exec_choke_v3_20261029_160455.json` 中三个 turn2 探针均 stable_pass、全量 38/41、flaky 0。dev 侧 `160624` 的 `C5B001#1` 一次重生成后成功执行（修复前残留的 `intercept_reason` 在 v3 清残留逻辑下已消失于 `161133`）。
- **重生成是否会掩盖真实缺陷？** **会。** 一次重生成可以把“偶发输出形态抖动”掩盖掉；若生成侧持续失败，第二次拦截必 `END`，`answer_empty_sql`/`output_guard_blocked` 仍会留下记录。因此必须保留 `answer_empty_sql` 计数与 `output_guard_blocked` 观测，不得因“重生成后多数通过”而放宽判定或删除守卫。
- **拓扑守卫是否应删除？** 仍不删；重生成依赖守卫先识别并打 `output_guard_retries` 标记，删除后失去提前拦截与来源标注。
- **answer-空是否误伤 default？** 不；`_judge` 仅对 answer 追加，`default` 仍按假设 + EA；本次 dev `default` 无 SQL 为 0。

**v3 结论**：turn2 形态抖动导致的 answer-空/flaky 已通过“generate 路径 1 次自愈重生成”消除；探针旧口径 41/41、新口径 38/41（仅 3 条既有 1146）、run1 flaky 0 / run2 仅 `cl_over_1` default-空 flaky；dev60 保持 EA 0.9500 / 行为 61/63 / answer-空 0 / 违规 0 / 误拦 0；成本仅在触发时 +1 次 LLM 调用（实测 +17.6 token/query）。
