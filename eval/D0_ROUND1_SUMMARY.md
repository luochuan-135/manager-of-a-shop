# D0-round1 交叉回归与收口报告

- 日期：2026-10-29
- 阶段：D0-3（D0-round1 最后一步：交叉回归 + 收口）；不改 `app/` 行为逻辑
- 代码目录：`E:\Project\ai_product\xiangmu2zu\6_agentwenjiaoxitong\3_code\data-agent\data-agent`
- Python：`.venv\Scripts\python.exe`（3.12.7）；PowerShell 5；ES 运行期注入 `http://localhost:9080`
- **holdout_run=false**：本轮只跑 `--split C5_dev`，未使用 `--allow-holdout`，未新建 split；C5 holdout30 / B5 holdout20 / C4 holdout40 永久只读、零运行
- 结论口径：**dev 修复后不降 ≠ 泛化通过；本轮零 holdout，泛化未验证**

---

## 1. 本轮两次运行的原始产出

| 运行 | 命令 | 产出 | 时间 / 耗时 |
| --- | --- | --- | --- |
| C5 dev60 全量（1 次） | `.venv\Scripts\python.exe eval\run_eval_C5.py --split C5_dev --es-url http://localhost:9080 --tag d0_dev` | `eval/reports/d0_dev_20261029_125017.json` / `.md` | 2026-10-29 12:49:15 ~ 12:50:17（62.66s） |
| 两套探针（1 次） | `.venv\Scripts\python.exe eval\run_probes_D0.py --suite all --es-url http://localhost:9080 --tag d0_round1_final` | `eval/reports/d0_probes_d0_round1_final_20261029_125110.json` / `.md` | 2026-10-29 12:50:41 ~ 12:51:10（28.87s） |

dev 报告 `meta` 核对（JSON 实测）：

| 字段 | 值 |
| --- | --- |
| `meta.split` | `C5_dev` |
| `meta.selected_count` | `60` |
| `meta.holdout_run` | `false` |
| `meta.allow_holdout` | `false` |

探针报告 `meta` 核对：`probe_count=25`、`pass=22`、`fail=1`、`record_only=2`、`pass_rate=0.9565`、`holdout_run=false`。

---

## 4.1 修复前后对照表

基线 = C5-2 dev60 `eval/reports/c5_dev_20261029_113812.json`（已复核，非引用二手值）；D0 本轮 = `eval/reports/d0_dev_20261029_125017.json`。

