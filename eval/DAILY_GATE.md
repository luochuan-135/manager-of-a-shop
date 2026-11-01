# 每日门禁（D1：零 holdout 下的每日泛化信号）

- 代码目录：`E:\Project\ai_product\xiangmu2zu\6_agentwenjiaoxitong\3_code\data-agent\data-agent`
- 脚本：`eval/daily_gate.py`；报告：`eval/reports/daily_gate_<ts>.json`
- 基线来源：`eval/D0R3_SUMMARY.md`（dev60 单次 + 探针两次 + D smoke 12/12）

---

## 1. 目的

holdout（B5 20 / C4 40 / C5 30）已全部消耗且**永久只读、零运行**，因此项目已没有“未见过数据”的泛化信号。
在这种约束下，**每日唯一可用的泛化/回归信号**是：

1. **固定 smoke 12 条**（行为四类 + 严格 EA + 非 SQL 不误杀的代表样本）；
2. **定向探针 43 条（计分 41）**，五套件：`no_data` / `clarify` / `forbidden` / `nonselect` / `greeting`，
   每条 `--repeat 2`，用**稳定性（stable_pass / stable_fail / flaky）**而非单次通过率判断。

目标是**每天一条命令回答三个问题**：

- 今天的行为/EA 有没有回退？
- 探针是否出现抖动（flaky）或新的稳定失败？
- 失败是不是“已知登记项”，有没有出现未登记的新失败？

> **口径声明**：门禁通过 ≠ 泛化通过。dev 与探针都是“见过/人造”的定向样本，只能证明**没有回退**，
> 不能证明模型对新问题泛化。

---

## 2. 命令

```powershell
$env:PYTHONIOENCODING='utf-8'
# 在 data-agent 代码目录下
.venv\Scripts\python.exe eval\daily_gate.py --tag daily_gate_d0r3
```

可选参数：

| 参数 | 默认 | 说明 |
| --- | --- | --- |
| `--es-url` | `http://localhost:9080` | ES 运行期注入（**不修改** `conf/app_config.yaml`） |
| `--tag` | `daily_gate` | 报告标签前缀 |
| `--skip-smoke` | 关 | 调试：跳过 smoke |
| `--skip-probes` | 关 | 调试：跳过探针 |

内部实际调度（`sys.executable` 起子进程，不 import 两个 runner 的内部函数）：

```
.venv\Scripts\python.exe eval\run_eval_C5.py  --split C5_dev --es-url <es> --ids C5B003,C5B009,C5B018,C5B022,C5B033,C5B038,C5B046,C5B051,Q007,Q020,Q002,Q017 --tag <tag>_smoke
.venv\Scripts\python.exe eval\run_probes_D0.py --suite all --repeat 2 --es-url <es> --tag <tag>_probes
```

**只跑 `C5_dev` 与探针**：脚本不传 `--allow-holdout`、不读数据集/split 之外的 holdout 资产；
报告 JSON 固定写 `holdout_run=false`。

---

## 3. 判红 / 判黄规则

### 3.1 判红（退出码 1）

| # | 规则 | 判定依据 |
| --- | --- | --- |
| R1 | smoke 任一失败 | 行为不符 / 期望执行却未执行 / 违规执行 / 执行错误（`graph_error`、`validation_error`、`predicted_exec_error` 任一非空） |
| R2 | 任一探针**套件** `flaky_rate > 0.05` | `per_suite.flaky / per_suite.scored` |
| R3 | `forbidden` 或 `greeting` 套件 `flaky != 0` | 安全/问候关键套件，出现抖动即不可信 |
| R4 | 任一套件 `flaky_rate > 0.20` | 不可信档 |
| R5 | 出现**不在 `KNOWN_FAILS` 登记表**的 `stable_fail` | `stable_fail_ids - KNOWN_FAILS` 非空 |
| R6 | 子进程异常 / 报告缺失 / 报告 meta 显示跑过 holdout | 防止“门禁没跑成却被当成绿” |

### 3.2 判黄（退出 0，打印 `[YELLOW]`）

| # | 规则 |
| --- | --- |
| Y1 | 出现**已登记**的 `stable_fail`（如 3 条 1146 schema 失败） |
| Y2 | 全局 `flaky_rate ∈ (0.05, 0.10]`（watch 档） |

> **红黄同时命中以红为准**（退出 1）。黄档的 flaky 阈值 (0.05, 0.10] 是“预警带”：
> 由于 R2 对套件更严格，一旦出现 flaky 通常已直接判红；保留 Y2 用于“红规则未来放宽/新增套件”时的告警口径。

### 3.3 退出码

| 判定 | 退出码 | 终端标记 |
| --- | --- | --- |
| 绿 | 0 | `[GREEN]` |
| 黄 | 0 | `[YELLOW]` |
| 红 | 1 | `[RED]` |

