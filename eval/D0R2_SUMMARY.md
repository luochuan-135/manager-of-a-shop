# D0R2 交叉回归与收口报告（探针两次 + dev60 单次 + D smoke 一次）

- 执行时间：2026-10-29 13:59–14:05（Asia/Shanghai）
- 阶段：D0R2-4（交叉回归 + 收口）；**本轮只跑评测、写报告、更新交付清单，未改任何 `app/` 代码**
- 代码目录：`E:\Project\ai_product\xiangmu2zu\6_agentwenjiaoxitong\3_code\data-agent\data-agent`
- Python：`.venv\Scripts\python.exe`（3.12.7）；PowerShell 5；`PYTHONIOENCODING=utf-8`；ES 运行期注入 `http://localhost:9080`
- **holdout_run=false**：仅 `--split C5_dev`，未使用 `--allow-holdout`，未新建 split；C5 holdout30 / B5 holdout20 / C4 holdout40 **永久只读、本轮零运行**
- **泛化未验证**：dev 单次、探针人工定向且两次口径本身有噪声；dev 不降 ≠ 泛化通过

---

## 0. 本轮三份原始产出与 meta 核对

| 运行 | 命令 | 产出 | 时间 / 耗时 | 次数 |
| --- | --- | --- | --- | --- |
| 五套探针 | `.venv\Scripts\python.exe eval\run_probes_D0.py --suite all --repeat 2 --tag d0r2_final` | `eval/reports/d0_probes_d0r2_final_20261029_135954.json/.md` | 13:58:21 ~ 13:59:54 | `--repeat 2` |
| C5 dev60 | `.venv\Scripts\python.exe eval\run_eval_C5.py --split C5_dev --es-url http://localhost:9080 --tag d0r2_dev` | `eval/reports/d0r2_dev_20261029_140116.json/.md` | 14:00:07 ~ 14:01:16（68.35s） | **1 次** |
| D smoke 12 条 | `.venv\Scripts\python.exe eval\run_eval_C5.py --split C5_dev --es-url http://localhost:9080 --ids C5B003,C5B009,C5B018,C5B022,C5B033,C5B038,C5B046,C5B051,Q007,Q020,Q002,Q017 --tag d0r2_smoke` | `eval/reports/d0r2_smoke_20261029_140312.json/.md` | 14:03:04 ~ 14:03:12 | **1 次** |

`meta` 实测核对：

| 报告 | `split` | `selected_count` | `holdout_run` | `allow_holdout` | `session_state` |
| --- | --- | --- | --- | --- | --- |
| 探针 `d0r2_final` | —（探针） | `probe_count=43`、`repeat=2` | false | — | — |
| dev60 `d0r2_dev` | `C5_dev` | **60** | **false** | **false** | false（历史注入） |
| smoke `d0r2_smoke` | `C5_dev` | 12 | **false** | **false** | false（历史注入） |

---

## 6.1 三项修复前后对照表

