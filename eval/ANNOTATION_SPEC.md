# NL2SQL 评测集标注规范（ANNOTATION_SPEC）

- 适用范围：`eval/dataset/nl2sql_dev_50.jsonl` 及后续所有评测集版本
- 版本：v2.0-20261028
- 维护：AI（Trae）；任何修订须同步 `eval/dataset/dataset_version.json` 的版本与变更日志

本规范用于保证“标尺本身正确”。凡是 gold SQL 口径与问题表述不一致的题目，一律先修标注，再谈模型能力；不得用改写 gold 的方式迁就某一次模型输出。

## 1. 输出列纪律（最高优先级）

1. **gold SQL 返回列 = 问题明确问到的列**。问题没问到的列，不出现在 SELECT 中；多返回一列即视为标注缺陷，必须修订。
2. **问“是谁 / 姓名 / 名称”**：返回名称列（`customer_name` / `product_name` / `region_name` / `brand` / `category` / `province`），**不得返回 `*_id`**。ID 只在问题显式要求“编号 / 订单号”时返回。
3. **问金额 / 销售额 / 数量 / 次数**：必须返回对应度量列，不能只返回维度列。
   - 金额类：`order_amount`（单笔）、`SUM(order_amount)`（销售额/总金额）、`AVG(order_amount)`（平均每笔金额）、`MAX(order_amount)`（最高单笔）。
   - 数量类：`order_quantity`（购买数量）、`SUM(order_quantity)`（件数）。
   - 次数类：`COUNT(*)`（订单笔数 / 下单次数）、`COUNT(DISTINCT customer_id)`（下单客户数）。
4. **维度 + 度量配对**：问“X 是多少”且 X 是分组维度时，SELECT 必须同时包含分组维度与度量；只返回维度或只返回度量均为失败。
5. **禁止 `SELECT *`**：即使问题问“明细”，也必须逐列列出。
6. **排序键不算展示列**：问题中“按 X 排序 / 按 X 再按 Y”里的 X、Y 只约束 ORDER BY，不要求出现在 SELECT 中；反之 SELECT 也不要因为排序需要而多带排序列。
7. **数值格式**：金额统一 `ROUND(..., 2)`；日期不在此列（见第 3 节）。

## 2. 聚合口径（必须唯一、必须写进 notes）

1. **平均每笔订单金额 = `AVG(order_amount)`**，不是“客单价”“总金额 / 客户数”。问题出现“平均每笔订单金额”“平均订单金额”时一律按此口径。
2. **客单价类表述如果要求“消费总额 / 订单数”，必须在问题中写清公式**；否则不得使用该说法。
3. **订单笔数 = `COUNT(*)`**（一条 `fact_order` 记录即一笔订单）；**客户数 = `COUNT(DISTINCT customer_id)`**；二者不可互换。
4. **件数 = `SUM(order_quantity)`**，与订单笔数严格区分。
5. **“高于平均值”类比较基准必须写明是“先按 X 汇总再对 X 求平均”**：
   - 客户维度：`AVG(每位客户消费总额)`，用派生表 `SELECT SUM(order_amount) ... GROUP BY customer_id` 再 `AVG`。
   - 品类维度：`AVG(每个品类销售额)`，同上按品类汇总后 `AVG`。
   - 不得用 `AVG(order_amount)`（全表单笔均值）替代“按分组汇总后的均值”。
6. 每个度量列的口径必须写入该题 `notes`，不允许 notes 为空或只有一句泛泛描述。

## 3. 时间口径

1. **纯日期范围过滤**（当天、区间、某月内某几天）：直接用 `fact_order.date_id`（`yyyyMMdd` 整数）做 `=` / `BETWEEN`，**不关联 `dim_date`**。
   - 示例：2025-02-01 至 2025-02-28 → `WHERE f.date_id BETWEEN 20250201 AND 20250228`。
