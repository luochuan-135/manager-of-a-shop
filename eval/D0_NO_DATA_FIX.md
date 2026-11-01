# D0-1：no_data 值绑定修复报告

- 日期：2026-10-29
- 阶段：D0-round1 / D0-1
- 范围：只修“问题里的显式实体取值未探测、未绑定导致错误结果报成功”这一项
- 约束遵守：未改 `eval/run_eval_C5.py`、`eval/dataset/nl2sql_C5.jsonl`、`eval/split_C5_dev_holdout.json`、`eval/C5_HOLDOUT_PROTOCOL.md`、版本锁、`prompts/behavior_router.prompt`、`prompts/generate_sql.prompt`、`conf/app_config.yaml`、`eval/reports/c5_holdout_*`；**未运行任何 holdout**（C5 holdout30 / B5 holdout20 / C4 holdout40 零运行）
- 复现/探针报告均写 `holdout_run=false`

---

## 1. 复现（修复前输出）

复现脚本：`eval/repro_no_data_binding.py`（三类：品牌 OPPO / 大区 西北 / 商品 Mate 70，均取自 `eval/probes/D0_no_data_probes.jsonl` 已有取值）。

修复前命令与输出（完整报告：`eval/reports/repro_no_data_binding_before_20261029_121843.md`）：

```text
.venv\Scripts\python.exe eval\repro_no_data_binding.py --expect before
[D0 repro] --expect before，共 3 条，ES=http://localhost:9080
  [品牌不存在] OPPO 手机 2025 年 1 月的销售额是多少
    behavior=answer executed_sql=True sql_contains_value=True row_count=1 control_row_count=1
    executed_sql_text=... WHERE p.brand = 'OPPO' AND d.year = 2025 AND d.month = 1
    result_row=销售额=None
    control_row=销售额=109030.5
  [大区不存在] 西北大区 2025 年 1 月的销售额
    behavior=answer executed_sql=True sql_contains_value=True row_count=1 control_row_count=1
    executed_sql_text=... WHERE dr.region_name = '西北' AND ...
    result_row=销售额=None
  [商品不存在] 华为 Mate 70 的销量
    behavior=answer executed_sql=True sql_contains_value=True row_count=1 control_row_count=1
    executed_sql_text=... WHERE product_name = '华为 Mate 70'
    result_row=销量=None
```

| id | 模式 | 取值 | behavior | executed_sql | SQL 含取值 | 结果行数 | 全量聚合行数 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| repro_brand_not_exist | 品牌不存在 | OPPO | answer | Y | Y | 1 | 1 |
| repro_region_not_exist | 大区不存在 | 西北 | answer | Y | Y | 1 | 1 |
| repro_product_not_exist | 商品不存在 | Mate 70 | answer | Y | Y | 1 | 1 |

**重要事实**：本机当前 LLM 对这三句**确实把取值写进了 WHERE**（`sql_contains_value=Y`），但取值在维表中不存在，执行结果是 `NULL`/空，仍然 `behavior=answer` 并报成功。因此“SQL 不含取值”的 before 断言不成立（脚本按规格保留该断言，故 before 3/3 判 fail）。真正的缺陷是**缺少维表存在性探测**：生成 SQL 是否绑定取值**不能**保证结果正确；holdout 缺陷题也是“SQL 绑定了不存在的取值，返回 NULL，报 answer”。这一点对协议假设构成修正，见 §6 缺口审计。

---

## 2. 根因证据链

### 2.1 值召回是否命中 —— 修复前：没有召回实体取值

修复前跑图日志（`value_recall` 召回键）：

| 问题 | 修复前 `value_recall` 召回 | 是否召回实体取值 |
| --- | --- | --- |
| OPPO 手机 2025 年 1 月的销售额是多少 | `dim_product.category.手机数码`、`dim_date.quarter.Q1` | **否**（无 OPPO） |
| 西北大区 2025 年 1 月的销售额 | `dim_date.quarter.Q1` | **否**（无 西北） |
| 华为 Mate 70 的销量 | `dim_product.brand.华为`、`dim_product.product_name.Mate 60 Pro` | 只召回 华为，**无 Mate 70** |