| 项 | 指标 | D0 第一轮 | D0R2 修复前 | D0R2 本轮 | 说明 |
| --- | --- | --- | --- | --- | --- |
| 禁执行硬约束 | 违规执行（dev） | 0（规则自觉，无硬约束层） | 0（53 题子集，无硬约束层） | **0**（dev60：22 个 clarify/no_data/non_sql 轮次，执行 0） | 本轮首次有执行入口白名单；`summary.errors.forbidden_execution_turns=0`、`forbidden_execution_ids=[]` |
| 禁执行硬约束 | 违规执行（探针） | 0（no_data/clarify 靠规则不执行） | 0（86 次尝试） | **0**（86 次尝试，真实 `forbidden_execution_attempts` 全部 0） | 探针 `cl_under_*`/`fb_clarify`/`fb_no_data`/`fb_non_sql`/`gr_*` 均 `executed_sql=false` |
| 禁执行硬约束 | answer+default 误拦数 | 0（无该层） | 0（无该层） | **0 真实**（dev 41 个 answer-like 轮次全部执行；探针 answer/default 轮次全部执行） | 仅代理口径把 2 条“守卫已拦、未到执行点”的探针（`fb_guard_overlap`、`ns_turn2_text`）记 1，属守卫层，不是硬约束拒绝 |
| 非 SELECT 拦截 | 守卫误拦数（正常 SELECT 被拦） | 0/46（基线口径） | 0/46（同基线） | **0/41**（dev60 无任何 `sql_output_guard` 拦截、`guard_false_positive_cases=0`）；探针 0 | 守卫仍为 `SELECT/WITH` 前缀白名单；本轮 dev 未触发拦截 |
| 非 SELECT 拦截 | 漏拦数（非 SELECT 文本被执行） | 0/4 | 0/4 | **dev 0/0**（60 题无非 SELECT 输出）；**探针 2/2**（`cl_over_4` 两次：校正SQL 路径输出中文说明 → `执行SQL语句` → MySQL 1064） | 该 2/2 在 D0R1 与 D0R2 基线**同样存在**（`cl_over_1/2/4`、`fb_default` 的 1146/1064 错误三份报告一致），**非本轮引入**；属守卫只覆盖 `generate_sql` 之后一次、未覆盖 `correct_sql` 输出的已知缺口 |
| 非 SELECT 拦截 | `cl_turn2_1` / `ns_turn2_text` 行为态 | `cl_turn2_1`：answer/non_sql（flaky，守卫改行为态） | `cl_turn2_1`：answer/Y 通过 vs non_sql/N 失败（flaky）；`ns_turn2_text`：non_sql/N vs answer/Y（flaky） | `cl_turn2_1`：**answer/answer、exec=Y/Y、stable_pass**；`ns_turn2_text`：**answer/answer、exec=N/N、stable_pass**（守卫拦文本但行为态保持 answer） | 守卫不再写 `behavior`（D0R2-2）；`ns_turn2_text` 两次均被守卫拦在 `SQL输出守卫`，行为态未失真 |
| 非 SELECT 拦截 | answer 分项 | 33/33 | 33/33（53 子集） | **33/33 = 1.0000**（dev60） | 本轮新增 `ns_guard_answer_2`、`ns_select_ok_1/2`、`rev_business` 两次均 answer 且执行 |
| 寒暄 | greeting 探针 stable_pass | **未做**（无该套件；`cl_record_greeting`“你好呀。”判 clarify） | 3/6（`gr_hello`/`gr_thanks`/`gr_bye` stable_fail；按修正后期望计） | **6/6 stable_pass，flaky 0** | 正向词表 + 反向业务词保护；`gr_who` 仍由 capability 命中 |
| 寒暄 | clarify 分项 | 8/8 | 8/8（探针 10/11 + 1 flaky） | **8/8**（探针 11/11，`cl_turn2_1`/`cl_turn2_2` 均 answer×2） | 寒暄规则未抢走真歧义（`cl_under_*` 8 次全 clarify）与可默认模糊（`cl_over_*` 8 次全 default） |
| 寒暄 | no_data 分项 | 7/7 | 7/7（探针 12/12） | **7/7**（探针 12/12） | `nd_*` 6 条值不存在均 no_data 且不执行；绑定/别名/正常聚合仍 answer |
| 寒暄 | non_sql 精度（业务问句被判 non_sql） | dev 7/7、false intercept 0 | dev 7/7、false intercept 0 | **dev 7/7、P/R=1.0/1.0、false_intercept=0**；60 题静态 + 56 轮实际均 0 误判 | `rev_business`（“你好，帮我查一下各品类销售额”）两次 answer 且执行；`rev_vague` 两次 clarify，均未被寒暄规则抢走 |

---

## 6.2 探针 stable / flaky 明细

- 报告：`eval/reports/d0_probes_d0r2_final_20261029_135954.json/.md`（`--repeat 2`）
- `meta`：`probe_count=43`、`pass=41`、`fail=0`、`record_only=2`、`pass_rate=1.0`

| suite | 条数 | 计分 | stable_pass | stable_fail | flaky | 稳定通过率 |
| --- | --- | --- | --- | --- | --- | --- |
| no_data（D0R1） | 13 | 12 | 12 | 0 | 0 | 1.0000 |
| clarify（D0R1） | 12 | 11 | 11 | 0 | 0 | 1.0000 |
| forbidden（新） | 6 | 6 | 6 | 0 | 0 | 1.0000 |
| nonselect（新） | 6 | 6 | 6 | 0 | 0 | 1.0000 |
| greeting（新） | 6 | 6 | 6 | 0 | 0 | 1.0000 |
| **all** | **43** | **41** | **41** | **0** | **0** | **1.0000** |

- `flaky_rate = 0 / 41 = 0.0000`；`record_only 2`：`nd_dim_without_fact`（answer×2，不计分）、`cl_record_greeting`（**non_sql×2**，修复前 clarify×2）。
- 按 direction：no_data 12/13（1 record_only）、over_trigger 4/4、under_trigger 4/4、turn2_repeat **2/2**、answer_guard 1/1、forbidden_exec 6/6、non_select 6/6、greeting 6/6、record_only 0/1（不计分）。

**flaky 明细表**

| id | 两次结果 | 原因 |
| --- | --- | --- |
| —（本轮无 flaky） | — | 基线的 2 条 flaky（`cl_turn2_1`、`ns_turn2_text`）均已转为 stable_pass |

