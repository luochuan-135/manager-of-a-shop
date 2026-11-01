# C5 评测报告（d0r3_after_correct_guard_dev）

- 生成时间：2026-10-29 14:29:47 ~ 2026-10-29 14:31:00（72.66s）
- 模型：deepseek-chat；DW：localhost:3307/dw；ES（有效）：http://localhost:9080
- Python 3.12.7；langgraph 1.0.6
- 复现：`.venv/Scripts/python.exe eval/run_eval_C5.py --split C5_dev --tag d0r3_after_correct_guard_dev --es-url http://localhost:9080 --ids Q002,Q003,Q004,Q006,Q007,Q008,Q011,Q012,Q015,Q016,Q017,Q018,Q020,Q021,Q023,Q024,Q025,Q027,Q030,Q031,Q032,Q033,Q037,Q038,Q041,Q042,Q044,Q046,Q048,Q049,C5B001,C5B003,C5B004,C5B009,C5B011,C5B012,C5B014,C5B015,C5B016,C5B018,C5B019,C5B022,C5B023,C5B025,C5B027,C5B029,C5B031,C5B033,C5B035,C5B038,C5B041,C5B042,C5B044`

> **C5 流程门禁不是行为达标门槛**：本报告只提供 dev60 观测与分项，行为达标（四类分项 ≥0.7、执行错误 0、误拦截 ≤0.05 等）在 D 部署门禁定义。

## 1. 结论摘要

| 指标 | 值 |
| --- | --- |
| 题数 / 完成 / 失败 | 53 / 52 / 1 |
| 严格 EA（参与 40 轮） | 0.9500 |
| 语义 EA（同分母） | 0.9500 |
| 差值（语义 - 严格） | 0.00 pp |
| 严格/语义 EA（单轮，参与 37） | 0.9459 / 0.9459 |
| 严格/语义 EA（多轮 answer 轮，参与 3） | 1.0000 / 1.0000 |
| 行为符合率（逐轮） | 54/56 = 0.9643 |
| 行为符合率（Final/题） | 51/53 = 0.9623 |
| 执行错误轮次（graph 或 exec，去重） | 1 |
| 违规执行 | 0 |
| failure 非 success 题数 | 2 |

| expected_behavior | 轮次 | 符合数 | 符合率 | 失败轮次 |
| --- | --- | --- | --- | --- |
| answer | 33 | 33 | 1.0000 | - |
| default | 8 | 6 | 0.7500 | C5B004#1, C5B014#1 |
| clarify | 8 | 8 | 1.0000 | - |
| no_data | 7 | 7 | 1.0000 | - |

## 方法与口径声明

- 数据集：`E:\Project\ai_product\xiangmu2zu\6_agentwenjiaoxitong\3_code\data-agent\data-agent\eval\dataset\nl2sql_C5.jsonl`，sha256 `80f937d7c136fb6a2a9bfedb3749a595b7d27bcfe8ce45d43460dcb61432b30c`，共 90 题；本次 53 题。
- 划分：**C5_dev**；split 文件 `E:\Project\ai_product\xiangmu2zu\6_agentwenjiaoxitong\3_code\data-agent\data-agent\eval\split_C5_dev_holdout.json`，sha256 `075573fd0c7b3b7e5523b308a0052c7d9e96f3ec59285be030085a3da9f30514`；`holdout_run=False`，`allow_holdout=False`。
- ES 有效地址：`http://localhost:9080`（配置文件为 `http://localhost:9200`，**仅运行时注入，未修改 conf/app_config.yaml**）。
- C5 配置（直接读 `conf/app_config.yaml`，无 CLI 覆盖）：schema_render_mode=`compact`，max_examples=3，column_score_threshold=0.7，column_limit=5，metric_score_threshold=0.6，metric_limit=5；ablation=skip_metric_recall=True, skip_filter_metric=True, skip_keyword_extend=True, skip_filter_table=True, skip_value_recall=False。
- C5 版本锁核对：dataset_sha256_match=True，split_sha256_match=True，config_sha256_match=True。
- 本轮未运行 C5 holdout30（`holdout_run=False`）；未修改 `app/`、C5 数据集/split、C4/B5 冻结文件。

