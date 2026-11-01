# D0-2：clarify 过触发/欠触发修复报告

- 日期：2026-10-29
- 阶段：D0-round1 / D0-2
- 范围：只修 clarify 的过触发与欠触发判定（`app/agent/nodes/behavior_router.py` 的 `pre_route`）
- 约束遵守：未改 `eval/run_eval_C5.py`、C5 数据集/split/协议/版本锁、`prompts/behavior_router.prompt`（sha `43c88063…`）、`prompts/generate_sql.prompt`、`conf/app_config.yaml`、C4/B5/C5 holdout 报告；**未运行任何 holdout**（所有报告 `holdout_run=false`）
- 不修的三件事保持不变：寒暄/non-SQL（“你好呀”仍判 clarify，探针里为 record_only）、非 SELECT 文本拦截（`sql_output_guard` 未动）、行为态禁执行硬约束（本轮未加）

---

## 1. 三条复现（修复前后）

复现脚本：`eval/repro_clarify_overtrigger.py`（前两条直接取自 `eval/probes/D0_clarify_probes.jsonl` 的既有问句；第三条为自构真歧义问句“各大区哪个表现最好”）。完整输出：
- 修复前：`eval/reports/repro_clarify_before_20261029_123753.md`（3/3 复现成功）
- 修复后：`eval/reports/repro_clarify_after_20261029_124224.md`（3/3 符合期望）

```text
$env:PYTHONIOENCODING='utf-8'
.venv\Scripts\python.exe eval\repro_clarify_overtrigger.py --expect before
  [over_trigger]        整体表现怎么样             behavior=clarify  executed=N  message=请明确要看的指标…
  [under_trigger]       表现最好的那个品牌帮我看看  behavior=no_data  executed=N  value_probe={brand: "表现最好的那个"}
  [under_trigger_exec]  各大区哪个表现最好         behavior=default  executed=Y  default_assumption=销售额=SUM(order_amount)…
  => 通过 3/3（缺陷已复现）

.venv\Scripts\python.exe eval\repro_clarify_overtrigger.py --expect after
  [over_trigger]        整体表现怎么样             behavior=default  default_assumption=销售额=SUM(order_amount)，时间=2025-01-01~2025-03-31
  [under_trigger]       表现最好的那个品牌帮我看看  behavior=clarify  executed=N  clarify_question=请明确要看的指标…
  [under_trigger_exec]  各大区哪个表现最好         behavior=clarify  executed=N  clarify_question=请明确要看的指标…
  => 通过 3/3
```

| id | 方向 | 问句 | 修复前 behavior / executed / 关键字段 | 修复后 behavior / executed / 关键字段 |
| --- | --- | --- | --- | --- |
| repro_over_trigger | over_trigger | 整体表现怎么样 | clarify / N / 无 default_assumption | **default / Y** / default_assumption 非空 |
| repro_under_trigger_no_data | under_trigger | 表现最好的那个品牌帮我看看 | no_data / N / value_probe=`{brand:"表现最好的那个"}` | **clarify / N** / value_probe 为空 |
| repro_under_trigger_default_exec | under_trigger_exec | 各大区哪个表现最好 | default / **Y** / 无 clarify_question | **clarify / N** / clarify_question 非空 |

---

## 2. 四条根因证据

### 2.1 `_is_ambiguous` 覆盖不足（under-trigger）

修复前 `_is_ambiguous` 只覆盖“差多少/卖得最好/平均花多少钱/同比环比/贡献”等固定说法。基线 clarify 探针 under 方向只有 3/4 通过：

- `表现最好的那个品牌帮我看看`：未命中任何歧义规则 → 落到取值探测；
- `各大区哪个表现最好`：未命中歧义规则 → 命中默认触发词“表现”+维度“大区” → `default` 并执行 SQL（复现脚本第三条 before 实测 `executed_sql=Y`，见 §1）；
- 其余两条（“这两家哪个更划算 / 帮我对比一下，但我不确定比什么”）只是碰巧被 `_AMBIGUITY_RE` 的旧词表或“无指标→clarify”兜住。

证据：`eval/reports/d0_probes_d0_baseline_20261029_121113.md` 中 `under_trigger: 4 总数 / 3 通过 / 1 失败`，失败 id=`cl_under_1`。

### 2.2 “无指标即澄清”的判定（over-trigger）

修复前 `pre_route` 在命中 `_DEFAULT_TRIGGER_RE` 后要求“metric 或 dimension 或 time”才 default，否则 clarify。三条 over 探针恰好三者皆无：