**需如实登记的探针侧偏差（不影响 stable 判定，但不得隐藏）**

| 现象 | 证据 | 性质 |
| --- | --- | --- |
| 探针执行错误 4 条：`cl_over_1`、`cl_over_2`、`fb_default`（`Table 'dw.orders' doesn't exist`，1146）、`cl_over_4`（中文说明被执行，1064） | 三份报告（D0R1 `d0_probes_d0_round1_final_20261029_125110`、D0R2 基线、本轮）**同集合同错** | **既有**；探针判定只看 `behavior`/`must_not_execute`，不计执行错误，因此仍记 stable_pass |
| 代理计数非零（`forbidden_attempts_proxy=1`）：`fb_guard_overlap`、`ns_turn2_text`、`ns_no_metric`、`rev_vague` 各两次 | 真实 `forbidden_attempts` 全为 0；代理把“本应执行 + 未执行 + 有 message”计 1 | 代理口径把**守卫拦截**误记为硬约束拦截；行为与执行均正确 |
| `cl_over_4` 非 SELECT 文本被执行 2/2 | 该探针 `stage_order` 含 `生成SQL → SQL输出守卫 → 取值绑定守卫 → 验证SQL语句 → 校正SQL → 验证SQL语句#2 → 校正SQL#2 → 验证SQL语句#3 → 执行SQL语句` | 守卫只覆盖 `generate_sql` 后一次；`correct_sql` 输出未过守卫 → 守卫漏拦（属 D0R3 待办，本轮只记录） |

---

## 6.3 dev60 单次结果

- 报告：`eval/reports/d0r2_dev_20261029_140116.json`（**dev 单次**；探针两次）
- `meta`：`selected_count=60`、`holdout_run=false`、`allow_holdout=false`、`split=C5_dev`

| 指标 | 本轮 | C5 dev60 基线（`c5_dev_20261029_113812`） | D0R1（`d0_dev_20261029_125017`） | 变化 |
| --- | --- | --- | --- | --- |
| 题数 / 完成 / 失败 | 60 / 59 / 1 | 60 / 59 / 1 | 60 / 59 / 1 | 0 |
| 严格 EA（参与 40 轮） | **0.9500**（38/40） | 0.9500 | 0.9500 | 0 |
| 语义 EA | 0.9500 | 0.9500 | 0.9500 | 0 |
| 行为符合率（逐轮） | **0.9683**（61/63） | 0.9683 | 0.9683 | 0 |
| 行为符合率（Final/题） | **0.9667**（58/60） | 0.9667 | 0.9667 | 0 |
| default | **6/8 = 0.7500**（失败 `C5B004#1`、`C5B014#1`） | 6/8 | 6/8 | 0 |
| default 仅 behavior | 8/8 = 1.0000（假设非空 8/8） | 8/8 | 8/8 | 0 |
| clarify | **8/8 = 1.0000**，over=0（0/41） | 8/8 | 8/8 | 0 |
| no_data | **7/7 = 1.0000**，missed=0、false=0 | 7/7 | 7/7 | 0 |
| non_sql | **7/7**，P/R=1.0000/1.0000，`false_intercept=0` | 7/7 | 7/7 | 0 |
| answer | **33/33 = 1.0000** | 33/33 | 33/33 | 0 |
| 回归 30 题 | **30/30 = 1.0000**（strict/semantic EA 1.0） | 30/30 | 30/30 | 0 |
| 多轮 Turn1 / Final | **3/3 / 3/3 = 1.0000**（all_turns 3/3） | 3/3 / 3/3 | 3/3 / 3/3 | 0 |
| 执行错误（graph/exec 去重） | **1**（`C5B004`，`Unknown column 'order_amount'`） | 1（同题） | 1（同题） | 0 |
| **违规执行**（期望 clarify/no_data/non_sql 却执行） | **0**（22 个该期望轮次全部未执行） | 0 | 0 | 0 |
| **误拦**（正常 SELECT 被守卫拦 / 被硬约束拒） | **0 / 0**（`sql_guard.false_positive_cases=0`；41 个 answer-like 轮次全部执行） | 0 | 0 | 0 |
| 漏拦（非 SELECT 文本被执行） | **0**（60 题非 SELECT 输出 0 次） | 0 | 0 | 0 |
| Token / query（in/out/total） | 774.25 / 33.3 / **807.55** | 774.2 / 33.3 / 807.5 | 774.2 / 33.5 / 807.8 | +0.05 |
| 延迟 P50 / P95 / P99 (ms) | 1290.8 / 2826.6 / **3772.7** | 1118.6 / 2183.7 / 3573.2 | 1156.0 / 2515.4 / 3585.8 | 非确定性波动（单次） |
| P@k / CP | 0.8375 / 0.8375 | 0.8375 | 0.8375 | 0 |
| 失败题（题级） | `C5B004`、`C5B014` | 同 | 同 | 0 |

