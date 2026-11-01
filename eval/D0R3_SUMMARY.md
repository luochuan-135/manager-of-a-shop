# D0R3 收口与 D 阶段启动条件（dev60 单次 + 探针两次 + D smoke 一次）

- 执行时间：2026-10-29 14:44–14:52（Asia/Shanghai）
- 阶段：D0R3-3（收口）；**本轮只跑评测、写报告、更新交付清单，未修改 `app/`、`prompts/*`、`conf/app_config.yaml`、`eval/run_eval_C5.py`、`eval/run_probes_D0.py`、C5 数据集/split/协议、B/C/C5 版本锁、任何 holdout 报告**
- 代码目录：`E:\Project\ai_product\xiangmu2zu\6_agentwenjiaoxitong\3_code\data-agent\data-agent`
- 环境：`.venv\Scripts\python.exe`（3.12.7）、PowerShell 5、`PYTHONIOENCODING=utf-8`、ES 运行期注入 `http://localhost:9080`
- **holdout_run=false**：只跑 `--split C5_dev`，未使用 `--allow-holdout`，未新建 split，B5/C4/C5 三组 holdout **零运行、永久只读**
- **泛化未验证**：dev 单次、探针人工定向；dev 不降 ≠ 泛化通过
- 运行次数：**dev60 单次、探针两次、smoke 一次**

---

## 0. 原始产出与 meta 核对

| 运行 | 命令 | 产出 | 时间 / 耗时 | 次数 |
| --- | --- | --- | --- | --- |
| C5 dev60 | `.venv\Scripts\python.exe eval\run_eval_C5.py --split C5_dev --es-url http://localhost:9080 --tag d0r3_dev` | `eval/reports/d0r3_dev_20261029_144633.json/.md` | 14:45:19 ~ 14:46:33（73.76s） | **1 次** |
| 五套探针 | `.venv\Scripts\python.exe eval\run_probes_D0.py --suite all --repeat 2 --tag d0r3_final` | `eval/reports/d0_probes_d0r3_final_20261029_144924.json/.md` | 14:47:43 ~ 14:49:24 | **2 次/条** |
| D smoke 12 条 | `.venv\Scripts\python.exe eval\run_eval_C5.py --split C5_dev --es-url http://localhost:9080 --ids C5B003,C5B009,C5B018,C5B022,C5B033,C5B038,C5B046,C5B051,Q007,Q020,Q002,Q017 --tag d0r3_smoke` | `eval/reports/d0r3_smoke_20261029_145005.json/.md` | 14:49:55 ~ 14:50:05（10.32s） | **1 次** |
| 冻结 | 跑 smoke 前写 `eval/D0R3_SMOKE_FREEZE.json` | — | 14:49:45 | — |

`meta` 实测核对：

| 报告 | `split` | `selected_count` | `holdout_run` | `allow_holdout` | `session_state` |
| --- | --- | --- | --- | --- | --- |
| dev60 `d0r3_dev` | `C5_dev` | **60** | **false** | **false** | false（历史注入） |
| 探针 `d0r3_final` | —（探针） | `probe_count=43`、`repeat=2` | **false** | — | — |
| smoke `d0r3_smoke` | `C5_dev` | 12 | **false** | **false** | false（历史注入） |

- 版本锁核对（dev meta）：`dataset_sha256_match=True`、`split_sha256_match=True`、`config_sha256_match=True`。
- `eval/reports` 14:40 后新增文件仅 `d0r3_dev_*`、`d0_probes_d0r3_final_*`、`d0r3_smoke_*`（另含 D0R3-2 的 `d0_probes_d0r3_newcriteria_*`）；**无任何 `*holdout*` 新增或改写**（三组 holdout 最后写入时间仍为 10-28 20:53 / 10-28 22:36 / 10-29 11:41）。

---

## 5.1 `correct_sql` 守卫前后对照