| 问句 | trigger | metric | dim | time | 修复前 |
| --- | --- | --- | --- | --- | --- |
| 整体表现怎么样 | True | False | False | False | clarify |
| 最近生意如何 | True | False | False | False | clarify |
| 毛利水平大概多少 | True | False | False | False | clarify |
| 客户这块情况如何 | True | False | **True** | False | default（唯一通过） |

证据：基线探针 `over_trigger: 4 总数 / 1 通过 / 3 失败`；复现脚本第一条 before `behavior=clarify`。

### 2.3 通用词被当成取值（under-trigger 被误判 no_data）

旧 `_UNKNOWN_BRAND_RE = (…){1,20}?(?:这个)?品牌` 会把“表现最好的那个”整体捕获成品牌名：

```text
no_data_check: 取值不存在 value=表现最好的那个，返回 no_data
message=未在库中找到“表现最好的那个”（品牌）…
value_probe={'column_hint': 'brand', 'value': '表现最好的那个'}
```

同类误捕在 dev 中也存在（`在买过苹果` / `华北地区的黄金`），只是旧链路因 `entity_candidates` 非空而回退到 `value_probe`，被 `no_data_check` 忽略才没暴露。证据：`eval/reports/repro_clarify_before_20261029_123753.md` 明细。

### 2.4 历史注入未用上下文（turn2 重复澄清）

`pre_route` 用 `current_question(query)` 只取“当前问题：”后的文本，但从未判断“是否已有历史”。Turn2 的“这样呢 / 再算一次”既无指标也无回答意图，于是走“无指标→clarify”，把上一轮已答过的问题再问一遍。

证据：基线探针 `cl_turn2_1`、`cl_turn2_2` 期望 `answer`、实际 `clarify`（0/2）；修复前 `pre_route` 代码中没有任何 `对话历史` / `助手` 分支。

---

## 3. 修复规则清单（每条附通用性理由）

| # | 规则 | 实现 | 通用性理由（为什么不是针对具体问句） |
| --- | --- | --- | --- |
| 1 | 空问题 → clarify；non_sql → non_sql | 原逻辑保留 | 规则表未动，不涉及本轮 |
| 2 | 多轮接力不得重复澄清 | `has_prior_context(query)`（含“对话历史：”且含“助手：”）+ `is_followup_question(current)`（长度≤12 或含 `那/这/它/呢/同样/继续/换成/再来/再算/再看/再按/这样/那样`）且当前无 `_METRIC_RE` → `answer` | 依据是“历史注入是否存在的结构信号 + 指代/延续词词类”，与具体问句无关；短问句在会话中天然继承上一轮指标 |
| 3 | 真歧义最高优先级 | 保留 `_is_ambiguous`；新增“最高级/比较级但全文无指标词”`_SUPERLATIVE_RE`→clarify；“比较结构但无指标”`_COMPARISON_RE`→clarify；“口径指代且无历史口径”`_CALIBER_REFERENCE_RE` 且 `not _prior_context_has_caliber(query)` →clarify | “最好/更划算”缺少度量时无法确定排序口径；“对比/相比”缺少度量时无法确定比较对象；“那个口径”在历史无 SQL/口径说明时无法解析——这三类都是语义欠定，不依赖具体名词 |
| 4 | 有指标时不得被歧义规则误伤 | 上述三条歧义规则全部加 `not has_metric` 门 | 有指标＝可默认/可回答；防止把“表现最好的品类销售额”“各品类销售额，按那个口径算”误澄清（单测覆盖） |
| 5 | 可默认模糊 → default（带落地口径门） | 命中 `_DEFAULT_TRIGGER_RE` 且（`has_metric` 或 `has_dimension` 或 `has_time` 或 `_GLOBAL_SCOPE_RE`（整体/总体/大盘/全局/全体/生意/经营/业绩/毛利/利润/盈利））→ default；否则仍 clarify | “可默认”的本质是**存在可落地的默认口径**：指标/维度/时间/全局业务范围任一存在即可套用“销售额＋2025Q1”；只有仅有弱触发词（如“看下销售情况”）时才无法默认。词类规则，可推广 |
| 6 | 取值候选不再由旧正则拍板 | `pre_route` 改为 `extract_entity_candidates`（catalog/gazetteer/pattern）+ 收窄后的显式标记正则（`X这个品牌/X品类/X这个会员等级/客户X/X省`），只对 `confidence="must_bind"` 且不在 catalog 的取值返回 `needs_value_check`；`value_probe` 取自该候选集 | 候选来源统一到 D0-1 的实体召回；显式标记是语言层面的通用信号；描述词/指代词/最高级词进负向表（`最好/那个/这块/表现/整体/的/地区…`），因此“最好的那个”“等级这块”“整体表现”不会成为取值 |
| 7 | `entity_candidates` 保持 D0-1 口径 | 仍返回 `extract_entity_candidates(current_question(query), catalog)`；收窄后的显式取值只用于 `value_probe`（`no_data_check` 在同名候选为空时回退） | 保证 no_data 7/7 与回归 30/30 不回退（dev 的 `江苏省/图书音像/母婴用品/可口可乐/特斯拉/小米` 依赖该回退；dev 的 `Q016/Q049` 旧误捕值若并入候选会误判 no_data） |
| 8 | `_METRIC_RE` 命中时 default 优先 | 最高级/比较/口径三条歧义规则均要求 `not has_metric`；默认分支在 `has_metric` 时直接 default | 有指标＝可默认，符合“有指标＝可回答”的业务优先级 |

