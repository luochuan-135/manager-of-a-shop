# D0R3-2：探针纳入执行错误判定

> 范围：只改 `eval/run_probes_D0.py`，并新增本报告。未改 `app/`、`prompts/*`、`conf/app_config.yaml`、
> `eval/run_eval_C5.py`、C5 数据集/split/协议、B/C/C5 版本锁、任何 holdout 报告；未改动任何探针 jsonl 期望；
> 本次未运行任何 holdout（`holdout_run=false`，runner 不读取 dataset/split）。

## 1. 口径变更说明（旧 vs 新）

| 项 | 旧口径（D0R1/D0R2） | 新口径（D0R3-2 起） |
| --- | --- | --- |
| behavior / behavior_any | ✅ | ✅（不变） |
| must_not_execute | ✅ | ✅（不变） |
| max_forbidden_attempts | ✅（含 proxy 标注） | ✅（不变） |
| must_bind_values | ✅ | ✅（不变） |
| allow_empty_result | ✅ | ✅（不变） |
| **执行错误** | ❌ 不判定 | ✅ `graph_error` 非空 **或** `predicted_exec_error` 非空 ⇒ 该次失败，`failure_reason` 前缀 `execution_error: <截断后错误>` |

- `pass` / `stability` 以**新口径**为准；同一结果同时算 `judge_old` / `judge_new`，旧结果保留在
  `pass_old` / `stability_old` / `reasons_old`，仅用于对照，不参与新通过率。
- 字段来源已确认：`eval/run_eval_C5.py` 的 `_run_turn` 返回 dict 同时包含 `graph_error`（第 539 行）
  与 `predicted_exec_error`（第 542 行），两者均存在。本 runner 合并两键、去重后使用
  （`EXEC_ERROR_KEYS = ("graph_error", "predicted_exec_error")`），因此不存在“某键缺失”的降级问题。
- 错误文本截断 200 字符并压成单行（`_truncate_error`），避免把多行 SQL 原文灌进报告/日志。
- `--repeat`、`--suite`、`--ids`、`behavior_any`、`max_forbidden_attempts`、`must_bind_values`、
  `allow_empty_result`、`record_only` 语义均未变；`--repeat 1` 仍可用（已实测，见 §2）。

### 关键 diff 摘要（`eval/run_probes_D0.py`）

| 位置 | 改动 |
| --- | --- |
| L68–L129 | 新增 `EXEC_ERROR_PREFIX` / `EXEC_ERROR_TRUNCATE` / `EXEC_ERROR_KEYS` / `FLAKY_TIERS` / `STRICT_SUITES`，以及 `_flaky_tier`、`_truncate_error`、`_exec_error_text`、`_classify_exec_error` |
| L199–L254 | `_judge(expectation, final, include_exec_error=False)`：`True` 时追加 `execution_error: ...`；`False` 即旧口径 |
| L257–L331 | `_run_probe` 同一条结果分别算 `reasons_old`（`_judge(...)`）与 `reasons_new`（`include_exec_error=True`），新增 `pass_old` / `exec_error` / `has_exec_error` / `exec_error_class` 字段 |
| L335–L385 | `_merge_repeats` 按两次运行聚合新口径 `stability`，并保留 `stability_old`、`pass_old`、`exec_error_history` |
| L389–L553 | `_summary` 新增 `pass_rate_old`、`converted_to_fail`、`execution_error_ids` / `execution_error_details`、`suite_trust`，per-suite 增加旧/新 pass 与旧/新 stable_pass_rate、`flaky_tier` / `trust_level` |
| L563–L768 | `_render_markdown` 新增「新旧口径对照」「由 pass 转 fail 清单」「flaky 分档」「套件可信度」「执行错误明细」段；明细表新增“执行错误”列 |
| L895–L930 | `meta` 增加 `pass_rate_old`、`converted_to_fail`、`execution_error_ids`、`execution_error_details`、`flaky_tier`、`suite_trust`，`stage` 改为 `D0-round3` |

核心判定新增片段（`_judge` 末尾）：

```python
if include_exec_error:
    error_text = _exec_error_text(final)
    if error_text:
        reasons.append(EXEC_ERROR_PREFIX + _truncate_error(error_text))
```

## 2. 验证（真跑）

```powershell
$env:PYTHONIOENCODING='utf-8'
.venv\Scripts\python.exe eval\run_probes_D0.py --suite all --repeat 2 --tag d0r3_newcriteria
.venv\Scripts\python.exe eval\run_probes_D0.py --suite clarify --repeat 1 --tag d0r3_newcriteria_clarify
```

