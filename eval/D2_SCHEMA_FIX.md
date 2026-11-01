# D2-3：schema 幻觉修复与 KNOWN_FAILS 缩表

本轮目标：修掉“模糊问句召回为空 / 只召回维表 → `generate_sql` 编造表名或把事实字段架在维表上”这一类
schema 幻觉，并据实缩表。全部结论来自真实跑图（无 holdout）。

| 项 | 结果 |
| --- | --- |
| 根因 | ① 模糊问句召回为空（字段/取值/指标三路全空）→ 上下文 0 张表；③ 只召回维表时 `add_context` 不补事实表；② 未参与（`skip_filter_table=True`）；④ 是 ③ 的下游表现 |
| 修法 | `add_context` 增加“星型模型核心补齐”：无 fact 表且（零召回 或 default 口径含事实级指标）时，从 meta 库补主事实表的核心列 + 已召回维表主键 |
| 单测 | 153 通过 / 153（基线 142 + 新增 11），0.23s，不依赖 LLM/DB |
| 探针（--repeat 2） | 稳定通过 38→**41** / 41（stable_fail 2→0，flaky 1→0），无新增 stable_fail |
| KNOWN_FAILS | 3 条 → **0 条**（cl_over_1 / cl_over_2 / fb_default 全部转 stable_pass） |
| dev60（1 次） | 严格 EA 0.9500→**0.9750**；行为 61/63→**62/63**；回归 30/30；违规 0；误拦 0；执行错误 1→0；C5B004 1054→ **EA 通过** |
| daily_gate（缩表后） | **GREEN**（exit 0，无红无黄，`unregistered` 空） |
| 新失败 | 无 |

---

## 1. 复现与证据（三题）

脚本：`eval/repro_d2_schema.py`（真实装配 `graph.astream`，逐节点落 values 快照）。

```
.venv\Scripts\python.exe eval\repro_d2_schema.py --expect before
.venv\Scripts\python.exe eval\repro_d2_schema.py --expect after
```

产物：`eval/reports/d2_repro_schema_before_20261029_161848.{json,md}`、
`eval/reports/d2_repro_schema_after_20261029_162340.{json,md}`。

### 1.1 修复前（before）

| 输入 | keywords | retrieved_columns / metrics | merge 后 table_infos | 喂给 generate_sql 的 schema | 最终 SQL | 执行 |
| --- | --- | --- | --- | --- | --- | --- |
| cl_over_1 `整体表现怎么样` | `整体表现怎么样/表现/整体` | `[]` / `[]` | `[]` | 空（0 字符，0 token） | `SELECT SUM(order_amount) ... FROM orders WHERE order_date BETWEEN '2025-01-01' AND '2025-03-31'` | **1146** `Table 'dw.orders' doesn't exist` |
| cl_over_2 `最近生意如何` | `最近生意如何/生意` | `[]` / `[]` | `[]` | 空（0 字符，0 token） | 同上（`FROM orders`） | **1146** |
| C5B004 `各品类卖得怎么样？` | `品类/各品类卖得怎么样？` | `dim_product.category`、`dim_product.brand` / `[]` | `[dim_product(dim): category, brand, product_id]` | 仅 `dim_product`，270 字符 / 152 token | `SELECT category, SUM(order_amount) AS sales_amount FROM dim_product GROUP BY category ORDER BY sales_amount DESC` | **1054** `Unknown column 'order_amount'` |

三条都落在 `behavior=default`，`default_assumption=销售额=SUM(order_amount)，时间=2025-01-01~2025-03-31`。
（`fb_default` 与 cl_over_1 同问句，走同一条证据链。）

### 1.2 修复后（after）

| 输入 | 上下文 table_infos（喂给 generate_sql） | schema | 最终 SQL | 执行 |
| --- | --- | --- | --- | --- |
| cl_over_1 | `fact_order(fact): date_id, order_amount`（补齐 reason=`empty_recall`） | 160 字符 / **86 token** | `SELECT SUM(order_amount) AS 销售额 FROM fact_order WHERE date_id BETWEEN 20250101 AND 20250331` | 通过，1 行（279159.5） |
| cl_over_2 | 同上 | 160 / 86 | 同上 | 通过，1 行 |
| C5B004 | `dim_product(dim): category, brand, product_id` + `fact_order(fact): date_id, product_id, order_amount`（reason=`default_assumption_fact_metric`） | 496 字符 / **271 token** | `SELECT dp.category, SUM(fo.order_amount) ... FROM fact_order fo JOIN dim_product dp ON fo.product_id = dp.product_id WHERE fo.date_id >= 20250101 AND fo.date_id <= 20250331 GROUP BY dp.category ORDER BY sales_amount DESC` | 通过，6 行；dev60 中该题 strict/semantic EA=True |