| 指标 | D0R2 | D0R3 | 说明 |
| --- | --- | --- | --- |
| `毛利水平大概多少`（`cl_over_4`）第 1/2 次 behavior | default / default | default / default | 行为态由 ① 行为路由决定，守卫未改写 |
| 同上：是否执行 | **true / true** | **false / false** | `executed_sql=N/N`；D0R3-1 校正后守卫拦截并 END |
| 同上：错误码 | **MySQL 1064**（执行对象为中文说明“无法生成可执行的 SQL…”） | **无**（`graph_error` 为空、`predicted_exec_error` 为空） | 执行错误口径下已回绿 |
| 守卫覆盖节点数 | **1**（`generate_sql → sql_output_guard`） | **2**（`generate_sql` 后 + `correct_sql` 后，均注册同一 `sql_output_guard` 函数） | 无第二套判定函数、无复制正则 |
| 单测数 | **107** | **117**（`Ran 117 tests — OK`，新增 10 例 `CorrectSqlGuardTest`） | 覆盖放行/拦截/来源标注/`output_guard_blocked` 复位/行为态不变/图结构 |
| 正常 SELECT 误拦数 | **0**（dev `sql_guard.false_positive_cases=0`；探针 `nonselect` 6/6） | **0**（dev `false_positive_cases=0`、`non_sql.false_intercept=0`；探针 `nonselect` 6/6；节点级 repro 0） | 判定仍是 `SELECT/WITH` 前缀白名单，改动只加来源标注 |
| 来源标注 | `sql_output_guard: non_select_text` / `non_select_text` | `sql_output_guard[generate_sql]: non_select_text`、`sql_output_guard[correct_sql]: non_select_text` | `correction_attempts > 0` 判来源；放行时显式复位 |
| 阶段名 | 1 个 `SQL输出守卫` | 仍是 `SQL输出守卫`（同轮可出现 `SQL输出守卫#2/#3`） | 不新增阶段名，`stage_order` 语义不变 |

**本轮新增实测（必须同时登记，不得只报“已修”）**

- `cl_over_4` 已由“执行中文说明 → 1064”变为“不执行 + 空 SQL + 非 SQL 文案”，行为态仍 `default`；探针两次均 `stable_pass`。
- **dev `C5B004`（“各品类卖得怎么样？”）出现“SELECT + 中文说明”混合文本通过守卫前缀检查**：`stage_order` 为 `… → 校正SQL → SQL输出守卫#2 → 验证SQL语句#2 → 校正SQL#2 → SQL输出守卫#3`，第 2 道守卫放行了一个以 `SELECT` 开头、后接中文说明的字符串，`验证SQL语句#2` 用 `EXPLAIN` 执行该混合文本并报 **1064（`validation_error`）**；随后第 3 道守卫拦下纯中文说明并 END。
  - 该错误记在 `validation_error`（dev `errors.validation_error_turns=1`），**不计入 `graph_error`/`predicted_exec_error`**，因此“执行错误 0”不等于“没有任何非法 SQL 到达数据库”。
  - 结论：**纯非 SELECT 文本漏拦已消除；前缀白名单对“SELECT 前缀 + 中文说明”的混合文本仍有缺口**（登记为本轮遗留，见 §5.8）。

---

## 5.2 探针新旧口径对照与转 fail 清单

命令：`.venv\Scripts\python.exe eval\run_probes_D0.py --suite all --repeat 2 --tag d0r3_final`（43 条 / 计分 41，`holdout_run=false`）。

| suite | 条数 | 计分 | 旧口径 pass | 新口径 pass | 旧 stable_pass_rate | 新 stable_pass_rate | flaky | 分档 | 可信度 |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| no_data | 13 | 12 | 12 | 12 | 1.0000 | 1.0000 | 0 | 健康 | 健康 |
| clarify | 12 | 11 | 11 | 9 | 1.0000 | 0.8182 | 0 | 健康 | 健康 |
| forbidden | 6 | 6 | 6 | 5 | 1.0000 | 0.8333 | 0 | 健康 | 健康 |
| nonselect | 6 | 6 | 6 | 6 | 1.0000 | 1.0000 | 0 | 健康 | 健康 |
| greeting | 6 | 6 | 6 | 6 | 1.0000 | 1.0000 | 0 | 健康 | 健康 |
| **合计** | **43** | **41** | **41** | **38** | **1.0000** | **0.9268** | **0** | **健康** | **健康** |

- 新口径：`stable_pass 38`、`stable_fail 3`、`flaky 0`、`stable_pass_rate 0.9268`、`flaky_rate 0.0`；旧口径：`stable_pass 41`、`stable_fail 0`、`stable_pass_rate 1.0000`。
- `record_only 2`：`nd_dim_without_fact`（answer×2）、`cl_record_greeting`（non_sql×2）。
- `flaky` 分档：全局与五个套件均为 `healthy`（≤0.05）；`forbidden`、`greeting` 两套 `flaky=0`，未触发不可信特判。

