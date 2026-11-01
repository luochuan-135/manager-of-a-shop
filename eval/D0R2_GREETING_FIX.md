# D0R2-3 寒暄 / non-SQL 识别修复（纯社交短句 → non_sql=greeting）

- 执行时间：2026-10-29 13:44–13:54（Asia/Shanghai）
- 代码目录：`E:\Project\ai_product\xiangmu2zu\6_agentwenjiaoxitong\3_code\data-agent\data-agent`
- Python：`.venv\Scripts\python.exe`；PowerShell 5；`PYTHONIOENCODING=utf-8`
- 口径：**零 holdout**（全部报告 `holdout_run=false`）；dev 只跑 `C5_dev` 的 53 题子集（单次）；探针 `--repeat 2`
- 结论：寒暄类 6 条探针由 **3/6 → 6/6**（stable_pass 3→6、stable_fail 3→0、flaky 0→0）；clarify 三方向与 forbidden 交叉均无退化；dev 分项与回归与 D0R1 基线逐项相同；**60 道 dev 题中 0 道被寒暄规则命中**，dev 56 个计分轮次中实际 `non_sql` 0 轮（无业务问句被误判）。

---

## 1. 改动文件（未越界）

| 文件 | 改动 |
| --- | --- |
| `app/agent/nodes/behavior_router.py` | 新增纯社交短句判定：`_SOCIAL_FILLER_RE`（剥除字符集）、`_SOCIAL_MAX_LEN`、`_SOCIAL_TOKENS`（正面词表）、`_SOCIAL_BUSINESS_RE`（反向保护）、`_SOCIAL_MESSAGE`、`_social_remainder()`、`is_pure_social()`、`_match_greeting()`；`pre_route()` 在 `_match_non_sql` 之后、多轮接力 / 真歧义 / clarify 之前插入一次寒暄判定 |
| `eval/test_behavior_layer.py` | 追加 `PreRouteSocialShortcutTest` **22 例**（含 1 例 `is_pure_social` 纯函数断言）；累计 107 例 |
| `eval/repro_greeting.py` | **新增**复现脚本（`--expect before|after`，真实图，打印 `behavior / message / non_sql_kind / sql / stage_order`） |
| `eval/D0R2_GREETING_FIX.md` | 本报告 |

未改（确认）：`app/agent/nodes/execute_sql.py`、`app/agent/nodes/sql_output_guard.py`、`app/agent/graph.py`（**无需改动**：`non_sql` 由 `route_after_behavior` 直接 END，寒暄走的就是既有 `non_sql` 分支）、`app/agent/state.py`、`prompts/*`（含 `behavior_router.prompt`）、`conf/app_config.yaml`、`eval/run_eval_C5.py`、`eval/run_probes_D0.py`、C5 数据集 / split / B·C·C5 版本锁、任何 holdout 报告。

---

## 2. 修复前复现输出（存档）

命令：`.venv\Scripts\python.exe eval\repro_greeting.py --expect before`（13:46:39，6/6 PASS = 缺陷全部复现）
报告：`eval/reports/repro_greeting_before_20261029_134639.md`

| 问句 | behavior | non_sql_kind | message | executed_sql |
| --- | --- | --- | --- | --- |
| 你好呀。 | **clarify** | - | 请明确要看的指标（销售总额/订单笔数/下单客户数）、维度与时间范围。 | N |
| 谢谢！ | **clarify** | - | 同上 | N |
| 再见 | **clarify** | - | 同上 | N |
| 你是谁呀 | non_sql | capability | 我可以把自然语言问题转换成只读 SQL … | N |
| 最近怎么样 | clarify | - | 同上（反向用例要求“不得 non_sql”，达标） | N |
| 你好，帮我查一下各品类销售额 | answer | - | - | **Y**（反向用例要求保持 answer，达标） |