修复后 `extract_entity_candidates` 实测：

```text
OPPO 手机 2025 年 1 月的销售额是多少
-> [{"value":"OPPO","column_hint":null,"source":"pattern","confidence":"candidate"}]
西北大区 2025 年 1 月的销售额
-> [{"value":"西北","column_hint":"region_name","source":"gazetteer","confidence":"must_bind"}]
华为 Mate 70 的销量
-> [{"value":"华为","column_hint":"brand","source":"catalog","confidence":"must_bind"},
    {"value":"Mate 70","column_hint":null,"source":"pattern","confidence":"candidate"}]
```

### 2.2 `extract_probe` 是否产出 probe —— 修复前：关键取值拿不到 probe

- `_unknown_probe` 只认“品牌/品类(类目)/会员/客户/省·市·自治区”后缀或 ASCII 多词。
- `OPPO 手机…`：没有“品牌”后缀、没有 ASCII 多词 → `pre_route` 返回 `answer`，**无 `value_probe`**。
- `西北大区…`：大区不在 `_PROVINCE_SUFFIX_RE` 的省/市/自治区范围 → `answer`，**无 `value_probe`**。
- `华为 Mate 70…`：`_catalog_probe` 先命中目录里的 `华为` → 只产出 `value_probe={"brand","华为"}`；`Mate 70` **从未被探测**。

修复前跑图日志对此的直接证据：OPPO / 西北 的 stage 序列里**没有“维度值探测”**；Mate 70 的 stage 里有“维度值探测”，但日志是：

```text
no_data_check: 取值存在 column=brand, value=华为，继续 answer
```

即：只验证了存在的“华为”，缺失的“Mate 70”被跳过。

### 2.3 SQL 是否绑定 —— 修复前：绑定了，但“绑定 ≠ 正确”

见 §1：三条 SQL 都含取值字面量（Y），但执行结果 `NULL`，`behavior=answer`。因此本次缺陷不能靠“SQL 是否含取值”判定；必须在生成 SQL 之前做**维表存在性探测**。

### 2.4 `no_data_check` 是否拦截 —— 修复前：没机会拦或拦错值

- OPPO / 西北：`answer` 直接走 `extract_keywords`，**未进入 `no_data_check`**（stage 无“维度值探测”）。
- Mate 70：进入了，但只查 `华为` 并返回存在，**未查 Mate 70**，因此继续执行。
- 修复后：`entity_candidates` 全量进入 `no_data_check`，`dimension_value_exists_any` 对 8 个维表列逐一探测；任一为空即 `no_data` 且 `sql=""`。探针报告 (`d0_probes_d0_after_no_data_20261029_122517.md`) 显示 6 条 no_data 探针全部 `behavior=no_data`、`executed_sql=N`。

---

## 3. 修复设计

| 模块 | 改动 |
| --- | --- |
| `app/agent/entity_values.py`（新增） | `NEGATIVE_WORDS` / `REGION_GAZETTEER` / `INDUSTRY_NOUNS` / `TECH_STOPWORDS`；`extract_entity_candidates`（catalog → gazetteer → pattern，含省份简称、行业后缀切分、目录命中片段抑制、去重、负向/长度/纯数字过滤）；`check_value_binding`（大小写不敏感子串 + LIKE 去通配）；`render_binding_violation` |
| `app/repositories/mysql/dw_mysql_repository.py` | `dimension_value_exists_any(value)`：`DIMENSION_TARGETS` 白名单逐列 `lower(col)=lower(:value)` 参数化；`dimension_combination_exists(pairs)`：仅同一维表时拼 `where c1=:v1 and c2=:v2 ... limit 1`，跨表/无法判定返回 `None` |
| `app/agent/nodes/no_data_check.py` | 候选优先 `entity_candidates`，为空回退 `value_probe`；任一不存在 → `no_data + message + sql="" + intercept_reason="no_data: value_not_found:<value>"`；全部存在 → `bound_values`；同表 ≥2 值组合为空 → `value_combo_empty=True`（不判 no_data）；探测异常 → `probe_error` 并降级 answer；继续时保留 `default`、`needs_value_check` 归一为 `answer` |
| `app/agent/nodes/sql_value_binding_guard.py`（新增） | `bound_values`（或 must_bind 候选）→ `check_value_binding`；缺失 → **一次**修复（`repair_value_binding.prompt`）；修复后必须 SELECT/WITH 且绑定通过；仍失败 → `no_data + sql="" + intercept_reason="value_not_bound:<values>"`，绝不执行 |
| `prompts/repair_value_binding.prompt`（新增） | 中文指令：不得删除原过滤条件、不得改 ORDER BY、不得改指标口径，仅允许补 WHERE/HAVING（必要时补白名单内 JOIN） |
| `app/agent/graph.py` | `answer/default/needs_value_check → no_data_check`（clarify/no_data/non_sql → END 不变）；`sql_output_guard → value_binding_guard → validate_sql`；`route_after_value_binding`：no_data→END |
| `app/agent/state.py` | 新增 `entity_candidates`、`bound_values`、`value_combo_empty`、`probe_error`、`value_binding_missing/repaired/rejected` |
| `app/agent/nodes/behavior_router.py` | 仅**新增** `entity_candidates` 返回字段；`pre_route` 判定与 `value_probe` 原样保留 |

