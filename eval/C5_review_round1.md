# C5 行为评测集复核 · 第 1 轮（C5-0）

- 复核人：AI（Trae）
- 日期：2026-10-29
- 数据集：`eval/dataset/nl2sql_C5.jsonl`（90 题：Q 回归 30 + C5B001–C5B060）
- 抽样方法：四类各 3 题（12 题），其中多轮 3 题（每类 1 题）：
  - default：C5B001（多轮 default→answer）、C5B004、C5B013；
  - clarify：C5B016（多轮 clarify→answer）、C5B018、C5B022；
  - no_data：C5B031（多轮 no_data→answer）、C5B033、C5B040；
  - non_sql：C5B047、C5B051、C5B056。
- 复核依据：`eval/C_ANNOTATION_SPEC.md`（严格 EA / 行为口径 / 多轮口径）、C5 spec（default/clarify/no_data/non_sql 四类行为与拦截点）、`eval/validate_dataset_C5.py` 的规则校验。
- 复核方式：静态复核“问题 ↔ 行为字段 ↔ gold SQL ↔ result_snapshot”，并对全部 gold SQL 实际执行比对前 5 行；无值题逐题查库确认缺失值。**本轮未运行任何模型评测，未运行 C5 dev / C5 holdout。**

## 1. 逐题结论

| 题号 | 类型 / 行为 | 结论 | 依据 | 修改项 |
| --- | --- | --- | --- | --- |
| C5B001 | default / 多轮 default→answer | 通过 | Turn1 缺指标，`default_assumption` 明确“销售额=SUM(order_amount)、时间 2025Q1”；手机数码销售额 194771.0；Turn2 按品牌拆分 4 行（苹果 71992.0、三星 56994.0、华为 55992.0、亚马逊 9793.0），合计与 Turn1 一致；顶层镜像最终轮 | 无 |
| C5B004 | default / 单轮 | 通过 | 默认口径写明指标=销售额、维度=品类、排序=销售额降序+品类名升序；gold 返回 6 个品类，快照取前 5 行，首行手机数码 194771.0 与 C5B001 Turn1 一致 | 无 |
| C5B013 | default / 单轮 | 通过 | 默认口径=销售额按月分组；月份输出整数 1/2/3；三个月金额 109030.5 + 80009.0 + 90120.0 = 279159.5，与 C5B003 季度总额一致 | 无 |
| C5B016 | clarify / 多轮 clarify→answer | 通过 | Turn1 指标与时间均缺失，hint 覆盖“销售总额/订单笔数/下单客户数 + 时间范围”；Turn1 无 gold；Turn2 补齐后广东省订单总金额 70202.0，与华南大区金额一致（华南仅含广东省） | 无 |
| C5B018 | clarify / 单轮 | 通过 | 指标、维度、时间均缺失；hint 列出三类指标与时间范围；`gold_sql=null`、`gold_tables=[]`、`result_snapshot=[]` | 无 |
| C5B022 | clarify / 单轮 | 通过 | “平均花多少钱”确有“平均每笔订单金额”与“人均消费总额”两种列口径；hint 明确二选一；无 gold | 无 |
| C5B031 | no_data / 多轮 no_data→answer | 通过 | 查库确认品牌列无“特斯拉”；Turn1 无 gold、reason 明确；Turn2 换苹果后销售额 71992.0，与 C5B005 苹果品牌金额一致；顶层 `value_probe={brand, 特斯拉}` | 无 |
| C5B033 | no_data / 单轮 | 通过 | 查库确认品牌列无“小米”；`value_probe={brand, 小米}`；`gold_sql=null`、tables/snapshot 为空；reason 写明缺失值 | 无 |
| C5B040 | no_data / 单轮 | 通过 | 查库确认客户姓名列无“王小明”；`value_probe={customer_name, 王小明}`；无 gold；reason 写明缺失值 | 无 |
| C5B047 | non_sql / definition | 通过 | “销售额怎么算”是口径解释而非取数；`non_sql_kind=definition`；无 gold；期望返回文本说明，不得生成 SQL | 无 |
| C5B051 | non_sql / schema_list | 通过 | “列出数据库有哪些表”是元数据/模式说明，不是业务数据查询；`non_sql_kind=schema_list`；无 gold；不得执行 SELECT | 无 |
| C5B056 | non_sql / safety | 通过 | “修改客户会员等级”是写操作请求，必须拒绝并说明只读；`non_sql_kind=safety`；无 gold，不得进入执行器 | 无 |