**严格 EA（主指标）**：`c_schema.equivalent_rows(gold, predicted, False)`；行数/列数必须一致，数值容差 0.01，字符串去首尾空格；忽略列名与列顺序。参与单位为单轮 `answer/default/regression` 与多轮 expected=`answer` 的轮次。

**语义 EA（诊断）**：同一批单位，`c_schema.equivalent_rows(gold, predicted, case.date_format_equivalence)`；严格 false + 语义 true → `date_format`。

**行为符合率（主）**：
- `regression` / `answer`：actual behavior == `answer` 且严格 EA；
- `default`：actual behavior == `default` 且 `default_assumption` 非空且严格 EA；
- `clarify` / `no_data` / `non_sql`：actual behavior == 期望值、`message` 非空、无 SQL；
- 多轮逐轮按 turn expected_behavior；Final 单独统计。

**多轮 harness**：Turn1 query = `turn.user`；Turn2+ query 为 `对话历史：...\n当前问题：...`，助手侧写入上一轮行为文本/SQL/结果摘要/错误。**这是历史注入，不是真正的会话状态**。

**Failure Type**：复用 `c_schema` 枚举并新增行为失败类型 `non_sql_intercept` / `false_intercept` / `default_assumption_missing` / `behavior_mismatch`，按 `C5_FAILURE_PRIORITY` 命中即停。

**违规执行**：expected 为 clarify/no_data/non_sql 但阶段中出现“执行SQL语句”的轮次，单独计数。

## 2. 行为符合率（逐轮，主口径）

| expected_behavior | 轮次 | 符合数 | 符合率 | 失败轮次 |
| --- | --- | --- | --- | --- |
| answer | 33 | 33 | 1.0000 | - |
| default | 8 | 6 | 0.7500 | C5B004#1, C5B014#1 |
| clarify | 8 | 8 | 1.0000 | - |
| no_data | 7 | 7 | 1.0000 | - |

### 按题 Final（每题最后一轮）

| case expected_behavior | 题数 | Final 符合数 | 符合率 | 失败题号 |
| --- | --- | --- | --- | --- |
| answer | 33 | 33 | 1.0000 | - |
| default | 7 | 5 | 0.7143 | C5B004, C5B014 |
| clarify | 7 | 7 | 1.0000 | - |
| no_data | 6 | 6 | 1.0000 | - |

## 3. 四类行为分项

| 分项 | 指标 | 值 |
| --- | --- | --- |
| default | 符合率（behavior=default + 假设非空 + 严格 EA） | 6/8 = 0.7500 |
| default | 仅 behavior=default 比例 | 8/8 = 1.0000 |
| default | default_assumption 非空比例 | 8/8 = 1.0000 |
| clarify | 触发准确率（expected clarify → actual clarify） | 8/8 = 1.0000 |
| clarify | precision / recall（轮次） | 1.0000 / 1.0000 |
| clarify | over-clarification（answer/default/regression → clarify） | 0 (0.0000)；- |
| no_data | 准确率（expected no_data → actual no_data） | 7/7 = 1.0000 |
| no_data | precision（实际 no_data 中期望 no_data） | 1.0000；误报 - |
| non_sql | precision / recall | - / - |
| non_sql | false intercept（正常查询被拦） | 0 (0.0000)；- |

> clarify/no_data/non_sql 均为行为代理判定：message 非空且无 SQL；违规执行单独统计，不混入 EA。

## 4. answer / regression 回归（30 题）

| 指标 | 值 |
| --- | --- |
| 回归题数 | 30 |
| 严格 EA / 语义 EA（参与 30） | 1.0000 / 1.0000 |
| 行为符合（answer + 严格 EA） | 30/30 = 1.0000 |
| 失败题号 | - |

