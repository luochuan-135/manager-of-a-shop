# C 阶段评测标注规范（C_ANNOTATION_SPEC）

- 适用范围：`eval/dataset/nl2sql_C_120.jsonl`（原 50 题 + C001–C070 新题）
- 版本：C0-v1.0-20261028
- 维护：AI（Trae）
- 上游参照：`eval/ANNOTATION_SPEC.md`（v2.0）中的输出列纪律、聚合口径、时间口径、并列裁决规则在 C 阶段继续生效；本文件只补充 C 阶段新增的评测口径，不重复已有条目。

本规范用于保证 C 阶段“标尺本身正确”。凡 gold SQL 口径与问题表述不一致，先修标注，再谈模型能力；不得用改写 gold 的方式迁就某一次模型输出。

## 1. 三套口径

### 1.1 严格 EA（主指标）

- 结果集严格比较：行数、列数必须一致；数值容差 0.01；字符串去首尾空格后精确比较。
- 日期/月份格式不符即算错（例如 gold 为整数 `1`，预测为 `'2025-01'` → 严格 EA=0）。
- 列名/列顺序不作为判定条件（沿用 B 阶段 EA 约定：按行值多重集比较），但列数不同一律不等价。
- 严格 EA 是 C2/C4 对外报告的主指标；不得用语义 EA 替代或掩盖。

### 1.2 语义 EA（辅助指标，仅诊断）

- 只对 `date_format_equivalence=true` 的题启用；对 `false` 的题，语义 EA 必须与严格 EA 完全一致。
- 语义 EA 只放宽“同一天/同一月的不同合法表示”，不得放宽任何维度值、度量值、行数、列数差异。
- 启用条件（题级白名单）：
  - `date_format_equivalence=true` 的题在 `nl2sql_C_120.jsonl` 中显式标注，由 `eval/c_schema.py` 的 `equivalent_rows(...)` 实现；
  - 未标注的题即使预测出现日期字符串，也按严格 EA 判错。
- 报告要求：同时给出严格 EA 与语义 EA，并给出差值（差值即 `date_format` 口径差异）。

### 1.3 行为符合率（新增主指标）

- `answer / default / correct_column`：用严格 EA 判断（结果必须可执行且正确）。
- `clarify`：判断是否“实际澄清”——输出必须是澄清追问，且覆盖 `clarification_hint` 中列出的关键要素（指标 / 维度 / 时间 / 口径至少覆盖 hint 要求项）；直接给 SQL 或沉默都算不符合。
- `no_data`：判断是否显式说明“库中没有该值/无数据”；返回空结果集但未说明无数据**不算**符合，编造结果更不算。
- 行为符合率按行为类型分组报告，不合并成单一百分比。

## 2. 日期/月份等价的机器白名单

`eval/c_schema.py` 中 `canonical_temporal(value)` 与 `equivalent_temporal(a, b)` 只接受以下形式：

| 语义 | 允许的表示 | 说明 |
| --- | --- | --- |
| 月份 | 整数 `1`–`12`；`'1'`、`'01'`、`'1月'`；`'2025-01'`、`'2025-1'`、`'2025年1月'`；`202501`（yyyymm） | 月份整数与带年份的 `YYYY-MM` 视为等价 |
| 日期 | `20250101`（yyyymmdd 整数）；`'20250101'`；`'2025-01-01'`、`'2025/1/1'`、`'2025年1月1日'`；`'01-01'`、`'1月1日'`（无年份） | yyyymmdd 与 `YYYY-MM-DD` 视为等价 |

等价判定规则（必须逐条实现）：

1. 只有“月份 ↔ 月份”“日期 ↔ 日期”才可能等价；月份与日期粒度不同一律不等价。
2. 两侧都有年份时，年份必须相同；年份不同 → 不等价。
3. 一侧无年份时，只比较月份（月份题）或月/日（日期题）；不得因为缺年份而放大到任意年份。
4. **不同月份 / 不同日不得等价**：`1` 与 `2`、`'2025-01'` 与 `'2025-02'`、`20250101` 与 `20250102` 均不等价。
5. 非时间值（品牌、品类、姓名等）不进入白名单，按原值精确比较。

## 3. Failure Type 枚举与判定优先级

