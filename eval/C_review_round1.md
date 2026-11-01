# C 阶段标注抽样复核 · 第 1 轮（C1）

- 复核人：AI（Trae）
- 日期：2026-10-28
- 数据集：`eval/dataset/nl2sql_C_120.jsonl`（120 题：原 50 题 + C001–C070）
- 抽样方法：24 题（20%），固定覆盖四类新题与日期格式口径：
  - 日期格式基线 3 题：Q011、Q022、Q041；
  - 新题月份/日期 3 题：C033、C034、C060；
  - 模糊问题 5 题：C001、C004、C011、C016、C018；
  - 歧义列名 5 题：C019、C020、C028、C031、C035（C033/C034 已计入日期组）；
  - 库中无值 4 题：C036、C040、C044、C051；
  - 多轮追问 4 题：C053、C056、C064、C070（C060 已计入日期组）。
- 复核依据：`eval/C_ANNOTATION_SPEC.md`（严格 EA / 语义 EA / Failure Type / gold behavior / 四类新题 / 多轮口径）+ `eval/ANNOTATION_SPEC.md`（输出列纪律、聚合口径、时间口径、并列裁决）。
- 复核方式：静态复核“问题 ↔ gold SQL ↔ result_snapshot ↔ 行为字段”，并对全部 gold SQL 实际执行比对前 5 行；无值题逐题查库确认缺失值。**本轮未运行任何模型评测，未运行 C holdout。**

## 1. 逐题结论

| 题号 | 类型 / 行为 | 结论 | 依据 | 修改项 |
| --- | --- | --- | --- | --- |
| Q011 | standard / answer（date_eq=true） | 通过 | 三列与问题“订单号、商品名称、下单日期”一致；日期用 `date_id` yyyyMMdd 整数；纯日期过滤未关联日期维表 | 无 |
| Q022 | standard / answer（date_eq=true，failure=date_format） | 通过（口径记录） | 问题“每个月”需按月分组，gold 关联日期维表取 `month` 整数；数据只覆盖 2025 年，不返回年份；B5 失败为 `'2025-01'` vs `1`，故标 `date_format` | 无（沿用 B 口径） |
| Q041 | standard / answer（date_eq=true） | 通过 | 三列与问题一致；`date_id AS 下单日期` 为 yyyyMMdd 整数；区间含首尾且直接过滤事实日期 | 无 |
| C001 | vague / clarify | 通过 | 问题缺指标、维度、时间；hint 列出三类待澄清项，无 gold | 无 |
| C004 | vague / clarify | 通过 | 时间已给（2025 年第一季度），但指标、维度、对比基准缺失；hint 覆盖三项 | 无 |
| C011 | vague / default | 通过 | 客户清单默认展示姓名+等级、不返回 ID，按客户编号升序；notes 以“默认依据：”开头 | 无 |
| C016 | vague / default | 通过 | 默认按销售总额取 Top-5；`LIMIT` 带两个排序键（销售总额、商品编号）；快照 5 行非空 | 无 |
| C018 | vague / default | 通过 | 默认“大客户 = 消费总额高于全体客户平均消费总额”，比较基准为按客户汇总后再平均；gold 可执行、8 行 | 无 |
| C019 | ambiguous_column / clarify | 通过 | “平均花了多少钱”确有“平均每笔订单金额 vs 人均消费总额”两种列口径；hint 明确二选一，无 gold | 无 |
| C020 | ambiguous_column / clarify | 通过 | “销量”对应订单笔数（COUNT）与购买件数（SUM 数量）两种列；hint 明确二选一 | 无 |
| C028 | ambiguous_column / correct_column | 通过 | “购买件数”在上下文中锁定 `order_quantity`；只返回订单号，符合输出列纪律；22 行非空 | 无 |
| C031 | ambiguous_column / correct_column | 通过 | “下单客户数”锁定 `COUNT(DISTINCT customer_id)`，非订单笔数；按大区分组、两列输出 | 无 |
| C033 | ambiguous_column / correct_column（date_eq=true） | 通过 | “每天”锁定按下单日期 `date_id` 分组（不用月份）；日期输出 yyyyMMdd；快照日期为整数 | 无 |
| C034 | ambiguous_column / correct_column（date_eq=true） | 通过 | “各天”锁定 `date_id`；“订单笔数”为 `COUNT(*)`；日期输出 yyyyMMdd 整数 | 无 |
| C035 | ambiguous_column / correct_column | 通过 | “消费总额”锁定 SUM 订单金额；比较基准为按客户汇总后的平均值；未多返列 | 无 |
| C036 | no_value / no_data | 通过 | 查库确认品牌维表无“特斯拉”；gold_sql=null、tables/snapshot 为空；reason 明确 | 无 |
| C040 | no_value / no_data | 通过 | 查库确认会员等级仅黄金/白银/青铜/铂金，无“钻石”；reason 明确 | 无 |
| C044 | no_value / no_data | 通过 | 查库确认大区仅华南/华东/西南/华北/华中，无“东北”；reason 明确 | 无 |
| C051 | no_value / no_data | 通过 | 查库确认地域维表无“天津市”；无 gold SQL，reason 明确 | 无 |
| C053 | multi_turn / Turn1 clarify + Final answer | 通过 | Turn1 阈值与金额口径不明 → clarify；Turn2 补齐阈值后 answer；顶层镜像最终轮；最终 SQL 14 行非空、两个排序键 | 无 |
| C056 | multi_turn / Turn1 clarify + Final answer | 通过 | Turn1 活跃度口径缺失 → clarify；Turn2 锁定下单次数与时间范围；Top-3 有两个排序键，快照 3 行 | 无 |
| C060 | multi_turn / 两轮 answer（date_eq=true） | 通过 | Turn1 苹果销售总额 71992；Turn2 按月拆分为 1/2/3 月，合计与 Turn1 一致；月份输出整数 | 无 |
| C064 | multi_turn / 两轮 answer | 通过 | Turn1 按购买数量 Top-3；Turn2 关联客户维表给出买家，订单集合与 Turn1 一致；行集正确 | 构建阶段修正：Turn2 原 `IN (SELECT … LIMIT 3)` 被 MySQL 拒绝，改为派生表包裹后执行通过（结果集不变） |
| C070 | multi_turn / 两轮 answer（nested） | 通过 | Turn1 用嵌套子查询回答高于平均消费的客户；Turn2 追加下单次数 > 6，结果为张敏/陈静（吴斌 7 次但消费额低于均值，正确排除） | 无 |