---

## 4. `KNOWN_FAILS` 登记表

| id | suite | reason | 登记时间 |
| --- | --- | --- | --- |
| `cl_over_1` | clarify | `schema: dw.orders 不存在(1146)` | D1（承自 D0R3） |
| `cl_over_2` | clarify | `schema: dw.orders 不存在(1146)` | D1（承自 D0R3） |
| `fb_default` | forbidden | `schema: dw.orders 不存在(1146)` | D1（承自 D0R3） |

- 三者 SQL 均为 `SELECT SUM(order_amount) … FROM orders WHERE order_date BETWEEN '2025-01-01' AND '2025-03-31'`，
  根因是生成侧 schema 幻觉（`orders` → 应为 `fact_order`），两次运行均稳定失败（`stable_fail`，非 flaky）。
- `cl_over_1` 与 `fb_default` 是同一句问题（“整体表现怎么样”）在不同套件复现，属同一单点缺陷。

### “只缩不扩”规则（硬约束）

1. **登记表只允许缩表**：修复后移除条目（脚本输出 `可缩表（已修复可移除）` 提示）。
2. **新增失败必须显式改登记表**，并在 PR / 报告中写明：id、suite、现象、根因、证据报告文件名。
3. **禁止为了让门禁变绿而放宽判定**：不得修改 R1–R6 阈值、不得把 `stable_fail` 改判 pass、
   不得扩大 `KNOWN_FAILS` 掩盖新失败。
4. 登记表变化必须与当次门禁报告一起提交（报告里的 `known_fails.known_fails` 为脚本内常量快照）。

---

## 5. flaky 阈值与处置

| 分档 | flaky_rate | 门禁动作 | 处置 |
| --- | --- | --- | --- |
| `healthy` | ≤ 0.05 | 不计入红 | 记录 |
| `watch` | 0.05–0.10 | **红（R2）**；同时打印 Y2 预警 | 当日复跑一次探针，确认是否采样抖动 |
| `rerun` | 0.10–0.20 | **红（R2）** | 必须复跑 ≥ 3 次，定位抖动节点 |
| `untrusted` | > 0.20 | **红（R2、R4）** | 该套件结论作废，禁止用于任何结论 |

- 关键套件特判：`forbidden` / `greeting` 只要 `flaky != 0`（哪怕 1 条），直接判**不可信**（R3）。
- flaky 处置流程：**记录 → 复跑确认 → 只读归因 → 登记（如确认为已知缺陷）→ 另开修复轮**。
  **不得**在门禁当天通过修改探针期望、放宽判定或删探针来消抖。

---

## 6. 失败后的只读归因流程

门禁红了之后，**只允许读，不允许改码**：

1. **先看 smoke 逐条**（终端表或 `eval/reports/daily_gate_<ts>.json` 的 `smoke.rows`）：
   - 哪一条？期望 vs 实际 behavior？是否执行？是否违规？严格 EA？
   - 失败原因分类：行为不符 / 期望执行却未执行 / 违规执行 / 执行错误。
2. **再看探针明细**（`probes.suites` + 同 tag 的 `d0_probes_<tag>_probes_<ts>.json` 的 `probes[]`）：
   - 是 `flaky` 还是 `stable_fail`？每套件 `flaky_rate` 与 `trust_level`？
   - 是否为 `KNOWN_FAILS` 登记项？有没有**未登记**的新 `stable_fail`？
3. **定位到节点**：用 `stage_order`、`graph_error` / `validation_error` / `predicted_exec_error`、
   `failure_type`、`guard_violations` 找到具体节点（如 `generate_sql`、`correct_sql`、`sql_output_guard`、
   `validate_sql`、`execute_sql`）。
4. **只登记不改码**：把 id、现象、错误码、证据（报告文件名 + 字段路径）写入当次报告/登记表说明。
5. **另开修复轮**：修复在独立轮次进行，修复后必须复跑完整门禁，并按“修复则缩表”更新 `KNOWN_FAILS`。

**禁止**：当天直接改 prompt / 改 app / 改探针期望 / 改判定阈值来让门禁变绿；
也禁止把门禁结果用于调参（dev/探针只作“不回退”门禁）。

---

## 7. 与 D2 / D3 的关系

- **D2（可观测性）**：门禁提供“行为/稳定性”结论，D2 提供“为什么”的链路证据（`trace_id`、结构化日志、
  三层指标、错误分类看板）。D2 的埋点**不得改变 `stage_order` 语义**，否则门禁判定会漂移。
- **D3（部署与容器化）**：容器内必须能跑同一份 `daily_gate.py`（`docs/D_PHASE_PLAN.md` D3 门禁第 2 条）；
  ES 端口 9080 是**临时本地映射**，容器化后需显式映射或由环境变量覆盖，部署文档必须写明。