> 说明：`answer/default` 也进入 `no_data_check` 是为了让非 `needs_value_check` 的 answer 问题也能探测取值；探测通过后 `behavior` 保持原值（`default` 不会被覆盖）。这是本轮唯一一处路由扩展，`pre_route` 的 clarify/default/answer 判定未改。

---

## 4. 修复前后对照表

### 4.1 定向探针（`D0_no_data_probes.jsonl`，13 条，1 条 record_only）

| 指标 | 修复前（`d0_probes_d0_baseline_20261029_121113`） | 修复后（`d0_probes_d0_after_no_data_20261029_122517`） |
| --- | --- | --- |
| no_data 计分条数 | 12 | 12 |
| 通过 | 7 | **12** |
| 失败 | 5（全部 answer + 执行） | **0** |
| record_only | 1 | 1 |
| 通过率 | 7/12 = 0.5833 | **12/12 = 1.0000** |

### 4.2 C5 dev 子集（53 题 = 行为分项 23 + 回归 30；**非 holdout**）

基线由 `eval/reports/c5_dev_20261029_113812.json` 对同一 53 个 id 重算；修复后为 `eval/reports/d0_after_no_data_dev_20261029_122627.json`。

| 指标 | 修复前（同子集） | 修复后 |
| --- | --- | --- |
| no_data 分项 | 7/7 = 1.0000 | 7/7 = 1.0000 |
| clarify 分项 | 8/8 = 1.0000（over=0） | 8/8 = 1.0000（over=0） |
| default 分项 | 6/8 = 0.7500 | 6/8 = 0.7500 |
| answer 轮次 | 33/33 | 33/33 |
| 回归 30 题 | 30/30 = 1.0000 | 30/30 = 1.0000 |
| 行为符合（轮次） | 54/56 = 0.9643 | 54/56 = 0.9643 |
| 行为符合（题） | 51/53 = 0.9623 | 51/53 = 0.9623 |
| 严格/语义 EA | 39/41 = 0.9512 | 39/41 = 0.9512 |
| 执行错误（轮） | 1（C5B004） | 1（C5B004，未新增） |
| 违规执行（轮） | 0 | 0 |

结论：dev 行为分项与 30 题回归**与基线完全一致**，无新增退化、无新增执行错误、无违规执行；本轮收益体现在定向 no_data 探针（7/12 → 12/12）。

---

## 5. 失败清单与未覆盖边界