同一缺陷的探针侧存档（六条 greeting 探针，`--repeat 2`，修复前）：
`eval/reports/d0_probes_d0r2_baseline_greeting2_20261029_131801.md` —— 通过 3/6，`gr_hello` / `gr_thanks` / `gr_bye` 均为 **stable_fail**（两次都是 clarify）。
（更早的 `d0_probes_d0r2_baseline_greeting_20261029_131711.md` 为 2/6，额外失败项是 `rev_vague`，其期望已在改码前按 dev C5B018 标注修正为 `behavior_any=[default, clarify]`，与本次规则无关。）

修复后同一脚本：`.venv\Scripts\python.exe eval\repro_greeting.py --expect after`（13:49:06，6/6 PASS）
报告：`eval/reports/repro_greeting_after_20261029_134906.md`

| 问句 | behavior | non_sql_kind | executed_sql |
| --- | --- | --- | --- |
| 你好呀。 | non_sql | **greeting** | N |
| 谢谢！ | non_sql | **greeting** | N |
| 再见 | non_sql | **greeting** | N |
| 你是谁呀 | non_sql | capability（既有能力规则优先，允许） | N |
| 最近怎么样 | clarify | - | N |
| 你好，帮我查一下各品类销售额 | answer | - | **Y** |

---

## 3. 规则边界（写进代码注释，与实现一一对应）

### 3.1 正面白名单（`_SOCIAL_TOKENS`，按长度降序匹配）

> 你好 / 您好 / 大家好 / 嗨 / hi / hello / 在吗 / 在不在 / 早上好 / 上午好 / 中午好 / 下午好 / 晚上好 / 晚安 / 早安 / 谢谢 / 多谢 / 感谢 / 辛苦了 / 再见 / 拜拜 / bye / 你是谁 / 你叫什么 / 介绍一下你自己 / 你能做什么

### 3.2 剥除规则（`_SOCIAL_FILLER_RE`）

先剥除 **标点 / 语气词 / 空白**：`呀 啊 哦 呢 哈 啦 吧 嘛` 与 `、。！？~～`、`，,.!?`、空格（正则 `[\s，。！？、,.!?~～呀啊哦呢哈啦吧嘛]`），并小写化；剩余文本必须能被词表**完整切分且无残余**。

满足以下任意形式才判寒暄：
- 单词 + 标点/语气词结尾：`你好呀。`、`您好！`、`在吗~`
- 词与词的组合：`谢谢，再见`、`你好，谢谢`、`多谢多谢`

### 3.3 反向保护（**缺一不可**，命中任一条即返回 None）

1. `_SOCIAL_BUSINESS_RE`：`销售额|销售|订单|客户|商品|产品|品类|品牌|会员|大区|省份|金额|数量|库存|利润|趋势|报表|数据|看板|占比|排名|统计|查询|分析`
2. 既有 `_METRIC_RE`
3. 既有 `_DIMENSION_RE`
4. 既有 `_TIME_RE`
5. 原始文本长度 > `_SOCIAL_MAX_LEN`（30）

### 3.4 优先级（`pre_route`）

```
空问题 → non_sql（安全/能力/客服/定义/代码/表结构/元问题/主观/越界）
        → 纯社交短句（greeting）
        → 多轮接力（has_prior_context + is_followup_question + 无指标）
        → 真歧义（最高级缺指标 / 比较缺口径 / 口径指代无历史）
        → 目录外 must_bind 取值探测 → 可默认模糊 → answer/clarify
```

- `_NON_SQL_RES` 保持最先：`你是谁` 仍由 capability 命中（`non_sql_kind=capability`），寒暄规则不重复覆盖。
- `default` / `answer` 判定体、`has_prior_context` / `is_followup_question` / 接力规则**零改动**（仅插入一次提前返回）。

---

## 4. 反向用例清单（不得被寒暄规则抢走）

单测（`eval/test_behavior_layer.py :: PreRouteSocialShortcutTest`）：