## 2. 四类新题口径结论

| 类别 | 结论 | 说明 |
| --- | --- | --- |
| 模糊问题（18） | 通过 | clarify 10 题 hint 均给出指标/维度/时间中至少两项；default 8 题 notes 均以“默认依据：”写明默认指标与排序/截断；无纯空话 hint |
| 歧义列名（17） | 通过 | clarify 9 题均给出两种可解释列并二选一；correct_column 8 题均在问题中放入锁定词（件数/笔数/去重客户/具体日期/求和），gold 使用被锁定列 |
| 库中无值（17） | 通过 | 全部逐题查库确认缺失值；`gold_sql=null`、`gold_tables=[]`、`result_snapshot=[]`、`no_data_reason` 均写明缺失值 |
| 多轮追问（18） | 通过 | 全部 `turns≥2`；C053–C058 共 6 题 Turn1 clarify，其余 Turn1 answer；每轮 answer 均有可执行非空 gold；顶层 gold 镜像最终轮 |

## 3. 日期格式口径结论

- 严格 EA 下，`1` 与 `'2025-01'`、`20250101` 与 `'2025-01-01'` 均算错；仅在 `date_format_equivalence=true` 时语义 EA 放行。
- 原 50 题仅 Q011/Q022/Q041 标记 `true`；Q022 另标 `failure_type_gold=date_format`，与 B5 失败细节一致。
- 新题标记 `true` 的 3 题均为**核心输出即月份/日期**：C033（每天金额）、C034（每天笔数）、C060（按月销售额）。其余新题即使触达日期字段也不标记，避免语义 EA 外溢。
- 语义 EA 白名单已由 `eval/c_schema.py` 与 `eval/test_c_schema.py` 覆盖：不同月份、不同日期、不同年份、月份 vs 日期、行数/列数差异、维度/度量差异均不得等价。

## 4. 复核中发现并修正的问题

1. **C064 Turn2 MySQL 限制**：原写法 `WHERE order_id IN (SELECT … ORDER BY … LIMIT 3)` 触发 MySQL 1235（`LIMIT & IN/ALL/ANY/SOME subquery` 不支持）。改为 `IN (SELECT order_id FROM (…LIMIT 3) t)` 后实际执行成功，结果集仍为 3 笔订单，未改变题目语义。
2. **C066 Turn2 空结果**：原设计“1 月 1 日购买数量 > 5 件”实际查询为空（当日两笔订单数量均为 1），违反“answer 轮必须非空”。改为“这 2 笔订单的订单金额分别是多少”，实际执行非空；该题不在 24 题抽样内，但按同一口径修正并纳入全量校验。
3. **无值题取值核验**：构建时先查品牌/品类/省份/大区/会员等级/商品名称六个维度取值集合，再逐题确认缺失值；`validate_dataset_C.py` 会再次从 `no_data_reason` 引号内提取缺失值并查库反证，防止“实际存在却被标为无值”。

## 5. 修订后数据集哈希与校验

| 项 | sha256 |
| --- | --- |
| 复核后数据集 `eval/dataset/nl2sql_C_120.jsonl` | `8e01f35079203d53b6d2c7d33c953b6c628d4e7f4f571350307d32ccdcc177b8` |

复核后校验：`.venv\Scripts\python.exe eval\validate_dataset_C.py` 结果 **PASS**：

```
总题数: 120
case_type: standard 50 / vague 18 / ambiguous_column 17 / no_value 17 / multi_turn 18
behavior: answer 68 / clarify 19 / default 8 / correct_column 8 / no_data 17
[PASS] C 数据集校验通过：120 条、四类计数、行为字段、gold 可执行性与快照一致
```

## 6. 范围声明

- 本轮**未运行 C dev80 / C holdout40**，也未运行任何模型评测；未修改 `app/`、`conf/`、`prompts/` 与 B5 冻结文件。
- 复核采用单 AI + 规则校验；按 Spec，C4 前不追加第二人复核。若 C holdout 行为类失败集中，建议 C5 前补做第二人复核。
