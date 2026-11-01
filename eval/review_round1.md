# 标注抽样复核 · 第 1 轮（A2.1）

- 复核人：AI（Trae）
- 日期：2026-10-28
- 数据集：`eval/dataset/nl2sql_dev_50.jsonl`（50 题）
- 抽样方法：20% 分层抽样，共 10 题，**必含 3 道阶段 A 已知失败题 Q030 / Q032 / Q048**；其余 7 题固定抽取 Q001、Q008、Q011、Q022、Q025、Q035、Q041，覆盖 single_table / multi_join / aggregation / sorting / time_filter / nested_subquery 六类。
- 复核依据：`eval/ANNOTATION_SPEC.md`（输出列纪律、聚合口径、时间口径、并列裁决）。
- 复核方式：**静态复核标注**（问题 ↔ gold SQL ↔ result_snapshot 三者一致性）+ 对并列风险题直接查询 dw 库确认并列事实。本轮未调用模型、未执行任何评测。

## 1. 逐题结论

| 题号 | 题型 | 结论 | 依据 | 修改项 |
| --- | --- | --- | --- | --- |
| Q001 | single_table | 通过 | 问题只要“姓名和会员等级”，gold 仅 `customer_name`+`member_level` 两列，无 `customer_id`；`ORDER BY customer_id` 不在 SELECT 中，仅用于顺序稳定，非 Top-N 不影响结果集 | 无 |
| Q008 | single_table | 通过（阶段 A 已修订） | 问题只问“属于哪个大区”，gold 仅返回 `region_name AS 大区` 一列，未多返省份/ID | 无 |
| Q011 | multi_join | 通过 | 问题要“订单号、商品名称、下单日期”，gold 三列一致；日期输出 `date_id` 为 `yyyyMMdd` 整数（`20250101`），符合时间口径；纯日期范围过滤未关联 `dim_date` | 无 |
| Q022 | aggregation | 仅记录口径 | 问题“每个月”需按月分组，gold 按规范关联 `dim_date` 取 `d.month`；输出月份为整数（1/2/3）；数据只覆盖 2025 年，故不返回年份并在 notes 说明 | 无（记录：月份口径 = `dim_date.month`，不扩展年份） |
| Q025 | aggregation | 通过 | 度量表述为“平均每笔订单金额”，gold 用 `AVG(f.order_amount)`，与规范第 2 节唯一口径一致；返回“品类 + 度量”两列；无 LIMIT，次级键 `p.category` 本身即展示列 | 无 |
| Q030 | sorting | **修改（问题；gold 与快照不变）** | 原问题“下单次数最多的前 5 位客户是谁？次数相同时按客户编号升序。”未写明要展示哪些列。阶段 A 模型分别出现“多返 `customer_id`”与“只返 `customer_id`”。实测次数分布 7/7/7/6×12/2/2，LIMIT 5 截断落在“6 次”并列组内部，必须依赖次级键（问题已写“按客户编号升序”）。→ 判定为**模型输出列问题**，gold 无缺陷 | 问题改为“下单次数最多的前 5 位客户是谁？**请列出客户姓名和下单次数**；次数相同时按客户编号升序。” |
| Q032 | sorting | **修改（问题；gold 与快照不变）+ 归因更正** | 原问题未指定任何次级排序，gold 用 `ORDER BY 订单笔数 ASC, r.region_name ASC`，按规范第 4 节应把次级键写进问题。实测当前 dw（115 单）大区订单数为 华中 12 / 西南 14 / 华北 19 / 华南 26 / 华东 44，**Top-3 截断点不存在并列**；阶段 A 的失败实际是模型 `GROUP BY dr.region_id, dr.region_name` 把华东拆成浙江 19 + 上海 25（预测结果中的“华东 19”是浙江），属于 **GROUP BY 粒度错误**，不是 gold 口径问题。判定更正为**模型分组粒度问题**；问题补 tie-breaker 仅为口径完备，不修复该失败 | 问题改为“订单数最少的 3 个大区是哪些？**订单数相同时按大区名称升序**。”；gold 与快照不变；模型侧交给 B1.5 分组粒度修复（独立于输出列） |
| Q035 | sorting | 通过 | 问题问“平均每笔订单金额最高的前 5 个品类”，gold 返回品类 + `AVG` 度量；实测 6 个品类均值 6716.24 / 3199.37 / 1099.0 / 556.92 / 113.18 / 59.02 全部互不相同，LIMIT 5 的截断点无并列，次级键不构成隐藏裁决 | 无 |
| Q041 | time_filter | 通过 | 问题要“订单号、下单日期和金额”，gold 三列一致；`date_id AS 下单日期` 为 `yyyyMMdd` 整数；区间含首尾且直接在 `fact_order.date_id` 上过滤，未关联 `dim_date` | 无 |
| Q048 | nested_subquery | **修改（gold；快照重算）** | 问题只问“哪些商品品类”，gold 却多返回 `ROUND(SUM(f.order_amount),2) AS 销售额` 一列，违反输出列纪律第 1 条；排序 `ORDER BY 销售额 DESC` 依赖该多余别名。→ 判定为**gold 口径问题** | gold 改为只返回 `p.category AS 商品品类`，保留 HAVING 子查询，排序改为 `ORDER BY SUM(f.order_amount) DESC, p.category ASC`；实际执行重算快照为“手机数码、家用电器”两行，notes 补“问题只问品类，故不返回销售额” |