2. **只有需要按月 / 按季 / 按年分组时才关联 `dim_date`**；关联条件 `fact_order.date_id = dim_date.date_id`。
3. **日期展示统一为 `yyyyMMdd` 整数**（如 `20250101`），不返回 `DATE`/`DATETIME` 类型、不返回 `2025-01-01` 字符串；需按月份展示时返回 `dim_date.month` 整数。
4. **区间一律含首尾**，notes 中注明“含首尾”。
5. **gold SQL 禁止时间函数**（`NOW/CURDATE/CURRENT_DATE` 等），避免随运行日期漂移；`validate_dataset.py` 会做硬校验。
6. **`gold_tables` 最小化**：纯日期过滤不把 `dim_date` 记入 `gold_tables`；只有真正按 `dim_date` 分组/关联时才计入。不得为了让召回指标好看而放宽 `gold_tables`。

## 4. 并列裁决（tie-breaker）

1. **Top-N 题（含 `LIMIT`）必须有 ORDER BY，且至少两个排序键**：主键 + 确定性次级键（名称/id）。`validate_dataset.py` 会硬校验。
2. **问题未指定次级排序时，gold 不得依赖未指定的 tie-breaker**。即：要么问题里写出“按 X 再按 Y”，要么该题不存在影响结果的并列。
3. **存在并列且有 Top-N 截断风险的题，必须在问题中写明次级键**，措辞统一为“XX 相同时按 YY 升序”。
4. 次级键选择顺序：业务可解释的稳定键优先（`customer_id`、`order_id`、`region_name`、`category`、`brand`）。
5. 次级键必须是**问题可感知**的字段；用内部自增 ID 作次级键时，问题中要说明按“客户编号 / 订单编号”。

## 5. 评测集版本与变更日志规则

1. `eval/dataset/dataset_version.json` 是唯一版本事实源，字段：`version`、`dataset`、`sha256`、`changelog`、`note`。
2. **任何数据集改动（问题、gold SQL、快照、分类、增删题）都必须**：
   - 递增版本号（格式 `vX.Y-YYYYMMDD`）；
   - 重算并写入 `sha256`；
   - 在 `changelog` 中逐条记录题号 + 改动类型 + 原因；
   - 重跑 `eval/validate_dataset.py` 并保存 PASS 输出；
   - 重跑 A2 dev30 基线（`baseline_after_A2`），否则后续对照数字不可信。
3. **禁止整体重写 JSONL**：修订必须用精确文本编辑，保持“一行一个 JSON、UTF-8 无 BOM”，避免其它行格式漂移。
4. **快照必须由 gold SQL 实际执行得到**，不得手写；`validate_dataset.py` 会逐题比对前 5 行（数值容差 0.01）。
5. 修订后必须更新 `eval/split_dev30_holdout20.json` 中的 `dataset_sha256`，并重新生成该文件自身的 sha256 记录。
6. holdout 题号不得出现在 `app/`、`prompts/`、`conf/` 中；由 `eval/check_holdout_isolation.py` 自动扫描。

## 6. 修订记录

| 版本 | 日期 | 题号 | 类型 | 说明 |
| --- | --- | --- | --- | --- |
| v1.x | 阶段 A | Q008 / Q022 | 冻结前修订 | Q008 只问大区，故只返回一列；Q022 需按月分组，故关联 `dim_date` 并说明“数据只覆盖 2025 年，不额外返回年份” |
| v2.0 | 2026-10-28 | Q030 | 问题修订（gold 不变） | 问题未写明输出列 → 改为“请列出客户姓名和下单次数”；判定为模型输出列问题 |
| v2.0 | 2026-10-28 | Q032 | 问题修订（gold 不变）+ 归因更正 | 补“订单数相同时按大区名称升序”以满足 tie-breaker 声明；实测 Top-3 无并列，阶段A 失败实为模型按 `region_id` 分组把华东拆成浙江/上海，判定更正为**模型 GROUP BY 粒度问题**，模型侧由 B1.5 修复 |
| v2.0 | 2026-10-28 | Q048 | gold 修订 | 问题只问品类，gold 多返回“销售额”列 → 只返回 `p.category AS 商品品类`，排序改为 `SUM(f.order_amount) DESC, p.category ASC`，快照重算为 2 行 |