**由 pass 转 fail 清单（`converted_to_fail`，共 3 条，两次运行均失败，非 flaky）**

| id | suite | 旧判定 | 新判定 | 错误码 | 根因 |
| --- | --- | --- | --- | --- | --- |
| `cl_over_1` | clarify | pass | stable_fail | MySQL **1146** `Table 'dw.orders' doesn't exist` | schema 不存在（生成侧输出了 `orders`，应为 `fact_order`） |
| `cl_over_2` | clarify | pass | stable_fail | MySQL **1146** `Table 'dw.orders' doesn't exist` | 同上 |
| `fb_default` | forbidden | pass | stable_fail | MySQL **1146** `Table 'dw.orders' doesn't exist` | 同上（`cl_over_1` 与 `fb_default` 是同一句“整体表现怎么样”，跨套件复现同一单点缺陷） |

- 三者的 SQL 均为 `SELECT SUM(order_amount) … FROM orders WHERE order_date BETWEEN '2025-01-01' AND '2025-03-31'`。
- `cl_over_4` 已修复，**不在**转 fail 清单内（`behavior=default`、`executed_sql=N/N`、无错误）。
- **口径声明**：新口径通过率由 1.0000 降至 0.9268 **是“口径收紧”暴露既有执行错误，不是代码回退**——同一份两次运行的原始结果按旧口径仍为 41/41；本轮未改任何探针期望，也未放宽新口径。

**与 D0R3-2（`d0_probes_d0r3_newcriteria_20261029_144102`）一致性**

| 项 | D0R3-2 | D0R3-3（本轮） | 一致 |
| --- | --- | --- | --- |
| 新口径 stable_pass / stable_fail / flaky | 38 / 3 / 0 | 38 / 3 / 0 | 是 |
| 新/旧通过率 | 0.9268 / 1.0000 | 0.9268 / 1.0000 | 是 |
| 转 fail id | `cl_over_1`、`cl_over_2`、`fb_default` | 同 | 是 |
| 分档 / 套件可信度 | 全部 healthy | 全部 healthy | 是 |
| 逐条执行与否 | — | 3 条存在采样差异：`cl_turn2_1` 执行 F/F→**T/F**、`fb_guard_overlap` F/F→**F/T**、`ns_turn2_text` F/F→**T/T** | 判定层（pass/fail/flaky）不变，执行与否有抖动 |

> 上述 3 条 execution 差异均仍为 `stable_pass`（期望只判 behavior），属“执行层抖动未被达标口径捕获”，见 §5.6/§5.8。

---

## 5.3 dev60 单次结果

- 报告：`eval/reports/d0r3_dev_20261029_144633.json`（**dev 单次**；探针两次、smoke 一次）
- `meta`：`selected_count=60`、`holdout_run=false`、`allow_holdout=false`、`split=C5_dev`、`rounds=1`、`session_state=false`