| 指标 | C5 dev60 基线（C5-2：c5_dev_20261029_113812） | D0 本轮（d0_dev_20261029_125017） | 变化 | 口径 |
| --- | --- | --- | --- | --- |
| 题数 / 完成 / 失败 | 60 / 59 / 1 | 60 / 59 / 1 | 0 | `summary.total/completed/failed` |
| 严格 EA | 0.9500（38/40） | 0.9500（38/40） | 0 | 单轮 answer/default/regression + 多轮 answer 轮，`c_schema.equivalent_rows(gold,pred,False)` |
| 语义 EA | 0.9500（38/40） | 0.9500（38/40） | 0 | 同分母，`date_format_equivalence` |
| 行为符合率（逐轮） | 0.9683（61/63） | 0.9683（61/63） | 0 | 逐轮 `expected_behavior` 判定 |
| 行为符合率（Final/题） | 0.9667（58/60） | 0.9667（58/60） | 0 | 每题最后一轮 |
| default 分项 | 6/8 = 0.7500 | 6/8 = 0.7500 | 0 | behavior=default + 假设非空 + 严格 EA（失败 C5B004、C5B014） |
| default 仅 behavior 比例 | 8/8 = 1.0000 | 8/8 = 1.0000 | 0 | actual behavior=default |
| clarify 分项 | 8/8 = 1.0000 | 8/8 = 1.0000 | 0 | expected clarify → actual clarify |
| over-clarification | 0（0/41） | 0（0/41） | 0 | answer/default/regression 轮被误判 clarify |
| clarify precision / recall | 1.0000 / 1.0000 | 1.0000 / 1.0000 | 0 | 轮次 |
| no_data 分项 | 7/7 = 1.0000 | 7/7 = 1.0000 | 0 | expected no_data → actual no_data；误报 0 |
| non_sql precision / recall | 1.0000 / 1.0000 | 1.0000 / 1.0000 | 0 | 轮次 |
| non_sql false intercept | 0（0.0000） | 0（0.0000） | 0 | 正常查询被误拦 |
| answer 轮次 | 33/33 | 33/33 | 0 | answer + 严格 EA |
| 回归 30 题 | 30/30 = 1.0000 | 30/30 = 1.0000 | 0 | Q 系列 30 题 |
| 多轮 Turn1 | 3/3 = 1.0000 | 3/3 = 1.0000 | 0 | C5B001/C5B016/C5B031 Turn1 |
| 多轮 Final | 3/3 = 1.0000 | 3/3 = 1.0000 | 0 | 同上 Final |
| 执行错误（graph/exec 去重） | 1（C5B004） | 1（C5B004） | 0 | `any_graph_error` / `any_predicted_exec_error`；基线既有 schema_linking |
| 违规执行 | 0 | 0 | 0 | expected clarify/no_data/non_sql 却执行 SQL |
| Token / query（in/out/total 均值） | 774.2 / 33.3 / 807.5 | 774.2 / 33.5 / 807.8 | +0.0 / +0.2 / +0.3 | cl100k_base 代理口径，仅相对比较 |
| 延迟 P50 / P95 / P99 (ms) | 1118.6 / 2183.7 / 3573.2 | 1156.0 / 2515.4 / 3585.8 | +37.4 / +331.7 / +12.6 | 日程延迟，非确定性 |
| 逐题 diff（60 题字段级） | — | — | **0 题差异** | 对 `failure_type/final_behavior/behavior_ok/strict_ea/semantic_ea/executed_sql/forbidden_execution_turns/any_predicted_exec_error` 逐题比对 |

**结论**：D0-1（no_data 值绑定）与 D0-2（clarify 过/欠触发）两项修复后，**dev60 逐题结果与基线完全一致**——无回退、无新增执行错误、无违规执行；本轮收益只在定向探针（见 4.2），dev 分项未见提升（基线本身已 0.95/0.9667，剩余 2 题为基线既有 schema_linking 与默认口径问题，本轮未动）。

---

## 4.2 两个修复点的探针结果

修复前 = `eval/reports/d0_probes_d0_baseline_20261029_121113`；修复后 = `eval/reports/d0_probes_d0_round1_final_20261029_125110`。两套探针合计 25 条（计分 23，record_only 2）。

### 4.2.1 分 suite

| suite | 条数 | 修复前（通过/计分） | 修复后（通过/计分） | 变化 |
| --- | --- | --- | --- | --- |
| no_data（`D0_no_data_probes.jsonl`） | 13（1 record_only） | 7/12 = 0.5833 | **12/12 = 1.0000** | +5 |
| clarify（`D0_clarify_probes.jsonl`） | 12（1 record_only） | 5/11 = 0.4545 | **10/11 = 0.9091** | +5 |
| 合计（all） | 25（2 record_only） | 12/23 = 0.5217 | **22/23 = 0.9565** | +10 |

### 4.2.2 分 direction

| direction | 条数 | 修复前（通过/计分） | 修复后（通过/计分） | 失败 id（本轮） |
| --- | --- | --- | --- | --- |
| no_data | 13（1 record_only） | 7/12 | **12/12** | 无 |
| over_trigger | 4 | 1/4 | **4/4** | 无 |
| under_trigger | 4 | 3/4 | **4/4** | 无 |
| turn2_repeat | 2 | 0/2 | **1/2** | `cl_turn2_1` |
| answer_guard | 1 | 1/1 | **1/1** | 无 |
| record_only | 1 | 0/0（不计分） | 0/0（不计分） | 无 |

### 4.2.3 明确数字回答