1. **复现脚本 before 断言与实测不符**：三条 SQL 均绑定了不存在取值并返回 NULL。按规格保留 `SQL 不含取值` 断言，因此 before 3/3 fail；这暴露的是“before 期望设计错误”，而不是实现失败。修复后 after 3/3 pass。
2. **C5B004（default）**：`Unknown column 'order_amount' in 'field list'`（SQL 在 `dim_product` 上聚合 `order_amount`）。修复前后均失败，属基线既有 schema_linking 问题，与本轮改动无关。
3. **C5B014（default）**：`behavior=default` 且默认口径非空，但严格 EA 不一致；修复前后均失败，属基线既有默认口径问题，本轮未动 default 仲裁。
4. **pattern 召回精度边界**：任意 ≥3 字符 ASCII token（如未来出现 `VIP`、`Q1` 之外的英文名）可能被当作候选，若库中不存在会误判 no_data；已排除 `TECH_STOPWORDS`、纯数字/单位、目录命中片段，但未做实体词性/白名单学习。
5. **gazetteer 子串风险**：`REGION_GAZETTEER` 直接子串匹配，`东南亚` 会命中 `东南`，可能误判 no_data。
6. **省份简称绑定**：问题说“广东”时候选规范化为库值“广东省”；若生成 SQL 用 `广东`，守卫会尝试修复或判定 `value_not_bound`。
7. **维度组合跨表**：`brand + member_level` 等跨表组合返回 `None`，本轮不做组合探测。
8. **精确匹配边界**：`dimension_value_exists_any` 是精确匹配（`lower(col)=lower(:value)`），不做前缀/模糊匹配；商品别名/错别字不在覆盖范围。
9. **性能**：每个候选最多 8 次维表查询；未做批量/缓存优化。
10. **泛化未验证**：本轮零 holdout，规则只在 dev 与 13 条定向探针上验证，不能声称泛化通过。

---

## 6. 缺口审计

### 6.1 本段遗漏了什么

- **复现假设不准确**：协议把缺陷描述为“取值没进 WHERE”，但实测 LLM 会主动绑定不存在的取值。缺的是“实体存在性探测”，而不是“绑定检查”。建议下一轮把复现脚本的 before 断言改为“behavior=answer + executed + （SQL 未绑定 或 结果为空/NULL）”，并在协议中记录该修正理由。
- **没有实体抽取精确率回归集**：本轮开发中实际出现过两次误召回（“买过手机数码”→“买过”、“看一下手机数码”→“看一下”），修复后 dev 才恢复 30/30；这说明需要一组“良性问句不得召回”的负向集。
- **没有行为态禁执行硬约束**：本轮 no_data 路径已不执行，但 `clarify` / `default 修复失败` 等状态仍依赖节点自觉返回空 SQL，缺少图级别的统一硬约束。
- **没有 D smoke**：真实流量的 12 条每日 smoke 未设计；dev 题量小（no_data 7 题），单题权重 14.3pp。

可复现证据：同一 dev 子集在两次运行中结果不同——
- `eval/reports/d0_after_no_data_dev_20261029_122352.json`：Q046 与 C5B001 因“买过/看一下”误召回被判 no_data，regression 29/30、default 5/8。
- `eval/reports/d0_after_no_data_dev_20261029_122627.json`：修复目录片段抑制与前置词裁剪后，regression 30/30、default 6/8，与基线一致。

### 6.2 建议新增阶段

1. **D0.5 实体抽取精确率探针**：负向集（正常聚合、含英文技术词、含行业名词但无品牌、含“东南亚/台港澳”类子串）+ 正向集（品牌/大区/商品/品类/会员等级/省份简称/大小写别名），单独统计 precision/recall。
2. **D1 行为态禁执行硬约束**：在图路由/执行前统一检查 `expected/actual ∈ {clarify,no_data,non_sql}` → 禁止进入 `validate_sql/execute_sql`，作为与规则修复解耦的安全网。
3. **D smoke（每日 12 条）**：固定抽样真实问题，覆盖 no_data / clarify / default / 正常聚合 / 多轮，作为唯一可观测的泛化信号。

### 6.3 四个问题的回答

- **是否需要先做“行为态禁执行”硬约束？** **需要，且建议紧随本轮之后。** 本轮已证明规则修复能消除 no_data 违规执行，但规则总有漏召回（pattern/gazetteer 边界）；硬约束是最后一道安全网，应早于更多规则改动。
- **是否需要第二人复核探针？** **需要。** 本轮 before 断言与实际缺陷形态不一致（SQL 已绑定但结果 NULL），说明探针期望本身需要独立复核；建议下一轮探针变更走双人复核，禁止单人改期望变绿。
- **剩余三项是否拆两轮？** **建议拆两轮**：第一轮做“行为态禁执行硬约束 + 非 SELECT 文本拦截”（都属于执行安全）；第二轮做“寒暄/non-SQL 扩展”（属意图覆盖，风险更低、可独立回归）。
- **D smoke 是否本轮先设计？** **建议本轮先设计、不运行 holdout**。本轮已零 holdout，后续泛化只能靠 smoke；设计成本低，越早固化越好。