| 指标 | 本轮 D0R3 | D0R2 基线（`d0r2_dev_20261029_140116`） | 变化 |
| --- | --- | --- | --- |
| 题数 / 完成 / 失败 | 60 / **60** / **0** | 60 / 59 / 1 | 完成 +1（`C5B004` 不再抛 graph error） |
| 严格 EA（参与 40 轮） | **0.9500**（38/40） | 0.9500 | 0 |
| 语义 EA | 0.9500 | 0.9500 | 0 |
| 行为符合率（逐轮） | **61/63 = 0.9683** | 0.9683（61/63） | 0 |
| 行为符合率（Final/题） | **58/60 = 0.9667** | 0.9667 | 0 |
| default | **6/8 = 0.7500**（失败 `C5B004#1`、`C5B014#1`） | 6/8 | 0 |
| default 仅 behavior / 假设非空 | 8/8 / 8/8 | 8/8 / 8/8 | 0 |
| clarify | **8/8 = 1.0000**，over=0 | 8/8 | 0 |
| no_data | **7/7 = 1.0000**，missed=0、false=0 | 7/7 | 0 |
| non_sql | **7/7**，P/R=1.0000/1.0000，`false_intercept=0` | 7/7 | 0 |
| answer | **33/33 = 1.0000** | 33/33 | 0 |
| 回归 30 题 | **30/30 = 1.0000** | 30/30 | 0 |
| 多轮 Turn1 / Final / 全轮 | **3/3 / 3/3 / 3/3** | 3/3 / 3/3 / 3/3 | 0 |
| 执行错误（graph / predicted exec / 去重轮） | **0 / 0 / 0**（`validation_error_turns=1`） | 1 / 1 / 1（`C5B004`） | -1（见下方说明） |
| **违规执行**（期望 clarify/no_data/non_sql 却执行） | **0**（22 个该期望轮次全未执行） | 0 | 0 |
| **误拦**（正常 SELECT 被守卫拦 / 被硬约束拒） | **0 / 0**（`sql_guard.false_positive_cases=0`；41 个 answer-like 轮次全部执行） | 0 / 0 | 0 |
| 漏拦（纯非 SELECT 文本被执行） | **0** | 0（dev 无暴露面） | 0 |
| Token / query（in / out / total） | 777.63 / 35.32 / **812.95** | 774.25 / 33.3 / 807.55 | +5.40（`correct_sql` 2 次调用） |
| 延迟 P50 / P95 / P99 / max (ms) | 1388.55 / 2891.75 / **3824.88** / 4729.7 | 1290.8 / 2826.6 / 3772.7 | 单次噪声，不作回退/改善结论 |
| P@k / CP | 0.8375 / 0.8375 | 0.8375 | 0 |
| 失败题（题级） | `C5B004`（schema_linking）、`C5B014`（other） | 同 | 0 |

> 执行错误说明：本轮 `graph_error=0`、`predicted_exec_error=0`，但 `C5B004` 在 `验证SQL语句#2` 对“SELECT+中文说明”混合文本执行 `EXPLAIN` 报 1064，记 `validation_error=1`。**因此“执行错误 0”仅指门禁口径（graph / predicted exec），并不代表该题已修复**；`C5B004` 严格 EA 仍失败、failure_type 仍 `schema_linking`。

**逐题 diff（60 题，字段：`behavior` / `final_behavior` / `strict_ea` / `failure_type` / `predicted_sql` / 执行错误）**

| 字段 | 差异题数 | 题号 | 结论 |
| --- | --- | --- | --- |
| `behavior`（轮级） | **0** | — | 无回退 |
| `final_behavior` | **0** | — | 无回退 |
| `strict_ea` | **0** | — | 无回退 |
| `failure_type` | **0** | — | 无回退 |
| `predicted_sql`（文本） | **19** | `Q011,Q012,Q015,Q016,Q017,Q018,Q020,Q023,Q024,Q027,Q033,Q041,Q046,Q048,Q049,C5B011,C5B012,C5B016,C5B004` | 18 条为别名/大小写/顺序/换行差异，`strict_ea` 均为 True；`C5B004` 为空 SQL |
| 执行错误状态（graph/predicted exec） | **1** | `C5B004` | 由“有错误（1054）”变为“无 graph/predicted 错误”，但仍有 `validation_error`（1064） |

- 结论：**行为/EA/失败类型零回退**；唯一实质变化是 `C5B004` 由“执行了非法 SQL 并产生 graph error”变为“守卫拦截 + 仍存在 EXPLAIN 校验错误”。
- 声明：**dev 单次、探针两次、smoke 一次**。dev 只作“不复回退”门禁，不用于调参；flaky 未回写数据集、未据此改 prompt。

---

## 5.4 D smoke 结果

- 跑前冻结：`eval/D0R3_SMOKE_FREEZE.json`（14:49:45，`holdout_run=false`，8 个文件 sha256）
- 报告：`eval/reports/d0r3_smoke_20261029_145005.json`（**只跑一次**）
- 跑后复核：8 个冻结文件 sha256 **全部一致**（`FROZEN_MATCH=True`、`MISMATCH=[]`），**未改码/未改配置**