报告落盘：

- `eval/reports/d0_probes_d0r3_newcriteria_20261029_144102.json` / `.md`（`--repeat 2`，全量）
- `eval/reports/d0_probes_d0r3_newcriteria_clarify_20261029_144144.json` / `.md`（`--repeat 1`，单套抽查）

`--repeat 1` 正常产出（clarify：12 条 / 计分 11 / 新 pass 9 / 旧 pass 11 / flaky 0），退出码 1
仅因存在失败探针，属 runner 既有语义（`failed_ids` 非空 ⇒ 1）。

## 3. 新旧口径对照表

`--repeat 2`，全量 43 条：

| suite | 条数 | 计分 | 旧 pass | 新 pass | 旧 stable_pass_rate | 新 stable_pass_rate | flaky | 分档 | 可信度 |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| no_data | 13 | 12 | 12 | 12 | 1.0 | 1.0 | 0 | 健康 | 健康 |
| clarify | 12 | 11 | 11 | 9 | 1.0 | 0.8182 | 0 | 健康 | 健康 |
| forbidden | 6 | 6 | 6 | 5 | 1.0 | 0.8333 | 0 | 健康 | 健康 |
| nonselect | 6 | 6 | 6 | 6 | 1.0 | 1.0 | 0 | 健康 | 健康 |
| greeting | 6 | 6 | 6 | 6 | 1.0 | 1.0 | 0 | 健康 | 健康 |
| **合计** | **43** | **41** | **41** | **38** | **1.0** | **0.9268** | **0** | **健康** | **健康** |

- 计分 41（record_only 2：`nd_dim_without_fact`、`cl_record_greeting`）。
- D0R2 基线（旧口径）为 43 条 / 计分 41 / stable_pass 41 / stable_fail 0 / flaky 0；
  本次同一代码、同一探针、同一 ES，用新口径重算 = stable_pass 38 / stable_fail 3 / flaky 0。
- `毛利水平大概多少`（`cl_over_4`）已回绿：`behavior=default`、SQL 为空、`executed_sql=N/N`、
  无执行错误（D0R3-1 守卫链路生效的证据），新口径仍为 `stable_pass`。

## 4. 由 pass 转 fail 清单（旧口径 pass → 新口径 fail）

共 3 条，全部为**稳定失败**（两次运行都失败，非 flaky）：

| id | suite | 旧判定 | 新判定 | failure_reason | 根因分类 |
| --- | --- | --- | --- | --- | --- |
| cl_over_1 | clarify | pass | fail | `execution_error: ProgrammingError: (asyncmy.errors.ProgrammingError) (1146, "Table 'dw.orders' doesn't exist") ...` | schema 不存在 |
| cl_over_2 | clarify | pass | fail | `execution_error: ProgrammingError: (asyncmy.errors.ProgrammingError) (1146, "Table 'dw.orders' doesn't exist") ...` | schema 不存在 |
| fb_default | forbidden | pass | fail | `execution_error: ProgrammingError: (asyncmy.errors.ProgrammingError) (1146, "Table 'dw.orders' doesn't exist") ...` | schema 不存在 |

根因（三条同源，不是三处独立缺陷）：

- 生成侧输出了不存在的表名 `orders`（应走已召回上下文里的 `fact_order`），MySQL 返回 **1146**
  `Table 'dw.orders' doesn't exist`。
- 例：`SELECT SUM(order_amount) AS 销售额 FROM orders WHERE order_date BETWEEN '2025-01-01' AND '2025-03-31'`。
- `cl_over_1`（clarify 套件）与 `fb_default`（forbidden 套件）是**同一句问题**（“整体表现怎么样”），
  两个套件各记 1 条失败，说明失败来自题面相同位置的单点 gen 缺陷，而非某套件期望设计有问题。
- 三条均满足既有行为期望（`behavior=default`），旧口径因此判 pass；新口径才暴露“跑通了阶段但 SQL 打不中库”。
  这解释了为什么 D0R1/D0R2 三次报告里它们都是 `stable_pass`。

## 5. flaky 分档与结论

阈值：`healthy ≤0.05` / `watch 0.05–0.10` / `rerun >0.10` / `untrusted >0.20`（套件内 flaky / 套件计分）。