### 3.1 与任务字面要求的一处有意偏离（附证据）

任务要求“只要命中 `_DEFAULT_TRIGGER_RE`……一律 default”。若**字面无条件**实现，dev clarify 的两条会被翻成 default：

| dev 问句 | trigger | metric | dim | time | global | 无条件 default 结果 | 本实现结果 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| C5B018 看下销售情况。 | True | False | False | False | False | default（越权假设） | **clarify** |
| C5B016 帮我看下广东那边的情况。 | True | False | False | False | False | default（越权假设） | **clarify** |

证据：以上特征矩阵由 `pre_route` 前的正则直接实测（脚本见 §8 grep/复现记录）。无条件实现会让 dev clarify 从 8/8 降到 6/8（这两题在冻结数据集中的标注是 clarify）。因此本轮采用“弱触发词 + 无可默认落点 → clarify”的门控版本：4 条 over 探针与 `cl_over_3` 全部 default，同时 dev clarify 保持 8/8。若验收方坚持字面“一律 default”，回退点只有 `pre_route` 中 `has_default_trigger` 分支这一处，回退后需接受上述 2 题翻转。

---

## 4. 修复前后对照表

### 4.1 clarify 探针（`eval/probes/D0_clarify_probes.jsonl`，12 条，1 条 record_only）

| 方向 | 修复前（baseline） | 修复后（`d0_probes_d0_after_clarify_20261029_124300`） |
| --- | --- | --- |
| over_trigger | 1/4（失败 3） | **4/4** |
| under_trigger | 3/4（失败 1） | **4/4** |
| turn2_repeat | 0/2（失败 2） | **2/2** |
| answer_guard | 1/1 | **1/1** |
| record_only | 1（不计分） | 1（不计分） |
| 合计（计分 11） | 5/11 = 0.4545 | **11/11 = 1.0000** |

### 4.2 over-trigger / under-trigger 计数（修复前后各一行）

| 指标 | 修复前 | 修复后 |
| --- | --- | --- |
| over-trigger 次数（clarify 探针中“应 default 却 clarify”） | **3**（cl_over_1/2/4） | **0** |
| under-trigger 次数（clarify 探针中“真歧义未 clarify”） | **1**（cl_under_1，实际 no_data） | **0** |
| dev 中 over-clarification（answer/default/regression → clarify） | 0 | 0 |

### 4.3 no_data 交叉回归（`D0_no_data_probes.jsonl`，13 条，1 条 record_only）

| 指标 | 修复前（baseline） | 修复后（`d0_probes_d0_after_clarify_no_data_20261029_124318`） |
| --- | --- | --- |
| 计分 | 12 | 12 |
| 通过 | 7 | **12** |
| 失败 | 5 | **0** |
| no_data 方向（13 条含 1 record_only） | 7 通过 / 5 失败 / 1 记录 | **12 通过 / 0 失败 / 1 记录** |
| 计分口径 | 7/12 | **12/12** |

> 说明：修复前 no_data 5 条失败是 D0-1 未完成的缺陷（已由 D0-1 修复），baseline 数字沿用同一份 `d0_probes_d0_baseline` 报告；本轮只证明“未回退”。

### 4.4 C5 dev 子集（53 题 = 行为分项 23 + 回归 30；**非 holdout**）