## 2. 根因结论（要证据，逐条判定）

- **① 召回为空（成立，主因）**：cl_over_1/cl_over_2 的 `retrieved_columns`、`retrieved_values`、`retrieved_metrics`
  全为空（`skip_keyword_extend=True` 下只拿原句 jieba 词去检索，`整体表现怎么样/生意` 与任何字段语义都不接近，
  `column_score_threshold=0.7` 直接过滤）。于是 `merge` 产出 `table_infos=[]`，`generate_sql` 的
  `schema_chars=0`，LLM 只能按默认口径里的 `order_amount` 猜表名，输出不存在的 `orders`/`order_date`。
- **② `filter_table_info` 丢掉 fact 表（未参与）**：当前配置 `ablation.skip_filter_table=true`，该节点直接透传
  （日志：`跳过 LLM 筛表 ... 全部召回表进入上下文: []`），C5B004 也是 `['dim_product']` 原样进入。
  所以本轮 3 条失败都不是筛表造成的；但该节点若启用仍可能删掉 fact 表，修复点放在它下游的
  `add_context` 可天然覆盖（见第 3 节）。
- **③ `add_context` 只拼维表（成立）**：C5B004 的 merge 结果是 `dim_product` 单表，`add_context` 原本只补
  日期/DB 信息，上下文里始终没有任何事实表结构。
- **④ schema 渲染缺事实表字段（③ 的下游）**：C5B004 的 schema 里没有 `order_amount`，LLM 把默认口径的
  `SUM(order_amount)` 硬套到唯一在场的 `dim_product` 上 → 1054。渲染器本身无缺陷（C5B004 的
  `category/brand/product_id` 三列渲染正常）。

## 3. 修复规则与通用性

代码：`app/agent/nodes/add_context.py`（新增 `has_fact_table / needs_fact_backfill / select_fact_columns /
build_fact_table_info / ensure_fact_core`）；`app/repositories/mysql/meta_mysql_repository.py` 新增
只读查询 `get_tables_by_role` / `get_columns_by_table_id`。

触发（纯规则，无题号/探针 id）：

1. 上下文（`filter_table_info` 之后）**没有 `role=fact` 表**；且
2. `table_infos` 为空（零召回兜底）**或** `default_assumption` 命中事实级指标词表
   （订单/销售额/金额/销量/件数/利润/收入/`order_amount`/`order_quantity`/`SUM(`/`COUNT(`）。

注入内容（只补星型核心，不做 schema 全量塞入）：

- 事实表：外键名 = 已召回维表主键名（join 键，如 `product_id`）+ 默认口径命中的度量列（如 `order_amount`）
  + 默认口径含时间线索时的时间外键（`date_id`，以列名/描述/别名含 date/日期/时间判定）；
  **不补**事实表主键、无关联维表的外键、未被口径引用的度量（`order_id/customer_id/region_id/order_quantity` 均不入 schema）。
- 已召回维表：仅在缺主键时补主键列（保证 join 键存在），不补其它列。
- 列集合全部来自 meta 库 `table_info/column_info`，交给现有 `render_schema`（`compact`, `max_examples=3`），
  不手写任何 SQL/schema 片段。

通用性论证：

- 判据是**角色与键的星型模型不变量**（`role=fact`、外键名=维表主键名、口径文本命中列名/别名），不是题面关键词，
  也没有出现 `cl_over_1/fb_default/C5B004` 之类分支条件；
- 多事实表时按“度量命中数最多 → 表 id 升序”选表，实测选择 `fact_order`（单测
  `test_fact_table_choice_prefers_metric_match`）；
- 补在 `add_context`（`filter_table_info`/`filter_metric_info` 之后、`generate_sql` 之前），因此将来启用 LLM 筛表
  把 fact 表筛掉时同样能补回（覆盖根因②）；
- 不触发时**原样返回**（连 `table_infos` 键都不回写），已有 answer 题的上下文零变化（见单测与 dev60 回归 30/30）。

## 4. Token 成本增量

cl100k 代理口径（与 `eval/metrics_util.count_tokens`、C5 报告 `schema_token` 同口径）：

| 场景 | 修复前 | 修复后 | 增量 |
| --- | --- | --- | --- |
| 零召回（cl_over_1/2） | 0 字符 / 0 token | 160 字符 / 86 token | **+86 token** |
| 只召回维表（C5B004） | 270 字符 / 152 token | 496 字符 / 271 token | **+119 token** |

两项都 ≤ **+120 token**（`test_token_increment_within_budget` 断言）。控制手段：注入列不带 `examples`；
外键列不带别名（描述“关联XX维度的外键”已足够写 join）；度量列保留别名（销售额/销量映射）。
dev60 全量平均 schema token 327.4→329.4（+2.0/题，只有 1 题触发补齐），`token_per_query` 807.3→782.2
（反而下降：不再有 1146/1054 导致的 3 轮校验+2 次纠错）。