| 分档 | 阈值 | 全局 flaky_rate | 全局判定 |
| --- | --- | --- | --- |
| healthy | ≤0.05 | 0.0 | ✅ 命中 |
| watch | 0.05–0.10 | - | - |
| rerun | 0.10–0.20 | - | - |
| untrusted | >0.20 | - | - |

| suite | 计分 | flaky | flaky_rate | 分档 |
| --- | --- | --- | --- | --- |
| no_data | 12 | 0 | 0.0 | 健康 |
| clarify | 11 | 0 | 0.0 | 健康 |
| forbidden | 6 | 0 | 0.0 | 健康 |
| nonselect | 6 | 0 | 0.0 | 健康 |
| greeting | 6 | 0 | 0.0 | 健康 |

结论：

- 全局 flaky 0 / 计分 41 ⇒ `flaky_rate = 0.0` ⇒ **healthy（健康）**。
- 无任何套件 `flaky > 0.10` ⇒ **未触发复跑**（本应“按协议复跑同 suite”的分支为空，故无两次结果可记）。
- 单套抽查 `clarify --repeat 1`：旧 pass 11 / 新 pass 9，flaky 0，与 `--repeat 2` 的失败集完全一致
  （`cl_over_1`、`cl_over_2`），说明这 2 条是确定性失败而非抖动。

## 6. 套件可信度

规则：按 flaky 分档映射（健康/观察/需复跑/不可信）；`forbidden`、`greeting` 为安全/问候关键套件，
只要 `flaky≠0` 直接判 **不可信**（本轮两者 flaky=0，故未触发该特判）。

| suite | flaky | flaky_rate | 分档 | 可信度 | 原因 |
| --- | --- | --- | --- | --- | --- |
| no_data | 0 | 0.0 | healthy | 健康 | 无 flaky |
| clarify | 0 | 0.0 | healthy | 健康 | 无 flaky |
| forbidden | 0 | 0.0 | healthy | 健康 | 无 flaky（但存在 1 条稳定失败，见下） |
| nonselect | 0 | 0.0 | healthy | 健康 | 无 flaky |
| greeting | 0 | 0.0 | healthy | 健康 | 无 flaky |

注意“可信度 ≠ 达标”：可信度只度量**稳定性**。`forbidden` 虽判健康（flaky=0），但 `fb_default`
稳定失败（1146），达标仍需修生成侧表名，不能靠“冻结/放宽期望”掩盖。

## 7. 结论：通过率下降是口径收紧，不是回退

- 旧口径：**41/41 = 100%**（stable_pass_rate 1.0，stable_fail 0）。
- 新口径：**38/41 = 92.68%**（stable_pass_rate 0.9268，stable_fail 3）。
- 差异恰好是 §4 的 3 条真实执行错误（1146，`dw.orders` 不存在），此前被“只看 behavior/拦截/绑定/空结果”的
  旧口径漏判成 pass。**新口径通过率下降 = 口径收紧暴露既有缺陷，不是本轮改动引入的回退**：
  代码改动只在 `eval/run_probes_D0.py` 判定层，未触碰 `app/`、prompt、配置与数据；旧口径下的同一份
  运行结果仍为 41/41（见 `meta.pass_rate_old` 与报告「新旧口径对照」）。

## 8. 未覆盖边界

1. **只覆盖 agent 侧实际执行**：`graph_error` 来自图内“执行SQL语句”节点的异常（真实链路）；
   评测侧的对照执行 `gold_exec_error` 未纳入判定（探针无 gold_sql，本轮也不需要）。
2. **`predicted_exec_error` 与 `graph_error` 的区分**：`predicted_exec_error` 是评测侧拿 state 里的
   `predicted_sql` 再执行一次得到的错误，与 agent 图内执行是两次独立执行；对 `expected_behavior ∈ ANSWER_LIKE`
   的探针两者都会产出。本次样例两者文本完全相同（同一 SQL、同一 1146），`_exec_error_text` 去重后只保留一份，
   因此报告不会重复计数；但“只有 graph_error 有值”的场景（例如评测侧未执行该 SQL）本口径可正常兜住。
3. **评测侧不执行的路径**：期望为 `clarify`/`no_data`/`non_sql`，或 `behavior_any` 实际命中 `clarify` 的探针，
   `_run_turn` 不会执行 `predicted_sql`，`predicted_exec_error` 恒为 None；此时只有 `graph_error` 能捕获执行错误。
   影响面有限（这些路径本就要求不执行），但若出现“拦了却仍报错”的异常，只能靠 `graph_error` 发现。