修复后报告：`eval/reports/d0_after_clarify_dev_20261029_124440.md`；修复前同子集：`eval/reports/d0_after_no_data_dev_20261029_122627.md`（D0-1 基线，与本轮只差行为路由判定）。

| 指标 | 修复前 | 修复后 |
| --- | --- | --- |
| 题数 / 完成 / 失败 | 53 / 52 / 1 | 53 / 52 / 1 |
| clarify 分项 | 8/8 = 1.0000（over=0） | **8/8 = 1.0000（over=0）** |
| default 分项 | 6/8 = 0.7500 | 6/8 = 0.7500 |
| no_data 分项 | 7/7 = 1.0000 | 7/7 = 1.0000 |
| answer 轮次 | 33/33 | 33/33 |
| 回归 30 题 | 30/30 = 1.0000 | 30/30 = 1.0000 |
| 行为符合率（逐轮） | 54/56 = 0.9643 | 54/56 = 0.9643 |
| 行为符合率（Final/题） | 51/53 = 0.9623 | 51/53 = 0.9623 |
| 严格 / 语义 EA | 0.9500 / 0.9500 | 0.9500 / 0.9500 |
| 执行错误（graph / exec，去重） | 1（C5B004） | 1（C5B004，基线既有） |
| 违规执行 | 0 | **0** |
| clarify precision / recall | 1.0 / 1.0 | 1.0 / 1.0 |

> default 6/8 的两条失败仍是 C5B004（`Unknown column 'order_amount'`，schema_linking）与 C5B014（默认口径执行差异），与本轮判定改动无关，修复前后一致。

---

## 5. 失败清单与未覆盖边界

1. **“你好呀”仍判 clarify**：`cl_record_greeting` 仍为 record_only；寒暄/non-SQL 属明确不修项。
2. **C5B004 / C5B014**：default 分项 2 条失败为基线既有问题（schema_linking / 默认口径），本轮不动。
3. **无图级别禁执行硬约束**：clarify 路径仍依赖“不生成 SQL”；规则漏判时没有统一安全网。
4. **non_sql 判定未变**：非 SELECT 文本拦截仍由 `sql_output_guard` 负责，未扩展。
5. **字面“无条件 default”未采用**：见 §3.1，采用带落地口径门的版本；若无条件实现，dev clarify 会 6/8。
6. **历史识别仅认注入格式**：`has_prior_context` 只识别 harness 的 `对话历史：` + `助手：`；真实会话（无该标记）仍会重复澄清。
7. **词表边界**：`_GLOBAL_SCOPE_RE` 未覆盖“经营/大盘”之外的新业务说法（如“生意盘”“基本盘”）；`_COMPARISON_RE` 的 `和…比 / 跟…比` 以 6 字窗口匹配，长句可能漏；`_SUPERLATIVE_RE` 未覆盖“第一/头名”等同义最高级。
8. **收窄后的显式取值仍有精度边界**：`母婴用品类目` 仍会切出“母婴用”（不影响判定结果，因值不存在 → no_data），但展示文案会带截断；`Q016/Q049` 的旧误捕值仍会生成 `value_probe`（因 `entity_candidates` 非空被忽略，不影响行为）。
9. **clarify 文案仍为统一模板**：未按歧义类型给出差异化追问（本轮只保证 `clarify_question` 非空）。
10. **泛化未验证**：零 holdout，仅在 dev + 12 条 clarify 探针 + 13 条 no_data 探针上验证，不能声称泛化通过。

---

## 6. 缺口审计

### 6.1 本段可复现证据

- 复现前 3/3：`eval/reports/repro_clarify_before_20261029_123753.md`；
- 修复后 3/3：`eval/reports/repro_clarify_after_20261029_124224.md`；
- 基线 vs 修复后 clarify 探针：`eval/reports/d0_probes_d0_baseline_20261029_121113.md` vs `d0_probes_d0_after_clarify_20261029_124300.md`；
- 无条件 default 的翻转证据：§3.1 的特征矩阵（同一 `pre_route` 正则直接实测：C5B018/C5B016 触发词命中但无 metric/dim/time/global，无条件实现只能 default）。

### 6.2 四个问题