## 5. 前后对照

### 5.1 探针（五套件 `--repeat 2`）

| 项 | 修复前（`d0_probes_d2_exec_choke_v3_20261029_161010`） | 修复后（`d0_probes_d2_schema_fix_20261029_162522`） |
| --- | --- | --- |
| 计分条数 | 41 | 41 |
| stable_pass | 38 | **41** |
| stable_fail | 2（cl_over_2、fb_default） | **0** |
| flaky | 1（cl_over_1） | **0** |
| stable_pass_rate | 0.95 | **1.0** |
| flaky_rate / 分档 | 0.0244 / 健康 | 0.0 / 健康 |
| 执行错误 id | 有（三条均 1146） | **无** |
| 各套件 | clarify 10/11、forbidden 5/6 | clarify 11/11、forbidden 6/6（其余套件全绿） |

> 注：任务书给的是“38/41 + 3 条 `KNOWN_FAILS`”，实际基线段 cl_over_1 落在 flaky（另两条 stable_fail）；
> 修复后三条都 stable_pass，缩表按实际结果执行。

### 5.2 KNOWN_FAILS 清单

修复前（`eval/daily_gate.py`）：

```text
cl_over_1  clarify     schema: dw.orders 不存在(1146)
cl_over_2  clarify     schema: dw.orders 不存在(1146)
fb_default forbidden   schema: dw.orders 不存在(1146)
```

修复后：`{}`（空）。

### 5.3 dev60（1 次，`--split C5_dev --es-url http://localhost:9080 --tag d2_schema_fix_dev`）

| 指标 | 修复前 `d2_exec_choke_v3_dev_20261029_161133` | 修复后 `d2_schema_fix_dev_20261029_162646` |
| --- | --- | --- |
| 完成/总数 | 59/60 | **60/60** |
| 严格 EA | 0.9500 | **0.9750** |
| 语义 EA | 0.9500 | **0.9750** |
| 行为逐轮 | 61/63（0.9683） | **62/63（0.9841）** |
| default 行为 | 6/8 | **7/8** |
| 回归 30 题 | EA 1.0 / 行为 30/30 | EA 1.0 / 行为 **30/30** |
| 违规执行 | 0 | 0 |
| 误拦（false_intercept / clarify over） | 0 / 0 | 0 / 0 |
| 守卫违规 / 误报 | 0 / 0 | 0 / 0 |
| graph/校验/执行错误轮 | 1 / 1 / 1 | **0 / 0 / 0** |
| 失败题 | C5B004（1054）、C5B014（EA 差异） | 仅 C5B014（EA 差异，旧有） |

**C5B004**：不再 1054/1064。SQL 变为 `fact_order JOIN dim_product` 的两表聚合，`strict_ea=True`、
`semantic_ea=True`，预测 6 行 / gold 6 行（数据集 `result_snapshot` 只展示前 5 行，非截断题）。
C5B014（`哪个大区的客户最活跃？`）是**既有失败**：生成的 SQL 多了 `LIMIT 1`（gold 返回 3 个大区），
与本轮 schema 补齐无关（其上下文本就含 `fact_order`，未触发补齐）。

## 6. 缩表记录

1. 先验证：修复后探针 41/41 stable_pass，三条目标探针全绿（第 5.1 节）。
2. 再缩表：`eval/daily_gate.py` 的 `KNOWN_FAILS` 由 3 条改为 `{}`（只删不增），并把终端摘要中
   硬编码的 `reason=schema: dw.orders 不存在(1146)` 改为不再打印（否则“登记 0 条”与旧原因自相矛盾）。
3. 缩表后立刻跑门禁：`daily_gate --tag d2_schema_shrink` →
   `eval/reports/daily_gate_20261029_162911.json`：**GREEN**（exit 0）；smoke 12/12；
   探针 41/41 stable_pass、stable_fail 0、flaky 0；`registered_hit=[]`、`unregistered=[]`、红/黄均为空。
   说明没有“未登记 stable_fail”导致红。

## 7. 新失败（如有）

**无**。本轮探针与 dev60 均未出现新的 stable_fail / 执行错误；`unregistered=[]`。
C5B014 是基线段即存在的默认口径 EA 差异，**不属于新失败、未入表**。

## 8. 未覆盖边界

- **别名表（表名≠表 id）**：`ensure_fact_core` 补维表主键时沿用 `merge_retrieved_info` 的约定
  （`table_infos.name` 当作 meta 表 id 去查主键）。当前 dw/meta 里 `table_info.id == name`，一旦出现
  `name=商品维度, id=dim_product` 这类别名表，维表主键补不到（事实表补齐不受影响）。