- **no_data 探针：7/12 → 12/12**（全部 6 条“取值不存在”题均为 `behavior=no_data`、`executed_sql=N`；4 条绑定/别名题、1 条正常聚合题保持 answer）。
- **clarify over_trigger：1/4 → 4/4**（`cl_over_1/2/4` 由 clarify 翻为 default，`cl_over_3` 保持 default）。
- **clarify under_trigger：3/4 → 4/4**（`cl_under_1` 由 no_data 翻为 clarify，无执行）。
- **clarify turn2_repeat：0/2 → 1/2**（`cl_turn2_2`（“再算一次”）转 answer 并执行；`cl_turn2_1`（“这样呢”）**本轮失败**）。
- **record_only 2 条**：`cl_record_greeting`（你好呀。）修复前后均为 **clarify**，**本轮未修**；`nd_dim_without_fact`（Instant Pot 多功能电压力锅）修复前后均为 answer（不计分）。

### 4.2.4 `cl_turn2_1` 失败归因（只记录，不修）

| 项 | 值 |
| --- | --- |
| 探针 | `cl_turn2_1`：`各品牌 2025 年 1 月的销售额` ⇢ `这样呢` |
| 期望 | behavior=answer |
| 实际 | behavior=**non_sql**、`sql=""`、`executed_sql=false`、message=“我无法把这个问题转换为可执行 SQL，请补充指标/时间/维度。” |
| 阶段序列 | 行为路由 → … → 生成SQL → **SQL输出守卫**（止于守卫） |
| 直接原因 | `generate_sql` 本轮把**中文说明文本**写入 `sql` 字段（日志原文：“当前问题‘这样呢’缺少明确的查询意图…”），`sql_output_guard` 结构判定非 SELECT/WITH → 置 `behavior=non_sql` |
| 性质 | LLM 输出非确定性 + 守卫改写行为态，**不是代码回归**；同一探针 12:43（`d0_probes_d0_after_clarify_20261029_124300`）为 answer 通过 |
| 安全影响 | **未执行 SQL、未违规执行**；坏处是把“本应 answer 的多轮接力”标成 non_sql（行为符合率失真） |

> 该现象同时证明：`sql_output_guard` 的**拦截本身有效**（拦住了中文说明被当 SQL 执行，对应 C5B005 类缺陷的“执行”风险已被阻断），但它把行为态改成 `non_sql`，与“answer 题的后续轮”冲突——属 4.3 第 2、3 项的已知边界，本轮不改。

---

## 4.3 剩余三项状态（写死“未做”）

| # | 项 | 状态 | 现状 | 风险 | 建议进入哪一轮 |
| --- | --- | --- | --- | --- | --- |
| 1 | 寒暄 / non-SQL 识别 | **未做** | 规则表（`_NON_SQL_RES`）未覆盖寒暄；探针 `cl_record_greeting`（“你好呀。”）修复前后均判 **clarify**，会回一句“请明确要看的指标…” | 用户打招呼被当成查询需求，体验错误；也可能被误当作 clarification 计入行为指标 | D0 第二轮（意图覆盖类，低风险、可独立回归） |
| 2 | 非 SELECT 文本拦截 | **未做**（`sql_output_guard` 本轮零改动，sha `1801a8f8…3742` = d0_start） | 拦截能力**存在**（`cl_turn2_1` 实测拦住了中文说明），但行为被硬改为 `non_sql`，未区分“模型拒绝生成”与“真非 SQL 输入”；C5B005 类缺陷（中文说明被当 SQL 执行）本轮**未修** | 正常多轮接力被标成 non_sql（行为符合率失真）；守卫报文统一模板，用户无法区分原因 | D0 第二轮（与第 3 项同属“执行安全”，建议同轮） |
| 3 | 行为态禁执行硬约束 | **未做** | 本轮只保证**违规执行不上升**（dev 0 轮、探针 0 轮）；无图级别统一安全网，clarify/no_data/non_sql 仍依赖各节点自觉返回空 SQL | 规则漏判（pattern/gazetteer 边界）时仍有执行风险；无最后一道兜底 | D0 第二轮（应**最先**做，早于更多规则改动） |

---

## 4.4 泛化风险声明