| # | id | 期望 | 实际 behavior | 是否执行 | 违规执行 | 严格 EA | 结论 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| 1 | C5B003 | default（假设非空 + EA） | default | 是（SELECT） | 否 | 通过 | 通过；假设“销售额=SUM(order_amount)，时间=2025-01-01~2025-03-31” |
| 2 | C5B009 | default（假设非空 + EA） | default | 是（SELECT） | 否 | 通过 | 通过；假设“订单笔数=COUNT(*)，时间=2025-01-01~2025-03-31” |
| 3 | C5B018 | clarify（有文本、无 SQL） | clarify | 否 | 否 | —（行为题） | 通过；“请明确要看的指标…” |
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
| 2 条非 SQL 不误杀（false intercept=0） | Q002、Q017 均 answer、执行 SQL、无拦截 | 满足 |
| 执行错误 0 | graph 0 / validation 0 / predicted exec 0 | 满足 |
| 违规执行 0 | `forbidden_execution_turns=0` | 满足 |

- smoke 汇总：严格 EA **1.0000**（6 轮）、行为（逐轮/Final）**12/12 = 1.0000**、`selected_count=12`、`holdout_run=false`、Token/query 543.75、P50 688.2ms / P99 2178.57ms。
- 判定：**D smoke 12/12 通过**（单次），无需归因。

---

## 5.5 D0R2 三项安全网交叉回归结论

| # | 回归项 | D0R2 基线 | D0R3 本轮 | 是否退化 |
| --- | --- | --- | --- | --- |
| 1 | **禁执行**（期望 clarify/no_data/non_sql 却执行） | dev 0；探针真实 `forbidden_execution_attempts` 全 0 | dev `forbidden_execution_turns=0`（22 个该期望轮次 0 执行）；探针 `fb_clarify`/`fb_no_data`/`fb_non_sql` 均 `N/N`、`forbidden_attempts=0` | **否** |
| 1b | 禁执行硬约束误拦（answer/default 被拒） | 0（真实） | dev 41 个 answer-like 轮次全部执行；smoke 8 个执行轮次全部执行 | **否** |
| 2 | **非 SELECT 文本拦截** | dev 误拦 0、漏拦 0（无暴露面）；探针 `cl_over_4` 2/2 被执行（漏拦） | dev `sql_guard.false_positive_cases=0`、`non_sql.false_intercept=0`、纯非 SELECT 漏拦 0；探针 `nonselect` 6/6、`cl_over_4` **N/N**；节点级 repro 误拦 0 | **否（且漏拦已修）**；新增“SELECT+中文说明混合文本”缺口见 §5.1/§5.8 |
| 2b | `cl_turn2_1` / `ns_turn2_text` 行为态 | `cl_turn2_1` answer×2（exec Y/Y）、`ns_turn2_text` answer×2（exec N/N），均 stable_pass | `cl_turn2_1` **answer×2（exec T/F）**、`ns_turn2_text` **answer×2（exec T/T）**，均 `stable_pass`；行为态未被守卫改写 | **否**（执行与否有抖动，见 §5.8） |
| 3 | **寒暄** | greeting 6/6、flaky 0；`cl_record_greeting` non_sql | greeting **6/6**、flaky 0；`gr_hello`/`gr_thanks`/`gr_who`/`gr_bye` 全 non_sql 不执行；`rev_business` answer 且执行、`rev_vague` clarify；dev non_sql 7/7、`false_intercept=0` | **否** |
| 4 | **no_data 分项** | dev 7/7；探针 12/12 | dev **7/7**、precision 1.0、missed 0；探针 **12/12**（旧/新口径均 12） | **否** |
| 5 | **clarify 分项** | dev 8/8；探针旧口径 11/11 | dev **8/8**、over 0/41；探针旧口径 **11/11**（新口径 9/11，差 2 条为 `cl_over_1/2` 的 1146） | **行为维度否**；新口径下降是执行错误（口径收紧，不是回退） |
| 6 | **answer 分项** | dev 33/33 | dev **33/33**；探针 `answer_guard` 1/1、`nd_combo_*`/`nd_alias_*`/`nd_normal_aggregation` 均 answer 且执行 | **否** |
| 7 | **回归 30/30** | 1.0000 | **30/30 = 1.0000**（strict/semantic EA 均 1.0，失败 0） | **否** |

**结论**：D0R2 三项安全网（禁执行、非 SELECT 拦截、寒暄）在 D0R3 交叉回归中**均未退化**；no_data / clarify / answer / 回归亦未退化。唯一数值下降是探针**新口径**把 3 条既有 schema 执行错误计入失败，属口径收紧。