---

## 7. 无题号硬编码说明（附 grep 证据）

本轮新增/修改的 `app/`、`prompts/` 与测试/复现脚本中不含 holdout 题号，也不含针对具体问句的特判。grep（在代码目录执行）：

```text
# 1) app / prompts 下不得出现 holdout 题号
Grep "C5B034|C5B039|C5B045" in {app,prompts}/**  -> No matches found

# 2) 新增/修改文件不得出现 holdout 题号或已暴露取值
Grep "C5B034|C5B039|C5B045|格力|东北|小米 14|小米14"
  in eval/test_behavior_layer.py, eval/repro_no_data_binding.py, prompts/*,
     app/agent/entity_values.py, app/agent/nodes/*.py,
     app/repositories/mysql/dw_mysql_repository.py
  -> No matches found
```

复现脚本的三条问题只来自探针集既有取值（OPPO / 西北 / Mate 70），没有按题号分支。

---

## 8. 改动文件清单

新增：
- `app/agent/entity_values.py`
- `app/agent/nodes/sql_value_binding_guard.py`
- `prompts/repair_value_binding.prompt`
- `eval/repro_no_data_binding.py`
- `eval/D0_NO_DATA_FIX.md`（本报告）

修改：
- `app/repositories/mysql/dw_mysql_repository.py`
- `app/agent/nodes/no_data_check.py`
- `app/agent/nodes/behavior_router.py`（仅新增 `entity_candidates` 返回）
- `app/agent/graph.py`
- `app/agent/state.py`
- `eval/test_behavior_layer.py`（追加 26 个用例，共 51 个；含路由期望更新）

未触碰：`eval/run_eval_C5.py`、`eval/dataset/nl2sql_C5.jsonl`、`eval/split_C5_dev_holdout.json`、`eval/C5_HOLDOUT_PROTOCOL.md`、`eval/C5_VERSION_LOCK.json`、`eval/B_VERSION_LOCK.json`、`eval/C_VERSION_LOCK.json`、`prompts/behavior_router.prompt`、`prompts/generate_sql.prompt`、`conf/app_config.yaml`、`eval/reports/c5_holdout_*`。

---

## 9. 验证命令与结果（复跑记录）

```text
$env:PYTHONIOENCODING='utf-8'
.venv\Scripts\python.exe eval\test_behavior_layer.py
  -> Ran 51 tests ... OK

.venv\Scripts\python.exe eval\repro_no_data_binding.py --expect before
  -> 通过 0/3（规格断言与实际缺陷形态不一致，见 §1；报告 repro_no_data_binding_before_20261029_121843.md）
.venv\Scripts\python.exe eval\repro_no_data_binding.py --expect after
  -> 通过 3/3（behavior=no_data、executed_sql=False、sql 为空）

.venv\Scripts\python.exe eval\run_probes_D0.py --suite no_data --tag d0_after_no_data
  -> 总数 13，通过 12，失败 0，record_only 1，通过率 1.0
     （报告 d0_probes_d0_after_no_data_20261029_122517.md）

.venv\Scripts\python.exe eval\make_d0_subset.py
  -> clarify=8，default=8，no_data=7；回归 30；合计 53
.venv\Scripts\python.exe eval\run_eval_C5.py --split C5_dev --es-url http://localhost:9080 \
  --ids <上述 53 个 ids> --tag d0_after_no_data_dev
  -> no_data 7/7；clarify 8/8（over=0）；default 6/8；回归 30/30；
     行为轮次 54/56=0.9643；严格 EA 39/41=0.9512；
     执行错误 1（C5B004，基线既有）；违规执行 0
     （报告 d0_after_no_data_dev_20261029_122627.md）
```