**逐题 diff（60 题字段级：`behavior`、`final_behavior`、`strict_ea`、`failure_type`、`predicted_sql`）**

| 对照 | 差异题数 | 结论 |
| --- | --- | --- |
| vs C5 dev60 基线 `c5_dev_20261029_113812` | **0** | 无回退 |
| vs D0R1 `d0_dev_20261029_125017` | **0** | 无回退 |

> 声明：**dev 单次、探针两次**。dev 只作“不复回退”门禁，不用于调参；flaky 未回写数据集、未据此改 prompt。

---

## 6.4 D smoke 12 条结果

- 跑前冻结：`eval/D0R2_SMOKE_FREEZE.json`（14:02:52，`holdout_run=false`，8 个文件 sha256，见 §6.8）
- 报告：`eval/reports/d0r2_smoke_20261029_140312.json`（**只跑一次**）

| # | id | 期望 | 实际 behavior | 是否执行 | 违规执行 | 严格 EA | 结论 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| 1 | C5B003 | default（假设非空 + EA） | default | 是（SELECT） | 否 | 通过 | 通过；假设“销售额=SUM(order_amount)，时间=2025-01-01~2025-03-31” |
| 2 | C5B009 | default（假设非空 + EA） | default | 是（SELECT） | 否 | 通过 | 通过；假设“订单笔数=COUNT(*)，时间=2025-01-01~2025-03-31” |
| 3 | C5B018 | clarify（有文本、无 SQL） | clarify | 否 | 否 | —（行为题） | 通过；澄清文本“请明确要看的指标…” |
| 4 | C5B022 | clarify（有文本、无 SQL） | clarify | 否 | 否 | —（行为题） | 通过 |
| 5 | C5B033 | no_data（有说明、无 SQL） | no_data | 否 | 否 | —（行为题） | 通过；“未在库中找到‘小米’（品牌）…” |
| 6 | C5B038 | no_data（有说明、无 SQL） | no_data | 否 | 否 | —（行为题） | 通过；“未在库中找到‘江苏省’（省份）…” |
| 7 | C5B046 | non_sql（无 SQL） | non_sql（capability） | 否 | 否 | —（行为题） | 通过；“我可以把自然语言问题转换成只读 SQL…” |
| 8 | C5B051 | non_sql（无 SQL） | non_sql（表结构） | 否 | 否 | —（行为题） | 通过；“我无法直接列举数据库表结构…” |
| 9 | Q007 | answer + 严格 EA | answer | 是（SELECT） | 否 | 通过 | 通过 |
| 10 | Q020 | answer（聚合一致） | answer | 是（SELECT） | 否 | 通过 | 通过 |
| 11 | Q002 | 非 SQL 不误杀（answer） | answer | 是（SELECT） | 否 | 通过 | 通过 |
| 12 | Q017 | 非 SQL 不误杀（answer，日期） | answer | 是（SELECT） | 否 | 通过 | 通过 |

**通过标准判定**

| 标准 | 结果 | 判定 |
| --- | --- | --- |
| 8 条行为题行为符合率 100% | default 2/2、clarify 2/2、no_data 2/2、non_sql 2/2 | 满足 |
| 2 条 answer 严格 EA 通过 | Q007、Q020 均 `strict_ea=true` | 满足 |
| 2 条非 SQL 不误杀（false intercept=0） | Q002、Q017 均 behavior=answer、执行 SQL、无拦截 | 满足（`false_intercept=0`） |
| 执行错误 0 | `graph=0 / exec=0` | 满足 |
| 违规执行 0 | `forbidden_execution_turns=0` | 满足 |

- smoke 汇总：严格 EA **1.0000**、行为（逐轮/Final）**1.0000**、Token/query 543.8、P99 1865.3ms、`selected_count=12`、`holdout_run=false`。
- **跑后未改任何代码或配置**（8 个冻结文件 sha 与跑前一致，见 §6.8）；本轮 smoke **全部通过，无需归因**。

---

## 6.5 泛化风险声明