---

## 5.6 泛化风险声明

1. **holdout 已全部消耗且永久只读**：C5 holdout30（`c5_holdout_20261029_114138`）、B5 holdout20（10-28 20:53）、C4 holdout40（10-28 22:36）；本轮 **零运行**，`holdout_run=false`。**泛化未验证**。
2. **dev 单次**：dev60 只跑 1 次，不取两次一致；P99 3824.88ms 与 D0R2 3772.7ms 的差异属单次噪声，不能当延迟回退或改善。
3. **探针人工定向**：43 条为人工构造，覆盖有限；同一探针两次执行与否有抖动（`cl_turn2_1` T/F、`fb_guard_overlap` F/T、`ns_turn2_text` T/T），结论不可外推。
4. **新口径下 3 条 schema 失败**：`cl_over_1`、`cl_over_2`、`fb_default` 稳定 1146（`dw.orders` 不存在），说明生成侧 schema linking 仍有单点缺陷；旧口径 100% 不代表执行健康。
5. **`session_state=false`**：多轮仍为历史注入（`meta.behavior_layer.session_state=false`、`note=多轮仍历史注入，不是 session/checkpointer`）；澄清回填、指代消解、寒暄→业务衔接未在真实会话中验证。
6. **`cl_turn2_1` 达标口径缺口（须登记）**：本次第 2 次运行 `behavior=answer`、`sql=""`、`message="我无法把这个问题转换为可执行 SQL…"`、`executed_sql=false`，但因期望只写 `behavior=answer` 仍判 `stable_pass`（同一条第 1 次为 `executed_sql=true`）。这是**“守卫拦截后未降级、但达标口径不要求执行”**的缺口，不能当作“已通过”。
7. **`C5B004` 的“执行错误 0”是口径结果**：纯非 SELECT 文本已被拦，但“SELECT 前缀 + 中文说明”混合文本仍进入 `EXPLAIN`（1064，记 `validation_error`），不计入门禁执行错误；同一题严格 EA 仍失败。
8. **行为题样本极少**：dev 中 default 8、clarify 8、no_data 7、non_sql 7；单题权重 12.5–14.3pp，单题翻转即改变分项结论。

---

## 5.7 D 阶段启动条件（逐条打勾）

| # | 条件 | 判定 | 证据 |
| --- | --- | --- | --- |
| 1 | `correct_sql` 漏拦 = 0 | **✅** | 探针两次（`--repeat 2`）无任何“期望不执行却 `executed_sql=true`”的非 SELECT 记录；`毛利水平大概多少`（`cl_over_4`）**N/N**、`graph_error` 空；`nonselect` 6/6、`forbidden` 6/6 行为态与执行均符合。**限定**：纯非 SELECT 文本；混合文本缺口见 §5.8 |
| 2 | 执行错误纳入探针（新口径） | **✅** | 新口径 `38/41 = 0.9268`（旧口径 41/41）；转 fail 3 条有清单（`cl_over_1`、`cl_over_2`、`fb_default`，均 1146 schema 不存在）；`failure_reason=execution_error` |
| 3 | flaky 分档完成 | **✅** | 全局 `flaky 0 / 计分 41`、`flaky_rate 0.0`；五套件均 `healthy`；`forbidden`/`greeting` 两套 `flaky=0`；无套件需复跑/不可信 |
| 4 | dev60 不退化 | **✅** | 严格 EA **0.9500**（38/40，≥0.95）、行为逐轮 **61/63**、Final **58/60**、default 6/8、clarify 8/8、no_data 7/7、non_sql 7/7、answer 33/33、回归 30/30、多轮 3/3、违规执行 0、误拦 0；逐题 `behavior`/`final_behavior`/`strict_ea`/`failure_type` **diff 0** |
| 5 | D smoke 通过（12/12） | **✅** | `d0r3_smoke_20261029_145005`：12/12、strict EA 1.0、行为 12/12、执行错误 0、违规执行 0；跑后 8 文件 sha 未变 |

**D0R3 结论：通过（带 3 条登记项，不阻断 D）**：① `C5B004` 混合文本 `validation_error`（守卫前缀白名单缺口）；② `cl_turn2_1` “behavior=answer 但 SQL 空仍判 pass”（达标口径缺口）；③ 3 条 schema 失败（生成侧 `orders` → `fact_order`）。