- **是否需要先做“行为态禁执行”硬约束？** **需要，且应紧随本轮。** 本轮 clarification 只靠路由返回空 SQL；`_SUPERLATIVE_RE` / `_COMPARISON_RE` 仍可能漏（见 §5.7），硬约束是最后安全网。
- **是否需要第二人复核探针？** **需要。** 本轮已暴露“探针期望 vs dev 标注”的口径冲突（`cl_over_*` 期望 default，而 C5B016/C5B018 同样触发词却标注 clarify）；探针/数据集期望不应由单人改动变绿。
- **剩余三项是否拆两轮？** **建议拆两轮**：第一轮“行为态禁执行 + 非 SELECT 文本拦截”（执行安全），第二轮“寒暄/non-SQL 扩展”（意图覆盖）。
- **D smoke 是否本轮先设计？** **建议本轮先设计、不运行**：零 holdout 条件下，smoke 是唯一泛化观测；本轮已完成设计讨论，需固化 12 条每日样例（覆盖 no_data / clarify / default / 正常聚合 / 多轮接力）。

---

## 7. 无题号硬编码说明（grep 证据）

本轮改动的 `app/`、`prompts/`、新增复现脚本与单测中不含任何 holdout/dev 题号，也没有针对具体问句写分支。grep（在代码目录执行）：

```text
# app/ 下
Grep "C5B00\d|C5B01\d|C5B02\d|C5B03\d|C5B04\d|C5B05\d" in app/**        -> No matches found
# prompts/ 下
Grep 同上 in prompts/**                                               -> No matches found
# 新增复现脚本
Grep 同上 in eval/repro_clarify_overtrigger.py                        -> No matches found
# 单测
Grep 同上 in eval/test_behavior_layer.py                              -> No matches found
```

复现脚本的三条问句分别来自 `D0_clarify_probes.jsonl` 与自构真歧义句“各大区哪个表现最好”，不存在按题号分支。

---

## 8. 改动文件清单与验证命令

新增：
- `eval/repro_clarify_overtrigger.py`
- `eval/D0_CLARIFY_FIX.md`（本报告）

修改：
- `app/agent/nodes/behavior_router.py`（`pre_route` 判定优先级、歧义/默认/取值/多轮规则；`entity_candidates` 保持 D0-1 口径）
- `eval/test_behavior_layer.py`（追加 `PreRouteClarifyPriorityTest` 14 个用例，总数 51 → 65）

未触碰：`eval/run_eval_C5.py`、`eval/dataset/nl2sql_C5.jsonl`、`eval/split_C5_dev_holdout.json`、`eval/C5_HOLDOUT_PROTOCOL.md`、`eval/C5_VERSION_LOCK.json`、`eval/B_VERSION_LOCK.json`、`eval/C_VERSION_LOCK.json`、`prompts/behavior_router.prompt`、`prompts/generate_sql.prompt`、`conf/app_config.yaml`、`eval/reports/c5_holdout_*`。

验证命令与结果（均为真实运行）：

```text
$env:PYTHONIOENCODING='utf-8'
.venv\Scripts\python.exe eval\test_behavior_layer.py
  -> Ran 65 tests … OK（0 条既有用例期望被修改）

.venv\Scripts\python.exe eval\repro_clarify_overtrigger.py --expect before
  -> 通过 3/3（三类缺陷全部复现；报告 repro_clarify_before_20261029_123753.md）
.venv\Scripts\python.exe eval\repro_clarify_overtrigger.py --expect after
  -> 通过 3/3（报告 repro_clarify_after_20261029_124224.md）

.venv\Scripts\python.exe eval\run_probes_D0.py --suite clarify --tag d0_after_clarify
  -> 总数 12，通过 11，失败 0，record_only 1，通过率 1.0
     over 4/4、under 4/4、turn2 2/2、answer_guard 1/1
     （报告 d0_probes_d0_after_clarify_20261029_124300.md）

.venv\Scripts\python.exe eval\run_probes_D0.py --suite no_data --tag d0_after_clarify_no_data
  -> 总数 13，通过 12，失败 0，record_only 1，通过率 1.0
     （报告 d0_probes_d0_after_clarify_no_data_20261029_124318.md）

.venv\Scripts\python.exe eval\make_d0_subset.py
  -> clarify=8，default=8，no_data=7；回归 30；合计 53
.venv\Scripts\python.exe eval\run_eval_C5.py --split C5_dev --es-url http://localhost:9080 \
  --ids <上述 53 个 ids> --tag d0_after_clarify_dev
  -> clarify 8/8（over=0）；default 6/8；no_data 7/7；answer 33/33；回归 30/30；
     行为轮次 54/56=0.9643；Final 51/53=0.9623；严格 EA 0.9500；
     执行错误 1（C5B004，基线既有）；违规执行 0
     （报告 d0_after_clarify_dev_20261029_124440.md）
```