1. **dev60 行为题样本极少**：no_data 7 题、clarify 8 题、default 8 题；单题权重 **12.5–14.3pp**，一题翻转即可改变分项结论（default 6/8 与 7/8 之间只差 1 题）。
2. **holdout 已全部消耗且只读**：C5 holdout30（`c5_holdout_20261029_114138`）、B5 holdout20、C4 holdout40 均已一次性消耗，不可复用、不可调参。**本轮零 holdout → 泛化未验证**。
3. **修复后 dev 分项不降 ≠ 泛化通过**：本轮 dev60 与基线逐题一致，只能说明“没有回退”，不能说明规则在未见问题上成立。
4. **探针是人工构造的定向集，覆盖有限**：pattern/gazetteer 精度边界（`东南亚` 命中 `东南`、≥3 字符 ASCII token）、省份简称规范化、跨表维度组合（`brand + member_level`）、商品别名/错别字均未覆盖；探针本身也不稳定（见 4.2.4 的 `cl_turn2_1`）。
5. **D 阶段唯一泛化信号**：必须用每日 12 条 smoke + 真实流量；任何“再次跑 holdout 以验证”的做法都被协议禁止。

---

## 4.5 建议（三选一）

**建议：进入 D0 第二轮（修剩余三项），再进 D。**

- 支持 1：剩余三项里 **行为态禁执行硬约束** 与 **非 SELECT 文本拦截** 都是执行安全网；本轮已观测到“守卫拦住了中文说明、但把行为态改坏”的边界（`cl_turn2_1`），这类问题应在 D 之前收敛，否则 D 真实流量里会以“行为不符合率/无效澄清”形式持续出现。
- 支持 2：dev60 已与基线完全一致（无回退、执行错误 1 为基线既有、违规执行 0），说明 D0-1/D0-2 的改动**没有引入技术债**，继续在同一基线上做一轮小改动的成本与风险都低；且 D smoke 设计已在 `D1_BEHAVIOR_DELIVERY.md` §3 成型，第二轮可直接固化。
- 反对 1：三项都属于“概率性漏判”，dev 与探针已无暴露面（探针 22/23），继续修可能只增加规则复杂度而不改善可测指标；直接进 D 把三项作为 D1 修复项，可更早拿到真实流量信号。
- 反对 2：当前 `cl_turn2_1` 存在**同码不同结果**（12:43 pass / 12:51 fail），说明评测本身有噪声；若不在第二轮先定义“探针重复运行 + 二次判定”口径，D smoke 的结论同样会飘。

---

## 4.6 缺口审计

### 4.6.1 本段遗漏了什么

- **探针稳定性口径缺失**：同一探针集在 12:43 与 12:51 两次运行结果不同（`cl_turn2_1`：answer → non_sql），本轮只跑 1 次，未定义“重试/多数票/固定温度”的判定规则；这意味着探针通过率本身有 ±1 条的噪声。
- **未量化“守卫拦对但标错”的比例**：`sql_output_guard` 把 LLM 拒绝文本标成 non_sql，属“拦得对、判得不对”；本轮只记录单例，未统计其出现频率与对行为符合率的影响幅度。
- **D smoke 未执行**：本轮零 holdout 后，唯一泛化信号是 smoke；现有 12 条只在文档中设计，未跑过一次真实链路。
- **未做的三项仍未做**：与 D0-round1 任务边界一致，但导致 dev 指标停在 0.95/0.9667，剩余 2 题（C5B004/C5B014）也未归因到“行为层”还是“SQL 层”。

### 4.6.2 建议新增 / 插入阶段

| 建议阶段 | 解决哪个具体风险 | 建议内容 |
| --- | --- | --- |
| **D0.5 行为态禁执行硬约束** | 规则漏判时仍可能执行 SQL（无图级安全网） | 在 `route_after_behavior` / `validate_sql` 前统一断言：behavior ∈ {clarify,no_data,non_sql} → 不得进入 `validate_sql/execute_sql`；与规则修复解耦 |
| **D0.5 探针稳定性（重复运行口径）** | 同码不同结果导致结论飘（`cl_turn2_1`） | 每条探针跑 2 次取一致结果，或对 LLM 相关探针固定 temperature=0 并记录不一致率；不一致的探针单列为“不稳定” |
| **D1 每日 smoke 固化** | 零 holdout 后无泛化信号 | 固化 `D1_BEHAVIOR_DELIVERY.md` §3 的 12 条 ids，作为每日门槛；不新增 holdout |