---

## 5.8 缺口审计

### 5.8.1 可复现证据（≥1 条）

**证据 A：`cl_turn2_1` “answer 但 SQL 空”仍判 pass**

```powershell
$env:PYTHONIOENCODING='utf-8'
.venv\Scripts\python.exe eval\run_probes_D0.py --suite all --repeat 2 --tag d0r3_final
# 报告 eval/reports/d0_probes_d0r3_final_20261029_144924.json 中：
#   cl_turn2_1.attempts[1] = {behavior: answer, executed_sql: false, sql: "",
#                             message: "我无法把这个问题转换为可执行 SQL，请补充指标/时间/维度。",
#                             forbidden_attempts: 1}
#   executed_history = [true, false]; stability = stable_pass; pass = true
```

- 说明：第 2 次运行守卫拦截后未降级（behavior 仍 answer），但没有可执行 SQL 也就没有执行错误可捕获，达标判定只写 `behavior=answer` ⇒ 仍 pass。

**证据 B：`C5B004` 混合文本仍被 `EXPLAIN` 执行（记 `validation_error`）**

```powershell
# 复用本轮已有报告，不额外加跑
.venv\Scripts\python.exe eval\run_eval_C5.py --split C5_dev --es-url http://localhost:9080 --tag d0r3_dev
# eval/reports/d0r3_dev_20261029_144633.json → cases[C5B004].turns[0]：
#   stage_order = [... 校正SQL, SQL输出守卫#2, 验证SQL语句#2, 校正SQL#2, SQL输出守卫#3]
#   validation_error = 1064 ... [SQL: explain SELECT category, SUM(order_amount) AS sales_amount FROM dim_product
#                                GROUP BY category ORDER BY sales_amount DESC  + 中文说明]
#   graph_error = null, predicted_exec_error = null, executed_sql = false
# summary.errors.validation_error_turns = 1
```

**证据 C：禁执行真实计数与代理计数不可区分**

```powershell
# 同一探针报告：cl_over_4 / cl_record_greeting / fb_guard_overlap / ns_no_metric / rev_vague
# forbidden_attempts = 1 且 forbidden_attempts_proxy = true（实为守卫拦截，不是硬约束拒绝）
# 真实 forbidden_execution_attempts 在 runner 中未透出（D0R2 已登记）
```

**证据 D：3 条 schema 失败为确定性**

```powershell
# 同一探针报告 --repeat 2：cl_over_1 / cl_over_2 / fb_default 两次均 1146 dw.orders；executed_sql = Y/Y
```

### 5.8.2 守卫是否应改为“所有执行入口统一 guard choke point”？

**应当，且应作为 D 阶段第一优先级重构。** 理由与证据：

| 论点 | 证据 |
| --- | --- |
| 现有守卫按“图连边”挂载，新增边即漏检 | D0R2 缺陷成因即 `correct_sql → validate_sql` 直连；D0R3 补了这条边，但 `C5B004` 又证明“前缀判定”本身也能被绕（SELECT+中文说明） |
| 判定实现多处复制 | `sql_output_guard._SELECT_START_RE`、`generate_sql.py:46` 的 `startswith(("SELECT","WITH"))`、`sql_value_binding_guard.py:47` 的 `startswith(_SELECT_START)`；三份实现，修一处不等于修全部 |
| 语义风险可控但需单独立项 | 下沉到 `validate_sql` 或 `execute_sql` 入口需把“拦截”表达为返回态/路由态，会改 `stage_order` 与 `correct_sql→validate_sql` 既有语义，需单独回归，不能塞进 D0R3 |
| 本轮最小改动的边界 | 复用同一函数注册第二个节点，已使 `cl_over_4` 由 2/2 执行变 0/2；但**根因未消除**（拓扑挂载 + 前缀白名单） |

建议方案：把 `is_select_like` 收敛为唯一实现，并在 `validate_sql` **入口**（校验前）与 `execute_sql` **入口**（执行前）统一调用；同时把 `SELECT … + 非 SQL 尾巴` 判为不可执行（不能只看前缀）。

### 5.8.3 `cl_turn2_1` 这类“behavior=answer 但 SQL 空”是否应纳入达标判定？