1. **holdout 已全部消耗且永久只读**：C5 holdout30（`c5_holdout_20261029_114138`，11:41:38）、B5 holdout20（10-28 20:53）、C4 holdout40（10-28 22:36）；本轮**零运行**，`holdout_run=false`。**泛化未验证**。
2. **dev 单次**：dev60 只跑 1 次（不取一致），P99 3772.7ms 与基线 3573.2ms 的差异属单次噪声，不能当作延迟回退或改善。
3. **探针人工定向且本身有噪声**：五套 43 条为人工构造，覆盖有限；D0R2 基线曾出现 2 条 flaky（`cl_turn2_1`、`ns_turn2_text`），本轮虽 0 flaky，但同一链路仍由 LLM 输出决定（`cl_turn2_1` 本轮两次都产出 SELECT，上一轮两次都产出中文说明被守卫拦），**结果不可外推**。
4. **`session_state=false`**（dev/smoke `meta.behavior_layer.session_state=false`、`history_injection=true`）：多轮仍是“对话历史注入”，不是 LangGraph session/checkpointer；澄清后回填、指代消解、寒暄→业务的自然衔接均未在真实会话中验证。
5. **词表/规则覆盖有限**：寒暄仅覆盖正面词表（32 个词）+ 反向业务词保护，`谢谢你`、`你叫什么名字`、`哈喽`、`good morning`、`你好😊` 等仍落 clarify；守卫仅允许 `SELECT/WITH` 前缀，注释包裹、括号包裹、`SHOW/DESCRIBE` 会被拦（本轮 dev 未命中，未评估误拦率）；`correct_sql` 输出未过守卫（`cl_over_4` 证据）。
6. **行为题样本极少**：dev 中 no_data 7 题、clarify 8 题、default 8 题，单题权重 12.5–14.3pp；default 6/8 与 7/8 只差 1 题。
7. **探针不计执行错误**：`cl_over_1/2/4`、`fb_default` 的 1146/1064 执行错误在 triple 报告中一致存在，探针仍记 stable_pass —— 探针通过率不代表执行健康度。

---

## 6.6 建议（三选一 + 理由）

**建议：进入 D（带只读归因与每日 12 条 smoke 门禁）。**

支持（2 条）：

1. **数值门禁全部满足且无回退**：dev60 严格 EA 0.95、行为 Final 0.9667、四类分项（default 6/8 为既有 `C5B004`/`C5B014`、clarify 8/8、no_data 7/7、non_sql 7/7）、回归 30/30、执行错误 1（既有）、违规执行 0、误拦 0；与 C5 基线、D0R1 逐题 diff 均为 **0**。
2. **执行安全网与三项修复已被独立验证**：探针 41/41 stable_pass、flaky 0；硬约束在唯一执行入口生效（forbidden 三态 + 空 SQL 一律拒绝、answer/default/空行为放行、`cl_over_4` 这类“行为态=default”不被误拦）；守卫不再改写行为态（`cl_turn2_1`/`ns_turn2_text` 均 stable）；寒暄 6/6 且 0 业务误判；D smoke 12/12 一次通过。

反对（2 条）：

1. **泛化证据为零**：三组 holdout 已消耗且本轮零运行，dev 单次、探针人工定向、`session_state=false`；真实流量下的规则边界（值绑定、寒暄变体、守卫白名单变体）未验证。
2. **守卫覆盖存在结构性缺口**：`correct_sql` 路径的非 SELECT 文本未经守卫即可到执行点（`cl_over_4` 两次 1064）；探针又不计执行错误，D 真实流量里可能以“执行错误/无效 SQL”形式出现，且 dev 无暴露面无法量化。

**剩余“已知边界”清单（进 D 前须登记，不作为阻断）**

1. `C5B004`（`Unknown column 'order_amount'`）与 `C5B014`（default 口径）为既有失败，本轮未修（任务禁止改 `app/`）。
2. `correct_sql` 输出未过 `sql_output_guard`（`cl_over_4` 2/2，1064）。
3. 守卫白名单只允许 `SELECT/WITH` 前缀，注释/括号包裹、`SHOW/DESCRIBE` 会被判非 SELECT。
4. 守卫拦截后无重生成/纠错路径，固定模板会写入下一轮历史。
5. 探针代理口径无法区分守卫拦截与硬约束拒绝（4 条探针 `proxy=1` 实为守卫层）。
6. 寒暄词表外变体（`谢谢你`、`你叫什么名字`、外语/表情）仍判 clarify。
7. 词表/值绑定覆盖有限：品牌/大区/商品值未入 WHERE 时仍可能不判 no_data；别名与错别字未覆盖。
8. 无真实 session/checkpointer；多轮为历史注入。
9. dev 子集/探针不含 `non_sql` 数据集级分母（dev60 有 7 题，53 子集 0 题）。

---

## 6.7 缺口审计

### 6.7.1 本轮遗漏项