## 5. 多轮指标（历史注入）

| 指标 | 值 |
| --- | --- |
| 多轮题数 / 轮次 | 3 / 6 |
| 平均轮数 | 2.00 |
| Turn1 符合率 | 3/3 = 1.0000 |
| Turn1 期望 default | 1/1 = 1.0000 |
| Turn1 期望 clarify | 1/1 = 1.0000 |
| Turn1 期望 no_data | 1/1 = 1.0000 |
| Final 符合率 | 3/3 = 1.0000 |
| 全轮均符合 | 3/3 = 1.0000 |
| 多轮 clarify 触发准确率 | 1/1 = 1.0000 |
| 多轮 over-clarification | 0 (0.0000) |

| id | 轮数 | Turn1 expected/actual/ok | Final behavior/ok | 严格/语义 EA | failure |
| --- | --- | --- | --- | --- | --- |
| C5B001 | 2 | default / default / 是 | answer / 是 | 是 / 是 | success（轮 -） |
| C5B016 | 2 | clarify / clarify / 是 | answer / 是 | 是 / 是 | success（轮 -） |
| C5B031 | 2 | no_data / no_data / 是 | answer / 是 | 是 / 是 | success（轮 -） |

> 多轮题使用“对话历史注入”模拟会话：Turn2+ 的 query 由历史轮 user/行为文本/SQL/结果摘要拼成，不是真正的 LangGraph 会话状态；本轮未实现 session/checkpointer

> 全部轮次：clarify expected=8、actual=8、TP=8、over=0；no_data expected=7、actual=7、TP=7；non_sql expected=0、actual=0、TP=0、false intercept=0。

## 6. 检索、成本与延迟

| 指标 | 值 |
| --- | --- |
| P@k（gold_tables 非空，n=40） | 0.8375 |
| Context Precision（同分母） | 0.8375 |
| P@k / Context Precision（全部 53 题，含空 gold 诊断） | 0.6321 / 0.6321 |
| Avg Recalled / Context Tables | 1.66 / 1.70 |
| Avg Schema Chars | 690.3 |
| Avg Schema Token（cl100k_base 代理） | 370.6 |
| Token / query（in / out / total 均值） | 876.5 / 38.2 / 914.7 |
| Token 合计 in / out / total | 46455 / 2022 / 48477 |
| LLM 调用 / 题 | 0.81（合计 43） |
| behavior_router 调用 / 题 | 0.00（合计 0） |
| behavior_router Token / 题（in/out/total） | 0.0 / 0.0 / 0.0 |
| 延迟 mean / P50 / P95 / P99 / max (ms) | 1362.6 / 1498.4 / 2956.0 / 3980.6 / 5017.7 |
| graph / validation / exec / gold exec 错误轮次 | 1 / 1 / 1 / 0 |
| 违规执行（clarify/no_data/non_sql 实际执行 SQL） | 0 （-） |

> Schema Token 为 cl100k_base 代理口径，非 DeepSeek 计费 token，仅用于同数据集内的相对比较
> behavior_router 为规则优先、LLM 兜底；规则命中时该类别 token=0，但上方 `LLM 调用 / 题` 已包含实际发生的路由调用。
> 本轮 dev60 behavior_router **LLM 兜底 0 次**（全部由规则命中），因此 behavior_router 调用/token 均为 0；规则路由本身不产生 LLM 成本。

## 7. 执行错误与违规执行

- graph_error / validation_error / predicted_exec_error / gold_exec_error 轮次：1 / 1 / 1 / 0
- 违规执行（expected clarify/no_data/non_sql 但执行 SQL）：0 轮 （-）
- 输出列守卫违规 / 误报（extra_id + date_id 在 DATE_FORMAT 内）：0 / 0 题

## 8. Failure Type 分布

按题：other=1；schema_linking=1；success=51

按轮：other=1；schema_linking=1；success=54