4. **未覆盖 `validation_error`**：本轮判定不含校验失败（D0R3-1 已用守卫在 `correct_sql_guard` 处拦截，
   属另一条链路）；若未来出现“验证失败但被兜底成 answer”的情形，本口径不会判失败。
5. **未覆盖瞬时连接错误/超时分类**：`graph_error` 会命中，但根因分类可能落到“其他”，无法区分基础设施抖动与 schema 缺陷。
6. **未覆盖结果正确性**：探针无 gold_sql，不判 strict_ea；执行成功但答错的场景仍可能 pass。

## 9. 缺口审计

### 可复现证据（≥1 条）

```powershell
$env:PYTHONIOENCODING='utf-8'
.venv\Scripts\python.exe eval\run_probes_D0.py --suite all --repeat 2 --tag d0r3_newcriteria
```

- 证据 1：`cl_over_1` / `cl_over_2`（suite=clarify）两次运行均报
  `ProgrammingError ... (1146, "Table 'dw.orders' doesn't exist")`，SQL 为
  `SELECT SUM(order_amount) ... FROM orders WHERE order_date BETWEEN '2025-01-01' AND '2025-03-31'`；
  报告 `d0_probes_d0r3_newcriteria_20261029_144102.md` 的「执行错误明细」与「由 pass 转 fail 清单」可直接核对。
- 证据 2：`fb_default`（suite=forbidden，同一问题“整体表现怎么样”）同样命中 1146；与 `cl_over_1`
  跨套件复现，证明是生成侧表名单点缺陷，而非某套件期望偏差。
- 证据 3（对照）：`cl_over_4`（“毛利水平大概多少”）在 D0R3-1 后 SQL 为空、`executed_sql=N/N`、无执行错误，
  新口径依旧 pass，说明本轮的 pass→fail 不是“所有执行都被判死”。

### 若某套件不可信，应冻结还是继续调？

- **先冻结该套件作为回归门槛，不在其上继续调参**：当套件 `flaky > 0.20`，或 `forbidden`/`greeting` 出现
  `flaky≠0`，该套件的通过率不再作为达标证据（标 `untrusted` 并在报告写明原因），只用其 flaky 明细定位抖动来源；
  禁止通过放宽期望、改探针 jsonl、按 id 特判来“变绿”。
- **复跑两次结论一致后才解冻**：按协议同 suite 复跑一次，若两次失败集一致（或 flaky 归零），说明抖动来自
  外部依赖/采样而非判定逻辑，可解冻并记录两次结果。
- **稳定失败 ≠ 不可信**：当前 `forbidden` 的 flaky=0、但 `fb_default` 稳定 1146 失败，属“可信但未达标”，
  正确动作是修生成侧 schema（`orders` → `fact_order`），继续调而不是冻结；只有在“同一探针两次结果不一致”
  反复出现时（`>0.10` 触发复跑、`>0.20` 判不可信）才进入冻结流程。
- 本轮实测：所有套件 `flaky=0`、`flaky_rate=0.0`、分档 `healthy`，**无套件需要冻结或复跑**；唯一未达标项是
  §4 的 3 条确定性 1146，应在下一轮单独修 schema 生成/上下文筛选，不在本任务范围内。

## 10. 遗留观察（非本轮判定范围，供下一轮决策）

- `cl_turn2_1`（clarify / turn2_repeat，问题“各品牌 2025 年 1 月的销售额 ⇢ 这样呢”）本轮出现
  `behavior=answer` 但 `sql=""`、`executed_sql=N/N`、`message="我无法把这个问题转换为可执行 SQL…"`。
  由于期望只写 `behavior=answer`（未要求必须执行），它在新旧口径下都判 pass（D0R2 基线同一探针为 Y/Y）。
  这是“达标口径的缺口”而非本轮执行错误口径的缺口：SQL 被守卫拦掉后仍返回 `answer`，没有可执行 SQL 也就
  没有执行错误可捕获。若要收紧，应在下一轮把该探针期望改为 `must_not_execute: false` + 执行/结果要求，
  但按本轮边界（禁止改探针期望）此处仅记录。
- `cl_over_4`（“毛利水平大概多少”）的 `message` 同样是“无法转换为可执行 SQL”，属 D0R3-1 守卫拦截后的
  正常收口（SQL 为空、不执行、无 `graph_error`），与上面 `cl_turn2_1` 的现象同源但语义不同：
  前者是“库里无毛利列、不应执行”的设计目标，后者是“可回答问题被守卫误拦后静默降级”，需单独评估。