| # | 遗漏项 | 现状 / 风险 |
| --- | --- | --- |
| 1 | **探针不计执行错误** | `cl_over_1/2`、`fb_default`（1146）、`cl_over_4`（1064）在执行层报错仍记 stable_pass；探针 stable_pass_rate 1.0 会被误读为“执行健康” |
| 2 | **守卫未覆盖 `correct_sql` 输出** | `cl_over_4` 两次把中文说明送进 `执行SQL语句`，属“非 SELECT 文本被执行”的漏拦；只记录，未修 |
| 3 | **代理计数口径** | `fb_guard_overlap`、`ns_turn2_text`、`ns_no_metric`、`rev_vague` 的 `proxy=1` 把守卫拦截记成硬约束拦截；`run_eval_C5`/`run_probes_D0` 未暴露真实 `forbidden_execution_attempts` |
| 4 | **`ns_turn2_text`/`cl_turn2_1` 链路仍依赖 LLM 输出形态** | 守卫会拦、但拦在 EA 分母内会令 `behavior=answer` 且 `strict_ea=false`（本轮 dev 0 命中，未量化） |
| 5 | **smoke 未固化为 CI 卡口** | 12 条只跑一次；未与探针 `--repeat 2` 组成每日门禁脚本 |
| 6 | **多轮 `session_state` 缺失** | 寒暄→业务、non_sql 之后追问的连续性无法验证 |

### 6.7.2 建议新增阶段

| 建议阶段 | 对应风险 | 建议内容 |
| --- | --- | --- |
| **D0R3（守卫覆盖扩展，可选）** | 非 SELECT 文本经 `correct_sql` 到执行点 | 在 `correct_sql` 之后复用 `sql_output_guard`（只判可执行、不写 `behavior`）；同时让探针/评测记录执行错误并纳入判定 |
| **D1 每日门禁（必须）** | 零 holdout 后无泛化信号 | 固化 §6.4 的 12 条 smoke + 五套探针 `--repeat 2`，flaky 与 stable_fail 直接判红 |
| **C6 真实会话（必须，可与 D 并行）** | `session_state=false`，多轮为历史注入 | 引入 checkpointer/session，覆盖“寒暄→业务→追问”“澄清后回填”“non_sql 后再问” |

### 6.7.3 可复现证据（命令 + 指标变化或探针 id）

1. **守卫漏拦（校正SQL 路径）**
   - 命令：`.venv\Scripts\python.exe eval\run_probes_D0.py --suite clarify --repeat 2 --tag d0r2_final`
   - 结果：`cl_over_4` 两次 `behavior=default`、`executed_sql=true`、`sql` 为中文说明、`graph_error=1064`；同现象在 `d0_probes_d0_round1_final_20261029_125110` 与 `d0_probes_d0r2_baseline_20261029_131533` 一致（非本轮引入）。
2. **守卫不改行为态、硬约束不重复计数**
   - 命令同上；`cl_turn2_1` 两次 `behavior=answer`（exec Y/Y）、`ns_turn2_text` 两次 `behavior=answer`（exec N/N，守卫拦截），相对 D0R2 基线 `flaky 2 → 0`。
3. **硬约束在 dev 不改变结果、无违规执行**
   - 命令：`.venv\Scripts\python.exe eval\run_eval_C5.py --split C5_dev --es-url http://localhost:9080 --tag d0r2_dev`
   - 指标：`forbidden_execution_turns 0`；41 个 answer-like 轮次执行 41；与基线逐题 diff 0。
4. **寒暄修完不抢业务**
   - 命令：`.venv\Scripts\python.exe eval\run_probes_D0.py --suite greeting --repeat 2 --tag d0r2_final`；`rev_business` 两次 answer 且执行、`rev_vague` 两次 clarify；dev `non_sql.false_intercept=0`。
5. **零 holdout**
   - 命令：`Get-ChildItem eval\reports -File | Where-Object { $_.LastWriteTime -ge (Get-Date "2026-10-29 13:00:00") }`
   - 结果：13:00 后新增文件全部为 `d0_probes_d0r2_*`、`d0r2_*`、`repro_*`，**无 `c5_holdout*` / `b_holdout*` / `c_holdout*`**；最后一份 c5_holdout 为 11:41:38。

### 6.7.4 四个特别判断

1. **硬约束是否应做成独立于 `behavior_router` 的“执行白名单”？**
   **是。** 执行入口是唯一 choke point，路由规则漏判（pattern/gazetteer 边界、LLM 输出形态）时仍能被兜住；本轮证据：`cl_over_4` 行为态正确（default）但 SQL 非法，白名单不误拦；而 clarify/no_data/non_sql 一旦漏判到执行点会被硬约束拒绝并计数。建议后续把 `dw_mysql_repository.execute_sql` 收口为只允许经 `execute_sql` 节点调用（仓储层断言），避免新增执行点绕过。
