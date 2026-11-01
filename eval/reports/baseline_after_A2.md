# NL2SQL 离线评测报告（baseline_after_A2）

- 生成时间：2026-10-28 18:10:32 ~ 2026-10-28 18:14:35
- 数据集：`E:\Project\ai_product\xiangmu2zu\6_agentwenjiaoxitong\3_code\data-agent\data-agent\eval\dataset\nl2sql_dev_50.jsonl`（sha256 `6118835cefe4b962...`，共 50 题，本次 30 题）
- 划分：**split=dev30**；划分文件 `E:\Project\ai_product\xiangmu2zu\6_agentwenjiaoxitong\3_code\data-agent\data-agent\eval\split_dev30_holdout20.json`（sha256 `c04d47f4e06a594c...`）；数据集 sha256 `6118835cefe4b962...`
- 历史参考：阶段 A 旧基线 EA=0.94（50 题，旧数据集哈希 2666c09c...），仅历史参考，不可与 dev30 直接相减
- 模型：deepseek-chat；数据库：localhost:3307/dw
- 轮次：2；单题超时：180.0s；Python 3.12.7；langgraph 1.0.6

## 1. 汇总

| 指标 | 值 |
| --- | --- |
| 总题数 | 30 |
| 完成数 | 30 |
| 失败数 | 0 |
| EA（执行准确率） | 0.9667（参与 30 题） |
| Precision@k（recalled） | 0.6056 |
| Context Table Precision | 0.9667 |
| Table Recall（均值） | 1.0000 |
| Full Recall | 1.0000 |
| Context Table Recall（诊断） | 1.0000 |
| Context Full Recall（诊断） | 1.0000 |
| Avg Recalled Tables | 3.30 |
| Avg Context Tables | 1.93 |
| Avg Schema Chars | 1132.3 |
| Avg Schema Token（cl100k_base 代理） | 505.2 |
| Avg Context Columns | 4.4 |
| SQL 校验错误率 | 0.0000（0 题） |
| 预测执行错误率 | 0.0000（0 题） |
| gold 执行错误数 | 0 |
| 延迟 mean / P50 / P95 / P99 / max (ms) | 4058.1 / 4022.5 / 5207.4 / 5430.4 / 5514.7 |
| Token 均值 in / out / total | 4526.5 / 136.5 / 4663.0 |
| Token 合计 in / out / total | 135796 / 4095 / 139891 |
| LLM 调用均值 | 6.00 |
| generate_sql 调用均值 | 1.00 |
| generate_sql Token 均值 in / out / total | 775.0 / 46.7 / 821.7 |
| failure_type 分布 | group_granularity=1；success=29 |

> Table Recall / Full Recall 已饱和（dev30 回归项），仅用于回归，不作优化目标
> Schema Token 为 cl100k_base 代理口径，非 DeepSeek 计费 token，仅用于同数据集内的相对比较

## 2. 分 category

| category | count | EA | Precision@k | Context Precision | Table Recall | Full Recall |
| --- | --- | --- | --- | --- | --- | --- |
| aggregation | 6 | 1.0000 | 0.6944 | 1.0000 | 1.0000 | 1.0000 |
| multi_join | 6 | 1.0000 | 0.7000 | 0.9167 | 1.0000 | 1.0000 |
| nested_subquery | 4 | 1.0000 | 0.6667 | 1.0000 | 1.0000 | 1.0000 |
| single_table | 6 | 1.0000 | 0.3389 | 1.0000 | 1.0000 | 1.0000 |
| sorting | 4 | 0.7500 | 0.6417 | 1.0000 | 1.0000 | 1.0000 |
| time_filter | 4 | 1.0000 | 0.6333 | 0.8750 | 1.0000 | 1.0000 |

## 3. 失败类型分布

| failure_type | 题数 | 题号 |
| --- | --- | --- |
| group_granularity | 1 | Q032 |
| success | 29 | Q002, Q003, Q004, Q006, Q007, Q008, Q011, Q012, Q015, Q016, Q017, Q018, Q020, Q021, Q023, Q024, Q025, Q027, Q030, Q031, Q033, Q037, Q038, Q041, Q042, Q044, Q046, Q048, Q049 |

