# L16 外部指标口径证据 · 人工复核待办清单

- 生成时间：2026-12-16
- 证据文件：`eval/crawlers/evidence/external_metric_evidence/external_metric_evidence.json`
- 冲突文件：`eval/crawlers/evidence/external_metric_evidence/conflicts.json`
- 当前状态：`human_review_status = pending_human_review`（12 项待复核）
- 复核责任人：数据产品组 owner（待指定）
- 复核截止：待定
- 复核原则：只签“确认/驳回/补源”，不得直接改自动对齐结论；所有裁决写入 `review_log.jsonl`（复核时创建）

> 本清单为自动对齐草稿的待办记录，尚未有人工签署；不得对外宣称已完成人工复核。

## 一、aligned 5 项（确认即可，风险低）
| 编号 | 内部指标 | 外部对齐 | 复核动作 | 签字 |
|---|---|---|---|---|
| R-01 | GMV | aligned（gross_merchandise_value） | 确认口径一致（GMV=SUM(order_amount) 口径；注意外部含 soft-deleted 范围差异 CONFLICT-003） | □ |
| R-02 | AOV | aligned（average_order_value） | 确认口径一致（客单价=GMV/订单数） | □ |
| R-03 | 订单笔数 | aligned（orders/order_count） | 确认口径一致（COUNT(DISTINCT order_id)） | □ |
| R-04 | 销量 | aligned（items_sold） | 确认口径一致（SUM(order_quantity)） | □ |
| R-05 | 客户数 | aligned（purchasers） | 确认口径一致（COUNT(DISTINCT customer_id)） | □ |

## 二、conflict 1 项（必须裁决，高风险）
| 编号 | 冲突 | 级别 | 需裁决 | 签字 |
|---|---|---|---|---|
| C-01 | CONFLICT-001 销售额 vs revenue 定义不一致 | high | 选“采纳内部口径 / 采纳外部口径 / 双口径并存并 clarify / 驳回外部证据”四选一，写明理由 | □ |

## 三、blocked 6 项（决定是否补源，不编造）
| 编号 | 内部指标 | blocked 原因 | 需裁决 | 签字 |
|---|---|---|---|---|
| B-01 | 复购客户数 | 公开 MIT 仓库未定义复购/重复购买客户指标 | 补源 / 维持 blocked / 驳回 | □ |
| B-02 | 每单平均件数 | 外部仓库有 items_sold 与 orders 但未定义该指标 | 同上 | □ |
| B-03 | 人均消费额 | 外部仅有 average_order_value（每订单均值），无每客户消费额 | 同上 | □ |
| B-04 | 最高单笔订单金额 | 外部语义模型未定义 max order amount | 同上 | □ |
| B-05 | 最低单笔订单金额 | 外部语义模型未定义 min order amount | 同上 | □ |
| B-06 | 会员消费金额 | 外部仓库无会员等级维度/会员消费指标 | 同上 | □ |

## 四、冲突明细 3 条（逐条裁决）
| 编号 | 冲突内容 | 级别 | 裁决 | 签字 |
|---|---|---|---|---|
| CONFLICT-001 | 销售额 vs revenue 定义（全量订单金额 vs 已支付订单收入） | high | □采纳内部 □采纳外部 □双口径 □驳回 | □ |
| CONFLICT-002 | 退款口径缺失（外部有 refunded_amount/refund_rate，内部 DW 无退款字段） | medium | □补定义 □维持缺失 □驳回 | □ |
| CONFLICT-003 | 软删除范围差异（外部声明含 soft-deleted orders，内部 DW 无软删除字段） | low | □对齐 □记录差异 □驳回 | □ |

## 五、复核后必须做的动作
1. 更新 `external_metric_evidence.json` 的 `human_review_status` 为 reviewed/rejected，并写入 reviewer、reviewed_at、review_log。
2. 若 CONFLICT-001 裁决为“双口径并存”，在 `conf/meta_config.yaml` 对应指标加 clarify 触发条件（接入 T13）。
3. 若某 blocked 项裁决“补源”，登记为新爬虫来源候选（过 L14 污染检测 + L15 契约门禁后再入库）。
4. 复核结论同步进 `docs/INTERVIEW_GUIDE.md` 的“口径治理”话术，避免只说“自动对齐”不说“人工复核”。
5. 复核记录不进入 gold/holdout；仅作为指标治理台账证据。

## 六、复核签收
- 数据产品组 owner：__________  日期：__________
- 复核结论：□通过 □部分通过（附驳回项） □驳回重做