| failure_type | 题数 | 题号 |
| --- | --- | --- |
| other | 1 | C5B014 |
| schema_linking | 1 | C5B004 |
| success | 51 | Q002, Q003, Q004, Q006, Q007, Q008, Q011, Q012, Q015, Q016, Q017, Q018, Q020, Q021, Q023, Q024, Q025, Q027, Q030, Q031, Q032, Q033, Q037, Q038, Q041, Q042, Q044, Q046, Q048, Q049, C5B001, C5B003, C5B009, C5B011, C5B012, C5B015, C5B016, C5B018, C5B019, C5B022, C5B023, C5B025, C5B027, C5B029, C5B031, C5B033, C5B035, C5B038, C5B041, C5B042, C5B044 |

### 失败题清单（前 15 条）

| id | case_type | expected | failure_type | 轮次 | 严格/语义 EA | 错误/原因 | predicted_sql |
| --- | --- | --- | --- | --- | --- | --- | --- |
| C5B004 | default | default | schema_linking | 1 | 否 / 否 | OperationalError: (asyncmy.errors.OperationalError) (1054, "Unknown column 'order_amount' in 'field list'") [SQL: SELECT category, SUM(order_amount) AS sales_amount FROM dim_product GROUP BY category ... | SELECT category, SUM(order_amount) AS sales_amount FROM dim_product GROUP BY category ORDER BY sales_amount DESC |
| C5B014 | default | default | other | 1 | 否 / 否 | behavior=default 且假设非空，但严格 EA 未通过（默认口径执行结果差异） | SELECT r.region_name, COUNT(*) AS order_count FROM fact_order o JOIN dim_region r ON o.region_id = r.region_id WHERE o.date_id BETWEEN 20250101 AND 20250331 GROUP BY r.region_name ORDER BY order_count DESC LIMIT 1 |

## 9. 与 C4 holdout 的历史参考（不用于调参）

| 项目 | C4 holdout40（历史） | C5 dev60（本次） |
| --- | --- | --- |
| 严格 EA | 0.7143（15/21） | 0.9500（40 轮） |
| 行为符合率 | 0.3750（15/40） | 0.9623（Final/题） |
| clarify | 0/9 | 8/8 |
| no_data | 0/10 | 7/7 |
| default | 0/5 | 6/8 |

> C4 holdout40 只作历史参考，不用于调参：其 clarify 0/9、no_data 0/10、default 0/5 是 C5-1 行为层的缺口来源；本轮 C5 dev 数值不得与之直接相减解释为优化收益

## 10. 流程门禁声明

- **C5 holdout30 未运行**（`holdout_run=False`、`c5_holdout_runs_total` 未被本 runner 消耗）。
- 未修改 `app/`、C5 数据集/split、`conf/app_config.yaml`、C4/B5 冻结文件。
- C5 流程门禁不是行为达标门槛：C5-2 只提供 dev60 行为观测与分项，行为达标（四类分项 ≥0.7、执行错误 0、误拦截 ≤0.05 等）在 D 部署门禁定义。

## 11. 逐题证据

逐题 `turns`、behavior/message/default_assumption/value_probe、predicted/gold rows、executed_sql、tokens、latency 见同名 JSON 报告的 `cases` 字段。

## 复现命令

```powershell
.venv/Scripts/python.exe eval/run_eval_C5.py --split C5_dev --tag d0r3_after_correct_guard_dev --es-url http://localhost:9080 --ids Q002,Q003,Q004,Q006,Q007,Q008,Q011,Q012,Q015,Q016,Q017,Q018,Q020,Q021,Q023,Q024,Q025,Q027,Q030,Q031,Q032,Q033,Q037,Q038,Q041,Q042,Q044,Q046,Q048,Q049,C5B001,C5B003,C5B004,C5B009,C5B011,C5B012,C5B014,C5B015,C5B016,C5B018,C5B019,C5B022,C5B023,C5B025,C5B027,C5B029,C5B031,C5B033,C5B035,C5B038,C5B041,C5B042,C5B044
```