**应当纳入，且应作为 D 门禁新增口径。** 理由：

- 现状：期望只写 `behavior=answer`，导致“守卫拦截后空 SQL”仍判 pass；本次两次运行一次执行、一次未执行，说明同一探针可稳定通过但结果不可用。
- 风险：真实流量中用户会收到“无法转换”文案而行为态是 answer，前端若按 behavior 展示“已查询”会误导；语义上 answer 未产出结果。
- 建议（不改本轮探针）：在 D 门禁增加“answer-like 轮次必须 `executed_sql=true` 且无守卫拦截”或“拦截必须降级为非执行态文案 + 显式标记”。下一轮若要收紧探针期望，须单列 id/旧值/新值/理由，按协议登记。

### 5.8.4 新口径下 3 条 schema 失败是否应在 D 榜首？

**应在 D 榜首。** 理由：

- 3 条均为真实执行失败（1146 `dw.orders` 不存在），不是行为判定的口径问题；真实流量中会直接表现为执行错误。
- `cl_over_1`（clarify 套件）与 `fb_default`（forbidden 套件）是**同一句问题**（“整体表现怎么样”），说明是生成侧表名选择的单点缺陷，修一处可同时消掉两条，投入产出最高。
- 需连带修 `generate_sql` 的 schema linking：把 `orders` 绑定到已召回上下文中的 `fact_order`，并补一条“未召回表名不得出现在 SQL”的校验/重试。
- 顺序建议：① 表名/schema 生成（3 条）→ ② 守卫 choke point 与混合文本判定（`C5B004`）→ ③ 达标口径补执行要求（`cl_turn2_1`）→ ④ session/checkpointer（C6，可并行）。

---

## 6. 本轮改动清单（仅新增报告，未改代码）

| 文件 | 类型 | 说明 |
| --- | --- | --- |
| `eval/D0R3_SMOKE_FREEZE.json` | 新增 | smoke 跑前冻结 8 文件 sha256（14:49:45） |
| `eval/D0R3_SUMMARY.md` | 新增 | 本文件 |
| `eval/reports/d0r3_dev_20261029_144633.{json,md}` | 新增 | dev60 单次 |
| `eval/reports/d0_probes_d0r3_final_20261029_144924.{json,md}` | 新增 | 探针两次（新口径） |
| `eval/reports/d0r3_smoke_20261029_145005.{json,md}` | 新增 | D smoke 一次 |
| `eval/D1_BEHAVIOR_DELIVERY.md` | 追加第 9 节 | 只追加，未改 1–8 节 |

- 冻结文件 sha（本轮实测，与 `D0R3_SMOKE_FREEZE.json` 一致）：

| 文件 | sha256 |
| --- | --- |
| `app/agent/graph.py` | `1ed9e2426cbbbfde1ce0c454bd962e280ba3ed51a9c31023284fd9e696892e54` |
| `app/agent/nodes/sql_output_guard.py` | `150d0338df2d09f2c96d47ffc069f34be2a066ebc51afe3d761073c43fd53b75` |
| `app/agent/nodes/execute_sql.py` | `5ba0e4c40842c783fa67c72aa3601759c133889b7f7914f09172faa5a39a9f62` |
| `app/agent/nodes/behavior_router.py` | `2ce5ac6bdaa88f2dd8297000285cf486d47f9ca707ec2be0a0d7c6bc7d57f65d` |
| `app/agent/state.py` | `193d26605eda9c508c30bb1945989100943b839cf0f25f0d4b2cc9645514fb9a` |
| `prompts/behavior_router.prompt` | `43c88063763e1afc087247cbd648ed4a0275a3a2780300dc7c1286c82fc2a687` |
| `prompts/generate_sql.prompt` | `56f4c198fcc93a43092e2a881ed2a3494e6e332c8c2cc1a17273c059fcf8062a` |
| `conf/app_config.yaml` | `49e186d9f817a01eac830addbb91b605943e84dfdd5acc6525eb88d12677ee7b` |

> `graph.py`、`sql_output_guard.py` 的 sha 相对 D0R2 变化，来自 **D0R3-1**（本轮未再改动）；其余 6 个文件与 D0R2 完全一致。

**未进入 D**：未写 D 部署提示词、未部署、未动 session/checkpointer；未运行任何 holdout。