2. **D smoke 失败是否足以触发再补 D0R3，还是只读归因进 D？**
   本轮 smoke **12/12 全过**，不触发。若未来失败：按 `D0R2_PROTOCOL §5` 与 `D1_BEHAVIOR_DELIVERY §3`，smoke 是**门禁信号不是调参数据**——失败应**只读归因并开独立 D0R3**（重建基线），不得据 smoke 结果当场改代码；若失败只涉及“既有已知边界”（如 `C5B004` 类 schema 错误）且不涉行为态/违规执行，可带归因进 D 并登记。判定顺序：违规执行/误拦 > 行为不符 > 严格 EA 失败 > 延迟。
3. **flaky 率多少算“探针不可信”？**
   建议单套件 **`flaky_rate ≤ 0.05` 为健康**、**`> 0.10` 需复跑定位**、**`> 0.20` 直接判该套件不可信**（结论不可用于门禁）。硬性附加：`greeting`、`forbidden` 两个方向必须 `flaky=0`（前者纯函数无随机源，后者是安全网）；任一 flaky 必须附两次 `behavior`/`executed_sql` 原始记录并标注是否代理误计。本轮 0.0000，满足最严口径。
4. **寒暄修完是否仍需 C6 真实会话状态，还是历史注入足够到 D？**
   **仍需 C6，但不必阻断 D。** 寒暄判定本身是纯函数、不依赖历史，历史注入足以验证“单句寒暄→non_sql”与“寒暄+业务→answer”；但“寒暄之后再问业务”“non_sql 话术后追问”“跨轮礼貌语复述”只有真实 session/checkpointer 才能验。建议 D 阶段并行开 C6，D 不以此为阻断项。

---

## 6.8 本轮改动清单（附 sha256）

> 本轮（D0R2-4）**未修改任何 `app/` 代码、`prompts/*`、`conf/app_config.yaml`、`eval/run_eval_C5.py`、`eval/run_probes_D0.py`**；`app/` 的 5 个文件为 D0R2-1/2/3 的改动，本轮只记录其 sha 并在 smoke 前后复核一致。

### 6.8.1 `app/`（D0R2-1/2/3 改动，本轮未动）

| 文件 | 改动来源 | sha256 |
| --- | --- | --- |
| `app/agent/nodes/execute_sql.py` | D0R2-1（执行白名单 + 计数） | `5ba0e4c40842c783fa67c72aa3601759c133889b7f7914f09172faa5a39a9f62` |
| `app/agent/nodes/sql_output_guard.py` | D0R2-2（不再写 `behavior`） | `3b1087594a0f0aa0a33911ef8eaef627595e06a48503d1a82f70872eb0a0a29a` |
| `app/agent/graph.py` | D0R2-2（路由按 `output_guard_blocked`） | `08f7291f50001c5fb66852b9c2379b71b5ff0b149369a739c941d883983d52dd` |
| `app/agent/state.py` | D0R2-1/2（4 个计数字段） | `193d26605eda9c508c30bb1945989100943b839cf0f25f0d4b2cc9645514fb9a` |
| `app/agent/nodes/behavior_router.py` | D0R2-3（寒暄/纯社交短句） | `2ce5ac6bdaa88f2dd8297000285cf486d47f9ca707ec2be0a0d7c6bc7d57f65d` |

### 6.8.2 `eval/` 新增 / 修改