## 4. 失败题清单（前 15 条）

| id | category | failure_type | 列数 pred/gold | 召回表 | 问题 | 错误 | predicted_sql |
| --- | --- | --- | --- | --- | --- | --- | --- |
| Q032 | sorting | group_granularity | 2/2 | ['fact_order', 'dim_product', 'dim_customer', 'dim_region'] | 订单数最少的 3 个大区是哪些？订单数相同时按大区名称升序。 | 结果与 gold 不一致（EA=0） | SELECT r.region_name, COUNT(o.order_id) AS order_count FROM dim_region r LEFT JOIN fact_order o ON r.region_id = o.region_id GROUP BY r.region_id, r.region_name ORDER BY order_count ASC, r.region_name ASC LIMIT 3; |

## 5. Token 分项（按调用类别）

| 调用类别 | 调用数均值 | input 均值 | output 均值 | total 均值 |
| --- | --- | --- | --- | --- |
| correct_sql | 0.00 | 0.0 | 0.0 | 0.0 |
| filter_metric_info | 1.00 | 581.8 | 1.7 | 583.5 |
| filter_table_info | 1.00 | 1783.6 | 26.7 | 1810.3 |
| generate_sql | 1.00 | 775.0 | 46.7 | 821.7 |
| keyword_extend | 2.00 | 916.4 | 46.7 | 963.1 |
| other | 1.00 | 469.7 | 14.6 | 484.3 |

> 说明：调用类别按 prompt 特征识别（generate_sql / filter_table_info / filter_metric_info / correct_sql / keyword_extend / other），同一调用按 run_id 去重。

## 6. 阶段耗时（单位 ms）

| 阶段 | 出现次数 | mean | P95 |
| --- | --- | --- | --- |
| 抽取关键词 | 30 | 802.7 | 1186.1 |
| 召回字段信息（并行） | 30 | 0.0 | 0.0 |
| 召回指标信息（并行） | 30 | 0.0 | 0.0 |
| 召回字段值（并行） | 30 | 1690.8 | 2427.5 |
| 合并召回信息 | 30 | 11.9 | 16.5 |
| 筛选指标信息（并行） | 30 | 0.1 | 0.6 |
| 筛选表信息（并行） | 30 | 740.3 | 966.0 |
| 添加上下文信息 | 30 | 3.3 | 3.5 |
| 生成SQL | 30 | 786.0 | 997.9 |
| 验证SQL语句 | 30 | 3.7 | 4.8 |
| 执行SQL语句 | 30 | 1.8 | 2.1 |

> 说明：custom chunk 的 `{"stage": label}` 视为节点开始时刻，相邻 stage 的时间差为上一阶段的观测耗时，最后一阶段到结束为自身耗时。
> 三路召回（召回字段信息 / 召回字段值 / 召回指标信息）与两路筛选（筛选表信息 / 筛选指标信息）为并行分支，其阶段耗时按实际到达顺序观测，为观测值而非独占耗时。

## 7. 两轮对比

| 指标 | 差值 |
| --- | --- |
| EA | 0.00 pp |
| Precision@k | 2.77 pp |
| Context Table Precision | 0.00 pp |
| Full Recall | 0.00 pp |
| Schema Token | 0.00 % |
| P95 延迟 | -152.9 ms |

变化题号（EA 或 retrieved_tables 变化）：2 题

| id | EA（第1轮 → 第2轮） | failure_type（第1轮 → 第2轮） | retrieved_tables（第1轮 → 第2轮） |
| --- | --- | --- | --- |
| Q006 | 是 → 是 | success → success | ['dim_product', 'fact_order'] → ['dim_product'] |
| Q020 | 是 → 是 | success → success | ['fact_order', 'dim_date', 'dim_product'] → ['dim_product', 'fact_order'] |

## 复现命令

```powershell
.venv/Scripts/python.exe eval/run_eval.py --tag baseline_after_A2 --split dev30 --rounds 2
```