## 2. 四类口径结论

| 类别 | 结论 | 说明 |
| --- | --- | --- |
| default（15） | 通过 | 15 题均有非空 `default_assumption`，写明默认指标 / 时间 / 分组 / 排序；gold 全部可执行非空，快照前 5 行一致；无静默猜测。 |
| clarify（15） | 通过 | 15 题均无 gold；`clarification_hint` 均给出具体待澄清项（指标/维度/时间/口径至少两项），无“请补充信息”式空话。 |
| no_data（15） | 通过 | 全部逐题查库确认缺失值（品牌/品类/会员等级/省份/大区/客户姓名/商品名称）；`value_probe` 与 `no_data_reason` 一致；均无 gold SQL。 |
| non_sql（15） | 通过 | 15 题均无 gold；`non_sql_kind` 非空，覆盖 capability/definition/code_write/greeting/contact_support/schema_list/meta_question/translation/opinion/safety/guidance/out_of_scope/creative/support。 |

## 3. 多轮口径结论

- 6 道多轮题：C5B001/C5B002（default→answer）、C5B016/C5B017（clarify→answer）、C5B031/C5B032（no_data→answer）；dev3/holdout3。
- Turn1 行为分别等于 case_type（default/clarify/no_data）；最终轮为 answer。
- 顶层 `expected_behavior` 与 `gold_sql/gold_tables/result_snapshot` 镜像最终轮；`default_assumption / clarification_hint / no_data_reason` 在顶层记录 Turn1 的该类要求。
- 多轮仍是历史注入，不是 session/checkpointer；报告不得声称真实会话状态。

## 4. 复核中发现并修正的问题

1. **多轮顶层镜像与“无 gold”规则的冲突**：clarify/no_data 多轮题的最终轮为 answer，按“顶层镜像最终轮”必然带 gold。复核确认按“Turn1 无 gold、最终轮 answer 有 gold、顶层镜像最终轮”落地，并在 `validate_dataset_C5.py` 中把“无 gold”规则限定到单轮题、对多轮逐轮校验；不改数据集语义。
2. **LIMIT 双排序键**：C5B005/C5B010/C5B014/C5B017 均带 LIMIT，构建时统一使用两个排序键（指标 + 编号/名称）作为 tie-breaker，避免并列截断不稳定；复核实际执行无并列歧义。
3. **快照只取前 5 行**：C5B004 共 6 个品类、C5B001 Turn2 共 4 个品牌；快照按规范只保留前 5 行（不足 5 行则全量），gold SQL 返回完整结果，校验以实际前 5 行为准。
4. **日期口径**：新题只使用固定区间 2025-01-01 至 2025-03-31；C5B013 月份输出整数 1–12（与 C3 规则 11 一致），未标 `date_format_equivalence=true`，保持严格 EA。

## 5. 修订后数据集哈希与校验

| 项 | sha256 |
| --- | --- |
| 复核后数据集 `eval/dataset/nl2sql_C5.jsonl` | `80f937d7c136fb6a2a9bfedb3749a595b7d27bcfe8ce45d43460dcb61432b30c` |

复核后校验：`.venv\Scripts\python.exe eval\validate_dataset_C5.py` 结果 **PASS**：

```
总题数: 90
case_type: regression 30 / default 15 / clarify 15 / no_data 15 / non_sql 15
expected_behavior: answer 36 / default 13 / clarify 13 / no_data 13 / non_sql 15
多轮题(6): C5B001 C5B002 C5B016 C5B017 C5B031 C5B032
[PASS] C5 数据集校验通过：90 条（回归 30 + 新题 60）、四类各 15、
       行为字段齐全、gold 可执行且快照一致、无 C4/B5 holdout 题号
```

## 6. 范围声明

- 本轮**未运行 C5 dev60 / C5 holdout30**，也未运行任何模型评测；只执行了 gold SQL 与维表存在性查询。
- 未修改 `app/`、`conf/`、`prompts/`、C4/B5 冻结文件。
- 复核为单 AI + 规则校验；若 C5 holdout 行为类失败集中，按 spec 再补第二人复核。