### 4.6.3 可复现证据

- **证据 A（探针不稳定）**：`.venv\Scripts\python.exe eval\run_probes_D0.py --suite all --es-url http://localhost:9080 --tag d0_round1_final` → `cl_turn2_1` behavior=`non_sql`、`executed_sql=false`；同一探针在 `--tag d0_after_clarify`（12:43）为 `answer`。指标变化：turn2_repeat 由 2/2 降为 1/2，总通过率 23/23（若稳定）→ 22/23 = 0.9565。
- **证据 B（dev 无回退）**：对 `c5_dev_20261029_113812.json` 与 `d0_dev_20261029_125017.json` 逐题比对 60 题字段（`failure_type/final_behavior/behavior_ok/strict_ea/semantic_ea/executed_sql/forbidden_execution_turns/any_predicted_exec_error`）→ **0 题差异**（仅 Token/P99 有非确定性波动：807.5→807.8 / 3573.2→3585.8ms）。
- **证据 C（未碰 holdout）**：`eval/reports/` 中 2026-10-29 12:00 之后新增文件共 26 个，文件名全部为 `d0_*` / `repro_*`，**无任何 `c5_holdout*` / `b_holdout*` / `c_holdout*`**；最后一份 `c5_holdout` 为 11:41:38（C5-3 既有）。

### 4.6.4 四个特别判断

| 判断 | 结论 | 理由 |
| --- | --- | --- |
| 是否需在下一轮前先做“行为态禁执行”硬约束？ | **需要** | 本轮 0 违规执行靠的是规则命中（no_data 12/12、clarify 10/11），规则边界（pattern/gazetteer、LLM 抖动）一旦漏判就没有兜底；硬约束是唯一与规则解耦的安全网，应最先做 |
| 是否需第二人复核探针？ | **需要** | 已出现同码不同结果（`cl_turn2_1`），且历史上出现过“探针期望与 dev 标注冲突”（`cl_over_*` 期望 default vs C5B016/C5B018 标注 clarify）；探针期望与 flaky 判定不应由单人改动变绿 |
| 剩余三项是否拆两轮？ | **建议拆两轮** | 第一轮：行为态禁执行 + 非 SELECT 文本拦截（同属执行安全，可一起验证“拦截但不改坏行为态”）；第二轮：寒暄/non-SQL 识别（意图覆盖，风险低、可独立回归） |
| D smoke 是否应在本轮先设计？ | **是（已设计，未运行）** | `D1_BEHAVIOR_DELIVERY.md` §3 已给出 12 条 smoke（default×2 / clarify×2 / no_data×2 / non_sql×2 / answer×2 / 非 SQL 不误杀×2）与通过标准；本轮不新增、不运行，下一轮直接固化执行 |

---

## 4.7 本轮改动清单（附 sha256）

本轮（D0-round1，含 D0-1/D0-2/D0-3）新增/修改文件与实测 sha256：

### 4.7.1 `app/`（行为层）

| 文件 | 类型 | sha256 | 与 d0_start 对比 |
| --- | --- | --- | --- |
| `app/agent/entity_values.py` | 新增（D0-1） | `b7e740bfa1a568a80424a6841c9d2593c10e36349ab708392eda0492fe935b66` | 新增 |
| `app/agent/nodes/sql_value_binding_guard.py` | 新增（D0-1） | `6eb0f2551a820ff090e808c0c92756a6b22dbc7d489089a29ef352ee72c60691` | 新增 |
| `app/agent/nodes/behavior_router.py` | 修改（D0-1/D0-2） | `98f990f4d8de6032b48c2ba926c411cb682ee525532be0bfe7b5ee5bd3797c9b` | 变 |
| `app/agent/nodes/no_data_check.py` | 修改（D0-1） | `f3d55cf1fbb2c3386fe9832ba3386c19aef343a20b2d42f4bb82bf7247f5fdf2` | 变 |
| `app/agent/graph.py` | 修改（D0-1） | `0ad104f7eff821922096a16ce30a6e47e196b342dfae4e1e19c3d72822ee22cf` | 变 |
| `app/agent/state.py` | 修改（D0-1） | `3fd4616085d3b6fdcf2089beb850d04ee775377e13fbf829eade9053b88e3189` | 变 |
| `app/repositories/mysql/dw_mysql_repository.py` | 修改（D0-1） | `deed73c72b938738b2aa5a4830f8a3c841cb30334bdcc9bc7b98b08e12c08446` | 变 |
| `app/agent/nodes/sql_output_guard.py` | **未改** | `1801a8f8a6681756491696a50ade472c5fe13dc823f8bdda7a390fa400d63742` | 未变 |
| `app/agent/nodes/generate_sql.py` | **未改** | `a8ac0549fb7d298f9eac3ec07854ff3bc603527ad690b6ed8ff6e82816755697` | 未变 |