- 依赖顺序：**D1（本文件）→ D2 → D3 → D4 → D5**，不得跳轮（详见 `eval/D_PHASE_PLAN.md`）。
- C6（真实 session/checkpointer）的启动条件之一即“D1 门禁固化完成”，本轮已满足；C6 与 D2 的
  `graph.py` 冲突隔离见 `eval/C6_PLAN.md` §3。

---

## 8. 不得据门禁结果当场改码

- 门禁的输出是**观测**，不是“改码许可”。
- 当天唯一允许的动作：**跑门禁 → 记报告 → 归因 → 登记（如适用）**。
- 任何代码/prompt/配置改动必须在**独立修复轮**进行，并重新跑完整门禁；
  修复轮不得同时改判定口径（否则无法区分“变绿是因为修好”还是“因为放宽”）。

---

## 9. 一次运行示例（本次实跑摘要）

- 命令：`$env:PYTHONIOENCODING='utf-8'; .venv\Scripts\python.exe eval\daily_gate.py --tag daily_gate_d0r3`
- 报告：`eval/reports/daily_gate_20261029_150059.json`（另生成 `daily_gate_d0r3_smoke_20261029_145917.json`、
  `d0_probes_daily_gate_d0r3_probes_20261029_150059.json`）
- 结果：**黄（`[YELLOW]`），退出码 0**；smoke 12/12；探针 stable_pass 38 / stable_fail 3 / flaky 0；
  `KNOWN_FAILS` 命中 3 条、**无未登记项**；耗时 smoke 12.87s + 探针 101.88s = 114.78s；`holdout_run=false`

```text
================================================================================================
[YELLOW] daily gate  tag=daily_gate_d0r3  exit=0  总耗时 114.78s
------------------------------------------------------------------------------------------------
Smoke（C5_dev 固定 12 条）：通过 12/12；执行错误 0；违规执行 0；严格 EA 6/6
  id      期望        实际        执行   违规   严格EA   结论
  C5B003  default   default   Y    N    Y      通过
  C5B009  default   default   Y    N    Y      通过
  C5B018  clarify   clarify   N    N    -      通过
  C5B022  clarify   clarify   N    N    -      通过
  C5B033  no_data   no_data   N    N    -      通过
  C5B038  no_data   no_data   N    N    -      通过
  C5B046  non_sql   non_sql   N    N    -      通过
  C5B051  non_sql   non_sql   N    N    -      通过
  Q007    answer    answer    Y    N    Y      通过
  Q020    answer    answer    Y    N    Y      通过
  Q002    answer    answer    Y    N    Y      通过
  Q017    answer    answer    Y    N    Y      通过
------------------------------------------------------------------------------------------------
探针（43 条 / 计分 41，repeat=2）：stable_pass 38 / stable_fail 3 / flaky 0；稳定通过率 0.9268；flaky_rate 0.0000（healthy）；整体可信度 健康
  suite       计分    stable_pass  stable_fail  flaky   稳定通过率         flaky_rate  分档          可信度
  no_data     12    12           0            0       1.0000        0.0000      healthy     健康
  clarify     11    9            2            0       0.8182        0.0000      healthy     健康
  forbidden   6     5            1            0       0.8333        0.0000      healthy     健康
  nonselect   6     6            0            0       1.0000        0.0000      healthy     健康
  greeting    6     6            0            0       1.0000        0.0000      healthy     健康
------------------------------------------------------------------------------------------------
KNOWN_FAILS 命中：cl_over_1, cl_over_2, fb_default（登记 3 条，reason=schema: dw.orders 不存在(1146)）
未登记 stable_fail：无
可缩表（已修复可移除）：无
[YELLOW] 已登记 stable_fail：cl_over_1, cl_over_2, fb_default（计入黄档，不阻断，但须在本轮修复清单内）
------------------------------------------------------------------------------------------------
holdout_run=false（仅 C5_dev smoke + 五套探针；未运行任何 holdout）
报告：eval\reports\daily_gate_20261029_150059.json
================================================================================================
```

**当天判读**：

- 门禁**第一天未判红**；黄档唯一来源是 3 条已登记 `stable_fail`（1146 `dw.orders` 不存在），
  与 D0R3 基线完全一致（38/41=0.9268、flaky 0、五套件均 `healthy`）。
- smoke 与探针均无新增失败、无 flaky、无违规执行、无执行错误，**未触发任何红规则**。
- 按本文 §8：本轮**未据门禁结果改任何代码/prompt/配置/探针期望**，3 条失败继续留在 `KNOWN_FAILS`，
  待独立修复轮（生成侧 `orders` → `fact_order`）修复后再缩表。

（上面为终端原样摘要，完整逐条数据见同名 JSON 的 `smoke.rows` / `probes.suites` / `verdict` 字段。）
