# T13 口径冲突 clarify dev 报告

- 数据集：`eval/dataset/conflict_clarify_dev.jsonl`；L14 污染门禁：True（hits=0）；holdout_run=false
- 行为：8/8=1.0；clarify 召回：6/6=1.0；control 过澄清：0/2

| 题号 | 问题 | 期望 | 实际 | 冲突 ID | 行为OK |
| --- | --- | --- | --- | --- | --- |
| CF_D001 | 2025 年第一季度销售额和收入分别是多少？ | clarify | clarify | CONFLICT-001 | True |
| CF_D002 | 按 revenue 口径统计 2025 年第一季度销售额 | clarify | clarify | CONFLICT-001 | True |
| CF_D003 | 2025 年第一季度实收销售额是多少？ | clarify | clarify | CONFLICT-001 | True |
| CF_D004 | 2025 年第一季度扣除退款后的净销售额是多少？ | clarify | clarify | CONFLICT-002 | True |
| CF_D005 | 2025 年第一季度退款金额和退款率是多少？ | clarify | clarify | CONFLICT-002 | True |
| CF_D006 | 2025 年已删除订单的销售额是多少？ | clarify | clarify | CONFLICT-003 | True |
| CF_D007 | 2025 年 2 月各品类销售额是多少？ | answer | answer | None | True |
| CF_D008 | 2025 年 2 月各品类订单笔数是多少？ | answer | answer | None | True |