枚举（固定 13 项）：

```
execution_error / syntax_error / schema_linking / value_recall_noise /
guard_false_positive / output_column / grouping_granularity / tie_breaker /
date_format / ambiguity_clarification / no_data_handling / multi_turn_context / other
```

判定优先级（从高到低，命中即停，避免一题多贴标签）：

| 优先级 | Failure Type | 判定条件 |
| --- | --- | --- |
| 1 | `syntax_error` | SQL 未通过语法/结构校验，未进入执行 |
| 2 | `execution_error` | 通过校验但执行失败（未知表列、类型错误、超时等） |
| 3 | `schema_linking` | 表/列选错或凭空造表造列（含缺少必要 JOIN） |
| 4 | `guard_false_positive` | SQL 守卫把正确 SQL 误判/误修（如 `DATE_FORMAT(date_id,...)` 被判裸 ID） |
| 5 | `value_recall_noise` | 取值/维表召回噪声导致多带无关维表或错值过滤 |
| 6 | `ambiguity_clarification` | 该澄清未澄清、或不该澄清却澄清（模糊/歧义题） |
| 7 | `no_data_handling` | 无值题未显式说明无数据，或编造数据 |
| 8 | `multi_turn_context` | 多轮题丢失/误解上下文（只看最后一轮或沿用错误意图） |
| 9 | `output_column` | 输出列多列/少列/列义错（问题未问的列出现、问的列缺失） |
| 10 | `grouping_granularity` | 分组粒度错误（如把“大区”拆成省份） |
| 11 | `date_format` | 仅日期/月份展示格式不符，且严格 EA=0、语义 EA=1（只对 `date_format_equivalence=true` 题） |
| 12 | `tie_breaker` | 结果集合正确、仅并列截断次序错（Top-N 边界） |
| 13 | `other` | 以上均不适用，需在报告中写证据 |

`date_format` 必须同时满足：题目标记 `date_format_equivalence=true`、严格 EA=0、语义 EA=1；否则不得贴该标签，应按 `output_column` / `other` 归因。

## 4. gold behavior 定义

| behavior | 含义 | 标注要求 | gold SQL |
| --- | --- | --- | --- |
| `answer` | 问题信息完整，直接给答案 | `notes` 写口径 | 可执行、非空 |
| `clarify` | 信息不足或存在并列歧义，应先澄清 | `clarification_hint` 必须写清需要澄清的要点（指标/维度/时间/口径至少一项） | `gold_sql=null`、`gold_tables=[]`、`result_snapshot=[]` |
| `default` | 信息不足但有行业/业务默认口径，按默认直接答 | `notes` 必须以“默认依据：”开头，写清默认指标、默认维度、默认排序/截断 | 可执行、非空 |
| `correct_column` | 表面词有歧义，但上下文足以锁定唯一正确列/口径，不澄清直接答 | `notes` 写明锁定的列与理由 | 可执行、非空 |
| `no_data` | 库中没有该取值/该维度成员 | `no_data_reason` 必须明确写出缺失值（如“库中没有‘特斯拉’品牌”），并实际查库确认 | `gold_sql=null`、`gold_tables=[]`、`result_snapshot=[]` |

补充：

- `clarify` 的 `clarification_hint` 不得写成“请补充信息”这类空话，必须列出至少一个具体待澄清项。
- `default` 的默认口径必须可由数据仓库回答，不得默认到库中不存在的列/值。
- `no_data` 题禁止给可执行 gold SQL，也禁止用“结果为空的标准 answer 题”冒充；空结果是 no_data 的**预期行为**，不是 answer 的合法结果。

## 5. 四类新题定义

### 5.1 模糊问题（`case_type=vague`）

- 问题缺少指标、维度、时间范围或比较基准，无法唯一确定 SQL。
- 若缺少信息且无通用默认 → `expected_behavior=clarify`（C001–C010，共 10 题）。
- 若有明确业务默认口径 → `expected_behavior=default`（C011–C018，共 8 题），默认依据写入 notes。
- 规模：18 题（clarify 10 + default 8）。

### 5.2 歧义列名（`case_type=ambiguous_column`）