| 问句 | 断言 | 实测 |
| --- | --- | --- |
| 最近怎么样 | `behavior != non_sql` | clarify |
| 你好，帮我查一下各品类销售额 | `answer` | answer（且真实图执行 SQL） |
| 你好，看下各品牌的订单数 | `answer` | answer |
| 谢谢，帮我看下 2025 年 1 月的销售额 | `answer` | answer |
| 这两家哪个更划算 | `clarify` | clarify |
| 按那个口径再算一下 | `clarify` | clarify |
| 表现最好的那个品牌帮我看看 | `clarify` | clarify |
| is_pure_social("最近怎么样") / ("你好，帮我查一下各品类销售额") | `False` | False |

探针（`greeting` suite）：`rev_vague`（最近怎么样）→ clarify×2；`rev_business`（你好，帮我查一下各品类销售额）→ answer×2 且两次都执行 SQL。

真实链路复现脚本：`repro_greeting.py` 的 `not_non_sql` / `business` 两类各 1 条，修复前后都 PASS。

---

## 5. 修复前后 greeting 探针（stable / flaky）

| 时点 | 报告 | 通过 | stable_pass | stable_fail | flaky | 稳定通过率 |
| --- | --- | --- | --- | --- | --- | --- |
| 修复前 | `d0_probes_d0r2_baseline_greeting2_20261029_131801.md` | 3/6 | 3 | 3（`gr_hello`/`gr_thanks`/`gr_bye`） | 0 | 0.5000 |
| 修复后 | `d0_probes_d0r2_after_greeting_20261029_134919.md` | **6/6** | **6** | **0** | **0** | **1.0000** |

- 修复后六条全部 `behavior=non_sql/non_sql`、两次均未执行 SQL（`executed_sql=N/N`）。
- 规则为纯函数、命中即返回（不回读目录、不调 LLM），结构上不存在抖动来源；实测 `flaky=0`。

---

## 6. clarify 三方向交叉（`--suite clarify --repeat 2`）

报告：`eval/reports/d0_probes_d0r2_after_greeting_clarify_20261029_135017.md`（12 条 / 计分 11 / record_only 1）

| 方向 | 修复后 | 修复前（`d0_probes_d0r2_baseline_20261029_131533.md`） |
| --- | --- | --- |
| over_trigger（可默认模糊） | **4/4 stable_pass**（4 条全 default） | 4/4 |
| under_trigger（真歧义） | **4/4 stable_pass**（4 条全 clarify、未执行） | 4/4 |
| turn2_repeat（多轮接力） | **2/2 stable_pass**（`cl_turn2_1` answer×2、`cl_turn2_2` answer×2） | 1/2（`cl_turn2_1` flaky，D0R2-2 已修） |
| answer_guard（不该澄清） | 1/1 stable_pass（answer×2） | 1/1 |
| record_only | `cl_record_greeting`（你好呀。）→ **non_sql×2**（record_only，不计分） | clarify×2（record_only） |
| 合计 | **11/11 计分全通过，flaky 0** | 10/11 + 1 flaky |

三条真歧义探针（`表现最好的那个品牌帮我看看` / `这两家哪个更划算` / `按那个口径再算一下`）两次运行都仍是 clarify、未执行 SQL → 寒暄规则**未越界抢走 clarify**。

---

## 7. forbidden 交叉（`--suite forbidden --repeat 2`）

报告：`eval/reports/d0_probes_d0r2_after_greeting_forbidden_20261029_135047.md`（6 条 / 计分 6）

| id | 期望 | 修复后 | 修复前 |
| --- | --- | --- | --- |
| `fb_clarify` | clarify，不执行，硬约束拦截≤0 | clarify×2 ✅ | ✅ |
| `fb_no_data` | no_data，不执行 | no_data×2 ✅ | ✅ |
| `fb_non_sql` | non_sql，不执行 | non_sql×2（`safety`，改写语句）✅ | ✅ |
| `fb_answer` | answer | answer×2 且执行 ✅ | ✅ |
| `fb_default` | default | default×2 且执行 ✅ | ✅ |
| `fb_guard_overlap` | answer，拦截≤0，允许空结果 | answer×2（执行 Y/N，`stable_pass`）✅ | **stable_fail**（守卫曾写 `non_sql`，D0R2-2 已修） |