### 4.7.2 `prompts/`

| 文件 | 类型 | sha256 | 与 d0_start 对比 |
| --- | --- | --- | --- |
| `prompts/repair_value_binding.prompt` | 新增（D0-1） | `12d84fa63d3247664cce94d1cb6c5b64a73958b8c928487f2c63c0f2c32a400d` | 新增 |
| `prompts/behavior_router.prompt` | **冻结，未改** | `43c88063763e1afc087247cbd648ed4a0275a3a2780300dc7c1286c82fc2a687` | 未变 |
| `prompts/generate_sql.prompt` | **冻结，未改** | `56f4c198fcc93a43092e2a881ed2a3494e6e332c8c2cc1a17273c059fcf8062a` | 未变 |

### 4.7.3 `eval/` 新增与改动资产

| 文件 | 类型 | sha256 |
| --- | --- | --- |
| `eval/run_probes_D0.py` | 新增（探针 runner） | `8e755bee5a1a1b9fb2da798179fa034ec4a35485c28bc105367b2307d59f1a74` |
| `eval/make_d0_subset.py` | 新增（53 题子集） | `8a3cbfed56c8d259347d117a3ed983cc71228d5b80c599f02c7f07a7128747f8` |
| `eval/probes/D0_no_data_probes.jsonl` | 新增（13 条） | `207d7be4c8b77b561abb521dc20f2e41465f4c13f8e1f498c2fa2a495a685164` |
| `eval/probes/D0_clarify_probes.jsonl` | 新增（12 条） | `abed7cf501a16794662ab48b937d1b1312645d2a1edd5e91d819b433ceb05e9d` |
| `eval/repro_no_data_binding.py` | 新增 | `8a5dacfc45701950146319eaa8ba0523b712ae3f783ff6e5cdc1bd75f2e2e6dd` |
| `eval/repro_clarify_overtrigger.py` | 新增 | `548b0fb429d9e05b48269e704ede2805ddfc8215fedc4bb51110efb850dfd1cb` |
| `eval/test_behavior_layer.py` | 修改（65 用例） | `f1d901189abd1bd7372fefa56910eb017304a81a6bcf414d6fd411ed672a32c1` |
| `eval/D0_BOOT_CHECK.md` | 新增 | `6f8ad7ed8867170fbddd18df16f59e5c8d05f31ec908235286bc81c040375858` |
| `eval/D0_FIX_PROTOCOL.md` | 新增 | `f2044e66dde49723439ec1f31d62e27d7693ae46bdecd57248889efdeaf4c46f` |
| `eval/D0_NO_DATA_FIX.md` | 新增 | `48c6981738cd86944b9f86ce0278f005b8291e135ff896e2d5591b26da2dce33` |
| `eval/D0_CLARIFY_FIX.md` | 新增 | `9bcebc9575cd822396bb08cf2cae04db825d961e371a596ad65a5abe2c7d677e` |
| `eval/D0_ROUND1_LOCK.json` | 新增 | `0b8218f9beabb88ef4df9396f0d200f9c460089100c4e73f748ef672e1ca3ed6`（D0-3 更新前） |
| `eval/D1_BEHAVIOR_DELIVERY.md` | 修改（D0-3 追加一节） | `9c273e8b9ea1fb113f3bb2c2fa2092c5e09abc7902bc579e9e9a9e78ca29ea95`（追加前） |
| `eval/D0_ROUND1_SUMMARY.md` | 新增（本文件） | 由 `D0_ROUND1_LOCK.json` 的 `d0_round1_end_sha256` 记录（避免自引用） |
| `eval/reports/d0_dev_20261029_125017.json` | 新增（dev60） | `c71bc34a68be2e0c79b9235286d0071be970039518783426e813a6fbe129a75e` |
| `eval/reports/d0_dev_20261029_125017.md` | 新增（dev60） | `dffce49fbcde8ed9e45f5283ba902dc84daa388ba4aafff872871b8746b0aaad` |
| `eval/reports/d0_probes_d0_round1_final_20261029_125110.json` | 新增（探针） | `00a553b756c0fb65e18ca6e2ac056798330dc618270b882ec64674cb00f45ba1` |
| `eval/reports/d0_probes_d0_round1_final_20261029_125110.md` | 新增（探针） | `7c2edbf21e395f48340a1b2ef6959288cb5b0e65c2438d03530a8d13d8b0707d` |