## 2. 三道已知失败题的裁决口径

| 题号 | 判定 | 类型 | 处理 |
| --- | --- | --- | --- |
| Q030 | **模型输出列问题** | 问题表述未写明展示列，模型自由选择导致多返/只返 ID | 只改问题，gold SQL 与 result_snapshot 均不变；交给 B1 的输出列守卫（`sql_column_guard`）修复模型侧 |
| Q032 | **模型 GROUP BY 粒度问题** | 预测 SQL 按 `dr.region_id, dr.region_name` 分组，把华东拆成浙江/上海；问题问“大区”，gold 按 `region_name` 分组（华东 44） | 问题补 tie-breaker 仅作口径完备；gold 与快照不变；在 B1.5 以通用 prompt 规则修复，不计入输出列门禁 |
| Q048 | **gold 口径问题** | gold 多返回未被问到的“销售额”列 | 改 gold SQL 去掉该列并重算快照 |

## 3. 修订前后哈希

| 项 | sha256 |
| --- | --- |
| 修订前数据集 | `2666c09c9c4444ad61ea8026259b3831e7726ef7cb7ab20a531c3745f27277a1` |
| 修订后数据集 | `6118835cefe4b962ffc70e47cd1af6a6fe209de2b52172bcdfb06ed38724e871` |

修订方式：对 JSONL 使用精确文本编辑，只替换 Q030/Q032 的 `question` 与 Q048 的 `gold_sql`/`notes`/`result_snapshot`；保持“一行一个 JSON、UTF-8 无 BOM”，其余 47 行字节不变。

修订后校验：`.venv\Scripts\python.exe eval\validate_dataset.py` 结果 **PASS**：

```
总题数: 50
六类计数: single_table 9 / multi_join 9 / aggregation 9 / sorting 8 / time_filter 8 / nested_subquery 7
[PASS] 全部校验通过：50 条数据、6 类数量、SQL 合法性、非空结果与快照均一致
```

## 4. 范围声明

- **本轮未运行 holdout20**，也未运行任何模型评测（`run_eval.py` 未执行）。本复核为标注静态复核，Q001 / Q022 / Q035 虽落在 holdout，但只读数据集文本，未产生任何 holdout 指标。
- 阶段 A 的 94% 基线对应旧哈希 `2666c09c…`，修订后只作为历史参考；B1/B2 对照必须以 dev30 上重跑的 `baseline_after_A2.md` 为准。
- Q030 / Q032 / Q048 已在 `eval/split_dev30_holdout20.json` 中强制进入 dev，holdout 不含这三题（由 `eval/check_holdout_isolation.py` 校验）。

## 5. 复核中发现的问题与处理

1. **Q032 归因更正（重要）**：阶段 A 记录为“华东/华北并列 19”，实测当前 dw（`fact_order` 共 115 单）大区订单数为 华中 12 / 西南 14 / 华北 19 / 华南 26 / 华东 44，Top-3 截断点**不存在并列**。复现预测 SQL `GROUP BY dr.region_id, dr.region_name` 后得到“华中 12 / 西南 14 / 华东 19”，其中“华东 19”实际是浙江（`dim_region` 一个 `region_name` 对应多个 `region_id`），即模型把“大区”拆成了“省份”。因此 Q032 的真实根因是 **GROUP BY 粒度错误**，不是 gold 缺 tie-breaker。处理：问题仍补上 tie-breaker（规范完备，零成本），gold 与快照不变；归因在本文更正，模型侧由 B1.5 通用规则修复，不再计为 gold 口径问题。
2. **Q048 删列后排序别名会失效**：原 `ORDER BY 销售额 DESC` 引用的是被删除的别名，只删列会导致 `Unknown column`；因此同步改为 `ORDER BY SUM(f.order_amount) DESC, p.category ASC`，实际执行结果仍为“手机数码、家用电器”两行且顺序不变（与修订前一致）。
3. **Q030 展示列缺声明**：问题只写“是谁”，未写要展示哪些列，模型在多返 `customer_id` / 只返 `customer_id` 之间摇摆；补“请列出客户姓名和下单次数”后与 gold 两列一一对应，gold 无缺陷。
4. 其余 7 题未发现需改项；Q022 仅记录口径（按月分组用 `dim_date.month`，不返回年份），不构成修改。