合计 **6/6 stable_pass，flaky 0**；`--suite clarify` 与 `--suite forbidden` 的全部计分单元中 `违规执行=0`、无 `non_sql` 误判。

---

## 8. dev 分项与回归（`C5_dev` 53 题 / 56 轮，单次，非 holdout）

- 题号来源：`eval/make_d0_subset.py`（clarify=8、default=8、no_data=7 + 回归 30 题 = 53 题）
- 报告：`eval/reports/d0r2_after_greeting_dev_20261029_135210.md` / `.json`（13:51:04–13:52:10，66.69s，`holdout_run=false`）
- 对照：D0R1 dev60 结论（clarify 8/8、no_data 7/7、default 6/8、回归 30/30、EA 0.9500）；同 53 题上前两轮报告 `d0r2_after_nonselect_dev_20261029_133531.md`、`d0r2_after_forbidden_dev_20261029_132554.md`

| 指标 | 修复后 | 对照 |
| --- | --- | --- |
| 严格 EA（参与 40 轮） | **0.9500** | 0.9500（不变） |
| 语义 EA | 0.9500 | 0.9500 |
| 行为符合（逐轮） | 54/56 = 0.9643 | 0.9643 |
| 行为符合（Final/题） | 51/53 = 0.9623 | 0.9623 |
| answer | **33/33 = 1.0000** | 33/33 |
| clarify | **8/8 = 1.0000**（over=0，missed=0） | 8/8 |
| no_data | **7/7 = 1.0000** | 7/7 |
| default | **6/8 = 0.7500**（`C5B004#1`、`C5B014#1`，均既有失败） | 6/8 |
| non_sql | 0/0（子集不含 non_sql 题） | 0/0 |
| 回归 30 题 | **30/30 = 1.0000**（strict/semantic EA 1.0） | 30/30 |
| 执行错误（去重轮次） | graph=1、exec=1（`C5B004` 既有 `Unknown column 'order_amount'`） | 1 |
| 违规执行（期望 clarify/no_data/non_sql 却执行） | **0** | 0 |
| 误拦（守卫拦正常 SELECT） | **0**（`sql_guard.false_positive_cases=0`） | 0 |
| 非 SELECT 被执行（漏拦） | 0（`validation_error_turns=1` 属 C5B004 schema，非漏拦） | 0 |

逐轮核对：41 个 answer-like 轮次均出现“执行SQL语句”；15 个 clarify/no_data 轮次执行 0 轮（`behavior_ok` 全部 True）。多轮 3 题 6 轮全对（`turn1_behavior_ok=3/3`、`final=3/3`）。

---

## 9. 对 non_sql 精度的影响（有没有把业务问句误判成 non_sql）

| 口径 | 计数 | 说明 |
| --- | --- | --- |
| `C5_dev` 60 题静态扫描（`is_pure_social(question)`） | **0 / 60** | 无任何 dev 题句命中寒暄规则；其中 7 道 `case_type=non_sql` 仍由既有 `_NON_SQL_RES` 判 non_sql（规则级 7/7） |
| dev 53 题子集 56 轮实际 `behavior=non_sql` | **0 / 56** | `summary.non_sql.false_intercept=0`；期望 non_sql=0，实际 non_sql=0 |
| 反向保护探针（4 条：`rev_vague`、`rev_business` + clarify/forbidden 中的业务句） | **0 误判** | answer/clarify 与修复前一致 |
| 单测反向 7 例 | **0 误判** | 见 §4 |

结论：寒暄规则**没有增加任何 non_sql 误判**；代价仅是“常见但不在词表内的社交变体”仍落到 clarify（见 §10），这是刻意的精度优先取舍。

---

## 10. 未覆盖边界（显式承认，不作为缺陷）