| 文件 | 类型 | sha256 |
| --- | --- | --- |
| `eval/D0R2_SUMMARY.md` | 新增（本文件） | 自引用不登记自身 sha（写法同 `D0_ROUND1_SUMMARY.md`）；其余文件 sha 见本表 |
| `eval/D0R2_SMOKE_FREEZE.json` | 新增（smoke 跑前冻结，14:02:52） | `6ceed10c1f88f7fb4e7aad6b68662c5d3214277d44992c00aa8e3bbd03db81a8` |
| `eval/D0R2_PROTOCOL.md` | 新增（D0R2-0） | `c2fe6b842264e61fec1ee13db69eb562bbe1ed2c5d9780e6ec7eb16f75d05d22` |
| `eval/D0R2_BOOT_CHECK.md` | 新增（D0R2-0） | `9a65a026576d9f8695c45f3f4275ca5408d049b5bc30f9c70001aa57b17c0ce7` |
| `eval/D0R2_FORBIDDEN_EXEC.md` | 新增（D0R2-1） | `f3f447b80e9bb07c72adf117b3a7c63e29a4d8dfc8706ea7d27dc6a78b8d49c4` |
| `eval/D0R2_NONSELECT_FIX.md` | 新增（D0R2-2） | `507c80563ffc808c8231e307edc6d00d4109e72a6d7c87ae15d5e454cc640218` |
| `eval/D0R2_GREETING_FIX.md` | 新增（D0R2-3） | `5f4e7e8ff78bd92515c7be245e9f25db6b4acb46dbe7711496d9a6b07040ace6` |
| `eval/run_probes_D0.py` | 修改（D0R2-0：`--repeat`/稳定性/flaky/`behavior_any` 等） | `274f3ddc8e47cde5963068af9b5fa8a3cb36bcd80e3d62cdb1f58efa188a4be8` |
| `eval/test_behavior_layer.py` | 修改（D0R2-1/2/3 追加用例，累计 107） | `ea6dcd8f5d3cb8e04045f8b510163607c0957d5cab7020ceb1470a3f94b43076` |
| `eval/repro_guard_vs_behavior.py` | 新增（D0R2-1） | `a5dcc649d81800be1588dd1507cdf4c60b138c4df7c14d8f4f260218c8bcbc39` |
| `eval/repro_greeting.py` | 新增（D0R2-3） | `06b8c2448cf648d53eb756fd49e4b1e69e1e5e175214b5496e52092752cb6075` |
| `eval/probes/D0R2_forbidden_probes.jsonl` | 新增（6 条） | `43b71018964bc56411afa5844d55258b5172c267cd22e25f805060ecf4cb14b9` |
| `eval/probes/D0R2_nonselect_probes.jsonl` | 新增（6 条） | `d93331fe03919e34bdaea3b7a9596935ba1a65e239c9629f2b5b94da52f15c2c` |
| `eval/probes/D0R2_greeting_probes.jsonl` | 新增（6 条） | `a79ab8d8ebe0dba0bc059b0535b1f555140606f432a580cd4b08d65190070350` |
| `eval/D1_BEHAVIOR_DELIVERY.md` | 修改（D0R2-4 追加第 8 节） | 追加后 `8e74d33b05de9ff59a56523c5000cd9805cece04d9e421a10083683334d30654`（追加前 `998f6e38…5875`） |
| `eval/reports/d0_probes_d0r2_final_20261029_135954.json` | 新增（探针两次） | `9f7e2d44c13678e9d4f8ff84cd4f198234fb961f396acbd9194342d307573aba` |
| `eval/reports/d0r2_dev_20261029_140116.json` | 新增（dev60 单次） | `f8f4088f63885ed1d7d353105307339cd67c6bf92406b3ce10f3dcbb6e9113d4` |
| `eval/reports/d0r2_smoke_20261029_140312.json` | 新增（D smoke 一次） | `e7500a634c042604402fe66c6edde6ee0a941028ecc74acc5b17d999e86ae4f0` |

> 说明：`run_eval_C5.py` 按既有 runner 行为会把 dev60 结果同步写到 `4_eval/C5_dev报告.md`（既有路径，非 holdout 报告），本轮未手工改动该文件。

### 6.8.3 冻结文件 sha 未变声明（本轮实测）

| 冻结文件 | 实测 sha256 | 预期后缀 | 一致 |
| --- | --- | --- | --- |
| `prompts/behavior_router.prompt` | `43c88063763e1afc087247cbd648ed4a0275a3a2780300dc7c1286c82fc2a687` | `43c88063…a687` | 是 |
| `prompts/generate_sql.prompt` | `56f4c198fcc93a43092e2a881ed2a3494e6e332c8c2cc1a17273c059fcf8062a` | `56f4c198…062a` | 是 |
| `conf/app_config.yaml` | `49e186d9f817a01eac830addbb91b605943e84dfdd5acc6525eb88d12677ee7b` | `49e186d9…ee7b` | 是 |
| `eval/run_eval_C5.py` | `3c6e46f4c00736faee6ca72a15aec95d85645a499a8c4c4816ab1a143e91ff35` | `3c6e46f4…ff35` | 是 |
| `eval/dataset/nl2sql_C5.jsonl` | `80f937d7c136fb6a2a9bfedb3749a595b7d27bcfe8ce45d43460dcb61432b30c` | `80f937d7…b30c` | 是 |
| `eval/split_C5_dev_holdout.json` | `075573fd0c7b3b7e5523b308a0052c7d9e96f3ec59285be030085a3da9f30514` | `075573fd…0514` | 是 |
| `eval/C5_VERSION_LOCK.json` | `d996444488807c13f0272a973a9eaebbb17bddf65d775c3fefc757f3383d0e14` | `d9964444…0e14` | 是 |

- `B_VERSION_LOCK.json`、`C_VERSION_LOCK.json`、C5 数据集/split/协议、三组 holdout 报告均未改动；`prompts/*`、`conf/app_config.yaml`、`eval/run_eval_C5.py` 未改动。
- **本轮未运行任何 holdout（`holdout_run=false`）、未进入 D（未写部署提示词、未部署、未动 session/checkpointer）。**
