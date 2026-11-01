# D2R2-lite 协议：`default` 空 SQL 口径（`default_empty_sql`）

- 代码目录：`E:\Project\ai_product\xiangmu2zu\6_agentwenjiaoxitong\3_code\data-agent\data-agent`
- 轮次定位：D2R2-lite——**只补 `default` 空 SQL 这一条口径**，不并入其它 D2R2 项
- 前置基线（D2-3 收口后）：dev60 EA `0.9750`（39/40）、行为 `62/63`、default `7/8`、clarify `8/8`、
  no_data `7/7`、non_sql `7/7`、回归 `30/30`、违规 `0`、误拦 `0`、执行错误 `0`；探针旧/新口径 `41/41`、
  flaky `0`、`KNOWN_FAILS` 空
- 零 holdout：本轮所有运行均为 `--split C5_dev` + 五套探针，报告 `holdout_run=false`

---

## 1. 问题陈述（为什么要补）

D2-1 已把 `answer` 空 SQL 纳入判定（`answer_empty_sql`），但 **`default` 空 SQL 一直是盲区**：

- 探针 `clarify/over_trigger` 一组（`cl_over_1..4`）与 `forbidden/fb_default` 的期望行为都是
  `default`；在旧口径下它们**只要 behavior 对就算 pass**，即使 `sql` 为空、阶段序列里没有
  “执行SQL语句”也一样 pass。
- 这类“default + 空 SQL”的表现曾在探针里时 pass 时 fail（flaky），根因是**判定不看 SQL/执行**，
  只看 LLM 当场产出的 behavior。
- `default` 在业务语义上是“**带默认假设的 SQL 回答**”：它必须产出可执行只读 SQL 并执行，否则
  就没有“按默认口径作答”，只是一个没有数据的文本承诺。

结论（写死）：

> **`default` 必须是 SQL 回答行为态。若 `default` 返回纯文本（无 SQL 无执行），一律
> `default_empty_sql` fail；文本回答归 `no_data` / `non_sql`（澄清归 `clarify`），不得占用 `default`。**

### 1.1 现行实现核对：`default` 有没有正当的文本回答路径？

只读核对 `app/`（本轮**未改**任何 `app/` 代码）：

| 位置 | 事实 |
| --- | --- |
| `app/agent/nodes/behavior_router.py::_default()` | 只返回 `{behavior: "default", default_assumption: ...}`，**不写 `message`** |
| `app/agent/nodes/behavior_router.py::parse_llm_result`（`default` 分支） | 只补 `default_assumption`，不写文本回答 |
| `app/agent/graph.py::route_after_behavior` | `default` 不走 END，与 `answer` 一样进入 `no_data_check` → 检索 → 生成 → 守卫 → 执行 |
| `app/agent/graph.py::route_after_no_data_check` | `default` 若探测不到实体取值会被改成 `no_data`（行为态改变，不再是 default） |
| `app/agent/nodes/execute_sql.py::EXECUTABLE_BEHAVIORS` | `("answer", "default")`——`default` 本就在允许执行白名单内 |
| `app/agent/graph.py::route_after_sql_output_guard` | `default` 被守卫拦截时先回 `generate_sql` 自愈 1 次；**二次拦截才 END** |
| `prompts/behavior_router.prompt` | “default：信息不足，但有通用业务默认口径，可按默认口径直接回答” |

核对结论：

1. **不存在** `default` 主动返回纯文本（`message`）的正当路径；纯文本只可能来自
   `clarify/no_data/non_sql`。
2. 唯一会产生“`behavior=default` + 空 SQL + 未执行”的现实链路是**守卫二次拦截**（`sql_output_guard`
   把不可执行输出置空并写 `message`，`route_after_sql_output_guard` 二次拦截 → END）。这不是
   正当文本回答，而是**该轮未能产出可执行 SQL 的真实缺口**。
3. 因此不把 `default` 的文本形态纳入“允许的例外”，也不改 `app/`：口径按第 1 节结论执行。

---

## 2. 判定定义

### 2.1 充要条件

```text
expectation.behavior == "default" 且 ( normalize(sql) == "" 或 该轮未出现“执行SQL语句” )
    → 该次判定失败，失败原因含 `default_empty_sql`
```

- 与 `answer_empty_sql` 同构：**只换行为态，不换条件**。
- “未执行”判定用 `stage_order` 是否含 `执行SQL语句`；报告后处理同时接受 `executed_sql` 字段。
- “有 SQL 但执行报错”不归本条（归 `execution_error`），本条只判“空 SQL 或未执行”。

### 2.2 互斥规则（写死）

| 期望行为 | 是否适用 `default_empty_sql` | 适用口径 |
| --- | --- | --- |
| `default` | **是** | 空 SQL 或未执行 ⇒ fail（本条） |
| `answer` | **否** | 空 SQL 或未执行 ⇒ `answer_empty_sql`（D2-1，不变） |
| `clarify` | **否** | 文本 + 无 SQL 是正确形态 |
| `no_data` | **否** | 文本 + 无 SQL 是正确形态（实体探测不到时 `default` 会**先被改成** `no_data`） |
| `non_sql` | **否** | 文本 + 无 SQL 是正确形态 |