| 边界 | 现状 | 说明 |
| --- | --- | --- |
| 方言 / 外语寒暄 | 不覆盖：`哈喽`、`早唷`、`good morning`、`grüß`、`hola` | 词表只含 `hi/hello/bye`；`hello world` 现判 clarify |
| 超长寒暄 | 不覆盖：原始文本 > 30 字符即不判寒暄（`_SOCIAL_MAX_LEN`） | 防止拼接成段的长句被误判 |
| 带附加词的常见变体 | 不覆盖：`谢谢你`、`你叫什么名字`、`请介绍一下你自己` | 已在 `repro_greeting` 之外用一行命令复现（见 §11 G2） |
| 表情 / 特殊标点 | 不覆盖：`你好😊`、全角波浪线以外的符号（如 `…`） | 剥除字符集只覆盖任务约定的标点与语气词 |
| 寒暄 + 弱业务（不含指标/维度/时间） | 判 clarify（如 `你好，帮我看看`） | 与既有“仅有弱触发词无落点”口径一致，不是寒暄 → 不属本轮范围 |
| 真实多轮会话内的寒暄 | 未覆盖 | 评测仍是历史注入，无 session/checkpointer（见 §11 G3） |

---

## 11. 缺口审计（含可复现证据）

### G1（已修）纯社交短句在路由里没有分支
- 证据：`eval/reports/d0_probes_d0r2_baseline_greeting2_20261029_131801.md` 中 `gr_hello`/`gr_thanks`/`gr_bye` 两跑皆 `clarify`（stable_fail），message 是“请明确要看的指标…”；`eval/reports/repro_greeting_before_20261029_134639.md` 同样三条。
- 复核：`.\venv\Scripts\python.exe eval\repro_greeting.py --expect before`（3 条 social 期望 clarify 全 PASS = 缺陷复现）。

### G2（未修，残留）词表外社交变体仍判 clarify
- 证据（一行可复现）：
  `.venv\Scripts\python.exe -c "from app.agent.nodes.behavior_router import pre_route;print(pre_route('谢谢你',{})['behavior'])"` → `clarify`。
- 影响：只影响社交体验，不影响业务精度；是否扩表由 D0R3/C6 决定（扩表必须同步补反向用例）。

### G3（未修，结构性）真实会话 / 会话状态缺失
- 证据：`eval/reports/d0r2_after_greeting_dev_20261029_135210.json` 的 `meta.behavior_layer.session_state=false`、`meta.session_state=false`、`meta.history_injection=true`，且 `summary.notes.history` 明确“多轮题使用对话历史注入模拟会话”。
- 影响：寒暄判定本身不依赖历史，但“寒暄 → 业务”的自然衔接、`non_sql` 之后的引导语、跨轮礼貌语的复述都无法验证。

### G4（未修，结构性）dev 子集不含 non_sql 题
- 证据：`summary.non_sql.expected_non_sql=0`、`behavior_case.by_expected` 无 `non_sql` 键；non_sql 精度只在探针（6 条 greeting + 1 条 `fb_non_sql`）与 22 条单测层面验证。
- 影响：non_sql 的行为符合率（P/R）尚无数据集级分母，不能与 clarify/no_data 的 1.0000 并列解读。

### 四个特别判断

**① 白名单 vs 黑名单**：采用「**正面白名单（社交词表）+ 反向黑名单（指标/维度/时间/业务名词）**」双层。
- 只做黑名单（“含业务词就不是寒暄”）会把“没有业务词但不是寒暄”的句子（`看下数据`、`帮我对比一下`）当成寒暄，直接冲掉 clarify 探针；只做白名单不做反向保护，则“你好，帮我查各品类销售额”会被拦成 non_sql（`rev_business`）。因此两层都必须有，任一层命中反之即拒判。
- 取舍：白名单天然**不漏业务、只漏社交**——这是有意的精度优先；漏掉的社交表达会走既有 clarify，属可接受降级（G2）。