- **方言**：只在 MySQL 8.0.46 上验证；`render_schema` 与列选择不含方言逻辑，换 PG/Hive 需重新验证
  （尤其 `date_id` 的 int 日期区间写法）。
- **跨事实表/多事实表**：选表规则是“度量命中数最多 → id 升序”，若两个事实表都有 `order_amount`
  会稳定选 id 较小者，可能选错业务主题（例如“退款事实表”与“订单事实表”并列命中）；跨事实表 join 也不在补齐范围。
- **非度量幻觉**：补齐只保证“表/列真实存在”，不保证语义正确；如问“利润”而库里无 `profit` 列，
  LLM 仍可能编造列名（不在本轮 3 条失败内）。
- **filter 路径**：`skip_filter_table=false` 的组合未在本轮实测（消融开关不在允许改动范围），
  仅从代码顺序论证 `add_context` 位于 filter 下游可覆盖。

## 9. 缺口审计

**可复现证据 1（时间列依赖口径文本）**：

```
.venv\Scripts\python.exe -c "from eval.test_behavior_layer import D2_FACT_ORDER_COLUMNS, select_fact_columns; print([c.name for c in select_fact_columns(D2_FACT_ORDER_COLUMNS, [], '销售额=SUM(order_amount)')])"
```

输出 `['order_amount']`（无 `date_id`）。即：零召回时若 `default_assumption` 不含“时间/日期/年/月”线索，
不会补时间外键，SQL 可能缺少时间过滤（本轮 router 的默认口径恒带时间，故 3 条失败未暴露该边界）。

**可复现证据 2（别名表主键补不到）**：见第 8 节；桩仓库把 `key_columns_by_table['dim_product']=[]`
即可复现 `dim_key_columns={}`、schema 缺 `product_id`（单测 `test_dim_only_backfills_primary_key_not_all_columns`
只覆盖 id==name 的正常路径）。

**Q1：是否应把事实表保底做成全局策略？——不建议无条件全局。**
证据：本轮 dev60 只有 1 题（C5B004）真正需要补齐，平均 schema token 仅 +2.0/题；而 30 道回归题里
Q002/Q003/Q004/Q006/Q008/Q021 等只需维表，若全局注入 `fact_order` 会给每题白加约 +100~120 token
（按第 4 节单场景增量），并可能诱导 LLM 在这些题上做不必要的 fact 聚合。条件触发（零召回 or default
口径含事实指标）在“修 3 条 + 回归 30/30 + EA 0.975”上已足够，成本近乎为零。若未来新增“维表召回但需要
事实聚合”的题型，扩展触发词表即可，不需要全局塞入。

**Q2：缩表后若探针变差，是否应回滚？——不回滚“登记表”，而是先回滚修复代码。**
登记表只记录已知失败事实，拿它掩盖新失败会违反“只缩不扩”并让门禁失真。正确顺序是：
daily_gate 出现红（`unregistered` 非空）或某套件 flaky>0.05 → 先回滚本轮 `add_context` 星型补齐
（单点、无 schema 之外的写入，回退成本低）→ 重跑探针 + dev60；确认确实是“修复引入的退化”后再决定
是否永久回退。本轮缩表后 gate 为 GREEN、41/41 stable_pass、dev60 EA 0.975，因此不回滚。

---

## 附：产物与复跑命令

```powershell
$env:PYTHONIOENCODING='utf-8'
.venv\Scripts\python.exe eval\test_behavior_layer.py                 # 153 tests OK
.venv\Scripts\python.exe eval\repro_d2_schema.py --expect after      # 3/3 PASS
.venv\Scripts\python.exe eval\run_probes_D0.py --suite all --repeat 2 --tag d2_schema_fix
.venv\Scripts\python.exe eval\run_eval_C5.py --split C5_dev --es-url http://localhost:9080 --tag d2_schema_fix_dev
.venv\Scripts\python.exe eval\daily_gate.py --tag d2_schema_shrink   # GREEN
```

- 改动的应用代码：`app/agent/nodes/add_context.py`、`app/repositories/mysql/meta_mysql_repository.py`（只读查询）
- 评测侧：`eval/repro_d2_schema.py`（新增）、`eval/test_behavior_layer.py`（+11 例）、
  `eval/daily_gate.py`（仅 `KNOWN_FAILS` 缩表 + 摘要文案）
- 未改：`behavior_router.py`、`execute_sql.py`、`sql_output_guard.py`、`prompts/*`、`conf/app_config.yaml`、
  `eval/run_eval_C5.py`、`eval/run_probes_D0.py`、探针 jsonl、版本锁、C5 数据集/split、holdout 报告
- 全部运行 `holdout_run=false`，未运行任何 holdout