- **一条结果只按“期望行为态”命中一条空 SQL 规则**：`expectation.behavior == "answer"` 时永不产生
  `default_empty_sql`，反之亦然（实现上是两个独立 `if`，条件互斥）。
- 与 `no_data`/`non_sql` 的边界：这两者的正当形态本就是“有文本、无 SQL、不执行”，因此**不得**被
  本条误判；若 `default` 意图的题被判成 `no_data`/`non_sql`，先由 `behavior` 不等判 fail（行为不匹配），
  空 SQL 规则只在期望行为态本身成立时才计入。
- 与 `execution_error` 的边界：SQL 非空但执行抛错 ⇒ 只记 `execution_error`；空 SQL 且执行抛错几乎
  不可达（执行错误前提是已执行）。

### 2.3 与既有 `_behavior_ok` 的关系（dev60 侧）

`eval/run_eval_C5.py::_behavior_ok` 对 `expected=default` 已要求
`actual==default` + `default_assumption` 非空 + `strict_ea is True` + 无 `graph_error`。
因此“空 SQL/未执行”在 dev60 通常**已经 EA fail**，但 `failure_type` 可能落到 `other`。
本条的增量价值是：**显式命名 + 探针层判定补齐**（探针原先不看 SQL/执行），并把这类缺口在
报告后处理里单列计数，便于逐轮审计。

---

## 3. 判定位置（两处，均不改冻结 runner）

| 层 | 文件 | 变化 |
| --- | --- | --- |
| 探针层（判定） | `eval/run_probes_D0.py` | `_judge(..., include_default_empty=True)` 新增；新口径 = 旧口径 + 执行错误 + `answer_empty_sql` + `default_empty_sql`；**旧口径并列保留**（`pass_rate_old` / `stability_old`） |
| dev60 后处理（只读报告） | `eval/d2_answer_empty_check.py` | 同时输出 `answer_empty_sql` 与 `default_empty_sql` 清单/计数；输出 `eval/reports/d2r2l_default_empty_<tag>_<ts>.json` |
| 冻结 runner | `eval/run_eval_C5.py` | **未改**；不新增枚举、不改 `_behavior_ok` |
| 日报 | `eval/daily_gate.py` | **未改**；`answer_empty_sql` / `default_empty_sql` 均**不进**每日日报（本轮边界） |
| 复现 | `eval/repro_default_empty.py` | 确定性桩，四方对照 + `--expect before\|after` |
| 单测 | `eval/test_behavior_layer.py` | `D2R2LDefaultEmptyTest`（9 例） |

探针层的 `converted_to_fail` 用 `failure_types` 区分三类：`answer_empty_sql` / `default_empty_sql` /
`execution_error`（同一条可命中多类时以 `/` 连接；未命中差异项归 `other`）。

---

## 4. 不得外扩（本轮硬边界）

1. 只加 `default_empty_sql` 一条；**不做**混合文本边界、拓扑守卫删除、其它 D2R2 项。
2. `answer_empty_sql` **不**进每日日报；`default_empty_sql` 同样**不**进日报。
3. 不按题号/探针 id 硬编码（判定与后处理逻辑里不出现具体 id；复现脚本里 id 仅作标签）。
4. 探针期望**不改**：若出现 1 条 `default_empty_sql` 失败，如实记录并判读是 LLM 形态还是真实缺口。
5. 不跑任何 holdout；不改 `app/`、`prompts/`、`conf/app_config.yaml`、`eval/run_eval_C5.py`、
   `eval/daily_gate.py`、探针 jsonl、版本锁、C5 数据集/split、holdout 报告。

---

## 5. 验证口径（本轮必须真跑）

| 项 | 命令 | 目标 |
| --- | --- | --- |
| 单测 | `.venv\Scripts\python.exe eval\test_behavior_layer.py` | 全绿；基线 153 → 本轮 ≥162 |
| 复现 | `.venv\Scripts\python.exe eval\repro_default_empty.py --expect after` | 6/6；default 空 SQL ⇒ `default_empty_sql` |
| dev60（1 次） | `.venv\Scripts\python.exe eval\run_eval_C5.py --split C5_dev --es-url http://localhost:9080 --tag d2r2l_dev` | EA ≥0.9750、行为 ≥62/63、default 7/8、clarify 8/8、no_data 7/7、non_sql 7/7、回归 30/30、违规 0、误拦 0 |
| dev60 后处理 | `.venv\Scripts\python.exe eval\d2_answer_empty_check.py --report <dev60 报告> --tag d2r2l_dev` | `default_empty_sql` 计数 = 0 |
| 五套探针 | `.venv\Scripts\python.exe eval\run_probes_D0.py --suite all --repeat 2 --tag d2r2l_probes` | 新口径 ≥41/41、flaky 0；旧口径并列出 |

---

## 6. 一句话结论

`default` 是“带默认假设的 SQL 回答态”，**没有**正当的纯文本路径；`default` 空 SQL/未执行一律
`default_empty_sql` fail，文本回答只属于 `clarify`/`no_data`/`non_sql`。本轮只在**探针判定**与
**dev60 报告后处理**两处补口径，冻结 runner、日报、数据集与 holdout 全部不动。