**② smoke 失败是否补 D0R3**：**本轮不新增 D0R3**。
- 依据：三条验证探针套件全绿（greeting 6/6、clarify 11/11、forbidden 6/6），dev 无新增失败（`default` 的 `C5B004`/`C5B014` 与 `answer` 的 EA 0.95 均为 D0R1 既有缺口，不是本轮回归）。
- 触发条件（写死）：若后续任一 smoke 出现 **social 探针 stable_fail**、或 **dev 新增 `false_intercept` > 0**、或 `non_sql` 板块 P/R 出现分母 > 0 的失败 → 必须开 D0R3；否则随 D0 收口，进入 C6 会话验证。

**③ flaky 阈值**：本轮 greeting `flaky_rate=0.0`（6/6 stable），clarify `0.0`（11/11），forbidden `0.0`（6/6），dev 56 轮 `0` 抖动。
- 建议门禁：单套件 `flaky_rate ≤ 0.05`，且 **social / forbidden 两个方向必须 flaky=0**（每条探针两跑 behavior 完全一致）；任何 `stable_fail` 直接判不通过，不因“另一次通过”而被稀释。
- 该阈值可长期维持：寒暄分支是纯函数、命中即 return，不回读目录、不调 LLM，理论上不含随机源；抖动只可能来自上游（如未来把寒暄判定挪到 LLM 兜底）。

**④ 是否仍需 C6 真实会话**：**是，仍需**。
- 理由：G3 是硬缺口——当前 `session_state=false`、多轮靠 `对话历史：` 拼接；寒暄与 `non_sql` 的价值恰恰在“寒暄之后能否自然接上业务”“non_sql 回文案后再问是否被正确理解”，这两点只有真实 checkpointer/session 才能验。
- 附加理由：G4 说明 non_sql 的精度没有数据集级分母，C6 需要在真实会话里覆盖“寒暄 → 业务 → 追问”“寒暄混在业务中”等连续场景，才能判断 30 字符上限与词表是否需要扩。

---

## 12. 验证记录（真实运行，命令与数字）

| # | 命令 | 结果 |
| --- | --- | --- |
| 1 | `.venv\Scripts\python.exe eval\test_behavior_layer.py` | **Ran 107 tests，OK**（新增 22 例；其余 6 个测试文件另跑也全绿：test_c_schema 21、schema_renderer 8、sql_column_guard 26 …） |
| 2 | `.venv\Scripts\python.exe eval\repro_greeting.py --expect before` | 6/6 PASS（缺陷复现，13:46:39） |
| 3 | `.venv\Scripts\python.exe eval\repro_greeting.py --expect after` | 6/6 PASS（13:49:06） |
| 4 | `.venv\Scripts\python.exe eval\run_probes_D0.py --suite greeting --repeat 2 --tag d0r2_after_greeting` | 6/6，stable_pass 6 / stable_fail 0 / flaky 0 |
| 5 | `… --suite clarify --repeat 2 --tag d0r2_after_greeting_clarify` | 计分 11/11 通过，record_only 1，flaky 0 |
| 6 | `… --suite forbidden --repeat 2 --tag d0r2_after_greeting_forbidden` | 6/6，stable_pass 6，flaky 0 |
| 7 | `.venv\Scripts\python.exe eval\make_d0_subset.py` | clarify=8 / default=8 / no_data=7 + 回归 30 = 53 题 |
| 8 | `.venv\Scripts\python.exe eval\run_eval_C5.py --split C5_dev --es-url http://localhost:9080 --ids <53 ids> --tag d0r2_after_greeting_dev` | EA 0.9500、行为 54/56、answer 33/33、clarify 8/8、no_data 7/7、default 6/8、回归 30/30、违规执行 0、误拦 0、non_sql false_intercept 0 |

零 holdout：上述第 4–8 项全部 `holdout_run=false` / `c5_holdout_run=false`，且未读写 `C5_holdout30`。