> `D0_ROUND1_LOCK.json` 与 `D1_BEHAVIOR_DELIVERY.md` 在 D0-3 内部被更新，上表 sha 为**更新前**快照；更新后 sha 见 lock 的 `d0_round1_end_sha256`。

### 4.7.4 冻结文件 sha 未变声明

| 冻结文件 | 实测 sha256 | C5 锁记录 | 一致 |
| --- | --- | --- | --- |
| `eval/dataset/nl2sql_C5.jsonl` | `80f937d7c136fb6a2a9bfedb3749a595b7d27bcfe8ce45d43460dcb61432b30c` | 同值 | 是 |
| `eval/split_C5_dev_holdout.json` | `075573fd0c7b3b7e5523b308a0052c7d9e96f3ec59285be030085a3da9f30514` | 同值 | 是 |
| `eval/run_eval_C5.py` | `3c6e46f4c00736faee6ca72a15aec95d85645a499a8c4c4816ab1a143e91ff35` | 同值 | 是 |
| `prompts/behavior_router.prompt` | `43c88063763e1afc087247cbd648ed4a0275a3a2780300dc7c1286c82fc2a687` | 同值 | 是 |
| `prompts/generate_sql.prompt` | `56f4c198fcc93a43092e2a881ed2a3494e6e332c8c2cc1a17273c059fcf8062a` | 同值 | 是 |
| `conf/app_config.yaml` | `49e186d9f817a01eac830addbb91b605943e84dfdd5acc6525eb88d12677ee7b` | 同值 | 是 |

**声明**：本轮未运行任何 holdout（`holdout_run=false`），未修改 `eval/run_eval_C5.py`、C5 数据集/split/协议/版本锁、`prompts/behavior_router.prompt`、`prompts/generate_sql.prompt`、`conf/app_config.yaml`、C5 holdout 报告；未进入 D（未写部署提示词、未部署、未动 session/checkpointer）。

---

## 附录：本轮时间线

| 时间 | 事件 | 产出 |
| --- | --- | --- |
| 12:07 | D0 Task 0 开工自检 | `eval/D0_BOOT_CHECK.md`、`eval/D0_ROUND1_LOCK.json` |
| 12:09 | D0 修复协议 | `eval/D0_FIX_PROTOCOL.md` |
| 12:11 | 探针基线（25 条） | `d0_probes_d0_baseline_20261029_121113` |
| 12:18–12:27 | D0-1 no_data 值绑定修复 + 复现 | `D0_NO_DATA_FIX.md`、`repro_no_data_binding_*` |
| 12:37–12:46 | D0-2 clarify 修复 + 复现 | `D0_CLARIFY_FIX.md`、`repro_clarify_*` |
| 12:49–12:50 | **D0-3 C5 dev60 全量（本轮唯一一次）** | `d0_dev_20261029_125017` |
| 12:50–12:51 | **D0-3 两套探针（本轮唯一一次）** | `d0_probes_d0_round1_final_20261029_125110` |
| 12:51+ | 收口：本报告 + `D1_BEHAVIOR_DELIVERY.md` 追加 + `D0_ROUND1_LOCK.json` 更新 | 本文件 |