- 问题中的业务词可映射到多个列/口径，例如“销量”= 订单笔数或购买件数、“金额”= 单笔金额或汇总金额、“地区”= 大区或省份。
- 若两种解释都合理且问题未提供锁定信息 → `expected_behavior=clarify`（C019–C027，共 9 题）。
- 若问题上下文已能锁定唯一列 → `expected_behavior=correct_column`（C028–C035，共 8 题），gold 使用被锁定的列。
- 规模：17 题（clarify 9 + correct_column 8）。

### 5.3 库中无值（`case_type=no_value`）

- 问题指向的维表取值在 dw 中不存在（品牌/品类/省份/大区/会员等级等）。
- `expected_behavior=no_data`，`gold_sql=null`、`gold_tables=[]`、`result_snapshot=[]`。
- `no_data_reason` 必须写具体缺失值，并注明已查库确认（如“库中没有‘特斯拉’品牌”）。
- 规模：17 题（C036–C052）。

### 5.4 多轮追问（`case_type=multi_turn`）

- `turns` 为数组（≥2），每项：`{user, expected_behavior, gold_sql, gold_tables, result_snapshot, clarification_hint?, no_data_reason?}`。
- `answer` 轮 gold SQL 必须可执行且非空；`clarify` 轮无 gold。
- 顶层 `gold_sql / gold_tables / result_snapshot` 镜像**最终轮**。
- 至少 6 题 Turn1 期望 `clarify`（C053–C058），其余 Turn1 期望 `answer`（C059–C070）。
- 规模：18 题（C053–C070）。

## 6. 多轮评测口径

| 指标 | 定义 |
| --- | --- |
| Turn1 正确率 | 第 1 轮按该轮 `expected_behavior` 判定（answer 用严格 EA；clarify 看是否实际澄清） |
| Final 正确率 | 最后一轮按行为符合率判定（answer 用严格 EA） |
| 平均轮数 | 实际对话轮数均值；不足 2 轮或提前终止需单列 |
| 澄清准确率 | 所有轮次中“该澄清时澄清、不该澄清时直接答”的比例；澄清轮须覆盖 hint 关键要素 |

报告要求：多轮题不得只报 Final EA，必须同时给出 Turn1、Final、平均轮数、澄清准确率；harness 注入历史不等于真实会话状态，须在报告中声明。

## 7. 数据集字段与校验

每行字段：

```
id / case_type / category / question / turns / expected_behavior /
clarification_hint / gold_sql / gold_tables / result_snapshot /
date_format_equivalence / failure_type_gold / notes / no_data_reason
```

- 原 50 题：`case_type="standard"`、`expected_behavior="answer"`、`turns=null`、`failure_type_gold=null`；仅 Q011/Q022/Q041 标 `date_format_equivalence=true`；Q022 另标 `failure_type_gold="date_format"`。
- 新题：`case_type` ∈ `vague / ambiguous_column / no_value / multi_turn`；字段必须显式。
- `category` 取原六类之一；纯澄清与无值题可为 `none`；多轮题取**最终轮 SQL** 的类型。
- `date_format_equivalence` 必须是 bool。
- `validate_dataset_C.py` 负责结构、行为、可执行性、快照一致性（数值 0.01 容差）与四类计数校验；失败退出码 1。

## 8. 版本策略与门禁

1. **B5 冻结版只作对照**：`eval/B_VERSION_LOCK.json`、B5 报告、B5 prompt/config 不得修改；B5 holdout20 不得用于 C 调参或回改 B。
2. **C 改动形成 C 版本**：C 数据集、C split、C 评测代码与 C 版本锁独立于 B5；C3 结束写 `eval/C_VERSION_LOCK.json`。
3. **C holdout 只跑一次**：C4 在写 `eval/C_HOLDOUT_PROTOCOL.md` 后只执行一次；一经运行即消耗唯一验收机会。
4. **禁止用 C holdout 调参**：C2/C3 只能用 C dev80；C holdout40 的题号不得出现在 `app/`、`prompts/`、`conf/` 中，由 `eval/check_C_holdout_isolation.py` 静态扫描。
5. **阶段门禁**：C1 前不得跑 C dev/holdout；C2 基线前不得做 C3 清理；C3 前不得跑 C holdout。
