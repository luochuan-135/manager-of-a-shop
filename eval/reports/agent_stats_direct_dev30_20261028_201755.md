# Agent 效率画像（b3_direct）

- 源报告：`eval\reports\direct_dev30_20261028_201755.json`
- split=dev30；轮次=1；题目=30；EA=1.0000
- 每题 LLM 调用均值：1.00；每题 Token in/out/total 均值：1669.7 / 45.1 / 1714.8

> Token 为模型返回的 usage 口径（非 cl100k 代理）；占比分母为该报告全部调用类别 token 合计。

## 1. 每类调用（每题均值 + 占比）

| 调用类别 | 调用/题 | input/题 | output/题 | total/题 | 合计 token | token 占比 |
| --- | --- | --- | --- | --- | --- | --- |
| generate_sql | 1.00 | 1669.7 | 45.1 | 1714.8 | 51443 | 100.0% |
| correct_sql | 0.00 | 0.0 | 0.0 | 0.0 | 0 | 0.0% |
| filter_metric_info | 0.00 | 0.0 | 0.0 | 0.0 | 0 | 0.0% |
| filter_table_info | 0.00 | 0.0 | 0.0 | 0.0 | 0 | 0.0% |
| keyword_extend | 0.00 | 0.0 | 0.0 | 0.0 | 0 | 0.0% |
| other | 0.00 | 0.0 | 0.0 | 0.0 | 0 | 0.0% |
| repair_sql_columns | 0.00 | 0.0 | 0.0 | 0.0 | 0 | 0.0% |

## 2. generate_sql 单列

| 调用/题 | input/题 | output/题 | total/题 | 合计 token | token 占比 |
| --- | --- | --- | --- | --- | --- |
| 1.00 | 1669.7 | 45.1 | 1714.8 | 51443 | 100.0% |

## 3. Token Top2 环节

1. **generate_sql**：51443 tokens，占 100.0%，每题 1714.8 tokens / 1.00 次调用
2. **correct_sql**：0 tokens，占 0.0%，每题 0.0 tokens / 0.00 次调用

## 4. 阶段耗时（观测值，ms）

-（该报告无 stage_summary）

## 5. 口径说明

- `keyword_extend`：按 prompt 命中「关键词」特征，实测覆盖 取值扩展 + 指标扩展 两类
- `other`：未命中任何特征的调用；B2/B3 实测为 列关键词扩展（extend_keywords_for_column_recall.prompt 无「关键词」字样）
- 类别由 prompt 文本特征识别（非节点名），同一 run_id 去重；`correct_sql` / `repair_sql_columns` 未触发时计 0。
