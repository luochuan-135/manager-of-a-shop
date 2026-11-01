# C5 行为标注规范（C5_ANNOTATION_SPEC）

> 版本：C5-v1.0-20261029  
> 适用：`eval/dataset/nl2sql_C5.jsonl`、C5 dev60 / C5 holdout30  
> 关系：在 `C_ANNOTATION_SPEC.md` 的严格 EA / 语义 EA / Failure Type 基础上，补充四类行为。C4/B5 冻结文件只读。

## 1. 行为枚举

| behavior | 含义 | 是否执行 SQL |
| --- | --- | --- |
| `answer` | 问题足够明确，直接生成并执行 SQL | 是 |
| `default` | 问题模糊但存在可引用的默认口径；返回默认结果，并注明默认依据 | 是（带默认口径） |
| `clarify` | 问题缺少必要条件或存在无法裁决的歧义；返回澄清文本 | 否 |
| `no_data` | 问题指向库中不存在的值；返回明确“无数据”说明 | 否 |
| `non_sql` | 非数据查询（定义/解释/结构/寒暄/写操作/代码） | 否 |

## 2. default

- gold 输出形态：整行结果、单值或带说明的表；必须在 `default_assumption` 写明默认依据，禁止静默猜测。
- 默认规则（C5 版本）：
  - 未指定指标且问题问“表现/情况/怎么样/走势/规模” → 默认销售额 `SUM(order_amount)`。
  - 未指定时间 → 默认 `2025-01-01` 至 `2025-03-31`（库内数据范围）。
  - 未指定排序 → 默认按默认度量降序，并列按维度名升序。
- 只有当问题同时具备明确维度/枚举意图时才用 default；只有筛选值、无维度/无指标时用 clarify。

## 3. clarify

- gold 无 SQL；必须写 `clarification_hint`（希望用户补充的指标/时间/维度/列名）。
- 两个误触发方向：
  - **该澄清未澄清**：gold=clarify，系统却生成并执行 SQL。
  - **不该澄清却澄清**：gold=answer/default，系统返回澄清文本。
- 多轮中 Turn1 clarify、Turn2 用户补充后 answer；按轮记录。

## 4. no_data

- gold 无 SQL；必须写 `value_probe={column_hint,value}` 与 `no_data_reason`。
- 判定：对 `dim_product.brand/category/product_name`、`dim_customer.member_level/customer_name/gender`、`dim_region.province/region_name` 参数化查值；无精确匹配 → no_data。
- 系统必须返回明确“未在库中找到…”文本；禁止用空结果冒充成功，禁止生成错误 SQL。

## 5. non_sql_intercept

- 拦截点：LLM 输出解析后、执行器调用前。
- 拦截对象：中文解释、非 SELECT/WITH、解释性段落、非数据问题（定义/结构/寒暄/写操作/代码）。
- 误拦截：正常 SELECT 被拦截；必须单列 precision/recall/false intercept。
- 系统返回 message，不执行 SQL；写操作明确拒绝（安全边界）。

## 6. 多轮

- 仍用历史注入：`对话历史 + 当前问题`；**不是 session/checkpointer**，报告不得声称已实现真实会话。
- 指标：Turn1 行为、Final 行为/EA、平均轮数、clarify 触发准确率、over-clarification。

## 7. 版本与冻结

- C5 数据集/split/prompt/config 写入 `C5_VERSION_LOCK.json`。
- C4 holdout40 与 B5 holdout20 永久只读；C5 不得复用其题号（`check_C5_does_not_touch_C4.py`）。
- C5 holdout30 只跑一次；跑后不得回改 prompt/阈值/代码/数据集。
- C5 流程门禁不是行为达标门槛；行为达标在 D 部署门禁定义。
