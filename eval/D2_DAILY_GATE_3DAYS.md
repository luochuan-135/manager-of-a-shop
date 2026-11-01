# D2-4：`daily_gate` 3 个自然日（Day1 完成 / Day2、Day3 待跑）

- 代码目录：`E:\Project\ai_product\xiangmu2zu\6_agentwenjiaoxitong\3_code\data-agent\data-agent`
- 依据：`eval/D2_PROTOCOL.md` §7、`eval/DAILY_GATE.md`
- 现实约束：本轮（2026-10-29）**只能跑 Day1**；Day2/Day3 必须在各自后续自然日各跑一次，**未跑满不得判 D2-4 通过**
- 零 holdout：全部运行 `--split C5_dev` + 五套探针，报告均 `holdout_run=false`

---

## 0. 口径重置（D2R2-lite）

- 重置日期：2026-10-29（同一自然日，D2R2-lite 收口后）
- 缘由：D2R2-lite 把探针**新口径**扩为「旧口径 + `execution_error` + `answer_empty_sql` + `default_empty_sql`」（旧口径并列保留），dev60 报告后处理新增 `default_empty_sql`。旧 Day1 报告是旧口径产物，不能与新口径混算。
- 口径版本定义：
  - **v1（旧口径）**：探针只看 behavior/不执行/绑定/空结果/硬约束，**不含** `answer_empty_sql`、`default_empty_sql`。
  - **v2（D2R2-lite 新口径）**：v1 + `execution_error` + `answer_empty_sql` + `default_empty_sql`（`default` 必须是 SQL 回答态）。

### 0.1 旧 Day1 作废登记

| 项 | 值 |
| --- | --- |
| 文件 | `eval/reports/D2_DAY1_20261029_165024.json`（原件 `eval/reports/daily_gate_20261029_165024.json`，两份 sha256 一致） |
| 生成时间 | 2026-10-29 16:50:24 |
| 口径版本 | v1（旧口径） |
| sha256 | `D5CFE676DFF6DBF42D0B63788702835AE9716E3BE13C32A17B13AD83A849B669` |
| 状态 | **作废（deprecated）** |
| deprecated_by | `D2R2-lite` |
| 处置 | **文件保留、不删、不改**（仅登记作废，留作审计追溯） |

### 0.2 窗口重新起算

- 新 3 天窗口从**新口径 Day1**（`D2R2L_DAY1`，2026-10-29 17:27:39）起算；Day2/Day3 须在其后各自自然日各跑一次。
- **同日不混算**：旧 Day1（16:50，v1）与新 Day1（17:27，v2）同为 2026-10-29，但口径不同——旧报告**不计入**窗口，新 Day1 计为窗口第 1 天；同日任何报告只计一次、不累计为多日。
- 标签切换：后续统一使用 `D2R2L_DAY<n>` 标签；`D2_DAY2` / `D2_DAY3` 标签**弃用**（未产生报告）。
- 台账新增「口径版本」列（见 §5）。

---

## 1. 规则回顾

| # | 规则 | 说明 |
| --- | --- | --- |
| 1 | **3 个自然日** | 按 Asia/Shanghai 日期计（不是 24 小时窗口），每天跑一次 `eval/daily_gate.py` |
| 2 | **同日多次只算一次** | 同日重复运行以当日**最后一次**为准，不累计为多日；同日既有红又有绿以红为准并记录原因 |
| 3 | **D2 期间不挂 CI** | 只要求“人工每日一次 + 报告留档”；是否挂 CI 在 3 天日报齐全后另开决策 |
| 4 | **不新增放宽项** | 判定沿用 `DAILY_GATE.md` 红/黄规则；`KNOWN_FAILS` 只缩不扩 |
| 5 | **红则只读归因** | 任一 red 规则命中 → 当日只做归因与登记，**不得据结果改码/改判定/改探针期望** |
| 6 | **未满 3 天不判通过** | Day2/Day3 未跑 → D2-4 不通过，D2 整体不得宣布完成 |

---

## 2. Day1（2026-10-29）结果

> ⚠️ 本节记录的是**旧口径 Day1**（`D2_DAY1`，2026-10-29 16:50），已按 §0 作废（`deprecated_by=D2R2-lite`），**不计入**新 3 天窗口；仅保留作审计追溯。新口径 Day1 结果见 `eval/reports/D2R2L_DAY1_摘要.md` 与 §5 台账。

- 命令：`$env:PYTHONIOENCODING='utf-8'; .venv\Scripts\python.exe eval\daily_gate.py --tag D2_DAY1`
- 报告：`eval/reports/D2_DAY1_20261029_165024.json`（原件 `daily_gate_20261029_165024.json` 保留，两份 sha256 一致 `D5CFE676…B669`）
- 可读摘要：`eval/reports/D2_DAY1_摘要.md`
- 耗时 97.97s；`holdout_run=false`

| 项 | 值 |
| --- | --- |
| verdict | **green** |
| exit code | **0** |
| red / yellow | `[]` / `[]` |
| smoke 12 条 | **12/12**；执行错误 0；违规执行 0；严格 EA 6/6 |
| 探针（43 条 / 计分 41，repeat=2） | stable_pass **41** / stable_fail **0** / flaky **0**；stable_pass_rate 1.0000；flaky_rate 0.0000（healthy） |
| 旧口径 / 新口径 | 41/41 / **41/41** |
| 五套件 flaky 分档 | no_data 12/12、clarify 11/11、forbidden 6/6、nonselect 6/6、greeting 6/6，**全部 `healthy`、flaky=0** |
| `KNOWN_FAILS` 当前清单 | **空（0 条）**；`registered_hit=[]`、`unregistered=[]`、`shrink_candidates=[]` |
| 是否有缩表 | **是**：D2-3 将登记表由 3 条（`cl_over_1`、`cl_over_2`、`fb_default`，1146 `dw.orders`）缩为 **0 条**，依据 `eval/D2_SCHEMA_FIX.md` §6 |
| 当日是否跑过 dev60 | **否**（`daily_gate` 只含 smoke + 探针；dev60 属 D2-5 收口，见 `eval/D2_SUMMARY.md`） |
| 是否挂 CI | 否（D2 期间不挂） |

**判读**：Day1 绿，无任何红/黄规则命中；smoke、探针、关键套件 flaky 均为零；`KNOWN_FAILS` 已清空且无未登记项。未据门禁结果改任何代码/prompt/配置/探针期望。

---

## 3. Day2 / Day3（状态 = 待跑）

> 口径版本 = **v2（D2R2-lite 新口径）**；标签统一为 `D2R2L_DAY<n>`（`D2_DAY2`/`D2_DAY3` 已弃用）。

| 日期 | 状态 | 命令 | 报告命名 |
| --- | --- | --- | --- |
| Day2（≥ 2026-10-30，须为后续自然日） | **待跑** | `$env:PYTHONIOENCODING='utf-8'; .venv\Scripts\python.exe eval\daily_gate.py --tag D2R2L_DAY2` | `eval/reports/daily_gate_<当日ts>.json` → 复制为 `eval/reports/D2R2L_DAY2_<当日ts>.json`；另写 `eval/reports/D2R2L_DAY2_摘要.md` |
| Day3（Day2 之后的下一个自然日） | **待跑** | `$env:PYTHONIOENCODING='utf-8'; .venv\Scripts\python.exe eval\daily_gate.py --tag D2R2L_DAY3` | `eval/reports/daily_gate_<当日ts>.json` → 复制为 `eval/reports/D2R2L_DAY3_<当日ts>.json`；另写 `eval/reports/D2R2L_DAY3_摘要.md` |

约束（写死）：

1. 每份报告都必须来自**各自自然日**的运行；同日补跑不计数（以当日最后一次为准）。
2. **必须在各自自然日跑**；在本轮会话内补跑 Day2/Day3 一律无效。
3. **未跑满 3 个自然日不得判 D2-4 通过**；Day2/Day3 状态为“待跑”时，D2 整体不得宣布完成。
4. 任一 Day 判红：只读归因 + 记录证据，不改码；修复另开轮次，修复后重跑完整门禁。
5. 每日报告须含 `verdict`、`exit_code`、smoke 逐条、探针分套件、`KNOWN_FAILS` 命中/缩表、`holdout_run=false`。

---

## 4. 3 天判断标准（是否挂 CI 的依据）

建议挂 CI 需**同时**满足：

| # | 条件 |
| --- | --- |
| C1 | 3 个自然日均已跑，且每日 `exit 0`（绿/黄） |
| C2 | 三日均 `red=[]`；无任何未登记 `stable_fail` |
| C3 | `forbidden` / `greeting` 三日均 `flaky=0`；任一套件 `flaky_rate ≤ 0.05` |
| C4 | smoke 三日均 12/12；执行错误 0、违规执行 0 |
| C5 | 三份报告均 `holdout_run=false`，且未新增/改写 holdout 资产 |
| C6 | `KNOWN_FAILS` 三日无扩表（只允许缩表，且缩表须附证据报告） |

不满足任一条：**不挂 CI**，先归因/修复；若出现 ≥2 次同日红或关键套件 flaky≠0，可将窗口由 3 天升为 5 天（需另开决策，不在本轮预先延长）。

### 当前无法下结论的说明

- **仅完成 1/3 天**：新口径 Day1（`D2R2L_DAY1`）为绿，但 Day2/Day3 未跑，样本天数不足，**无法**判断“连续 3 日稳定”。
- **单日绿 ≠ 稳定**：LLM 生成形态存在抖动（历史上探针出现 flaky 1–3 条的情形），必须用跨日样本排除偶发。
- **因此**：本轮**不能**判定 D2-4 通过，**不能**据此挂 CI，D2 整体状态为“进行中（1/3 天）”。

---

## 5. 三日台账（持续更新）

| 日期 | tag | 报告 | verdict | exit | smoke | 探针 stable/fail/flaky | KNOWN_FAILS | dev60 | 口径版本 |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| 2026-10-29 | `D2_DAY1`（**作废**） | `D2_DAY1_20261029_165024.json` | green | 0 | 12/12 | 41/0/0 | 空（缩表 3→0） | 否（D2-5 另跑） | v1 旧口径 → `deprecated_by=D2R2-lite` |
| 2026-10-29 | `D2R2L_DAY1` | `D2R2L_DAY1_20261029_172739.json` | green | 0 | 12/12 | 41/0/0 | 空（未扩表） | 否（dev60 由 `d2_answer_empty_check` 后处理，另跑） | **v2（D2R2-lite 新口径）**；`answer_empty_sql=0`、`default_empty_sql=0` |
| 待定 | `D2R2L_DAY2` | `D2R2L_DAY2_<ts>.json` | 待跑 | - | - | - | - | - | v2 |
| 待定 | `D2R2L_DAY3` | `D2R2L_DAY3_<ts>.json` | 待跑 | - | - | - | - | - | v2 |

窗口状态：**1/3 天**（新口径 Day1 已绿；Day2/Day3 待跑）。旧口径 Day1 同日作废、**不计入**。

---

## 6. 同日触发记录（不计入天数）

| 触发时间 | 触发内容 | 系统日期 | Day1 日期 | 判定 | 是否运行 | 证据 |
| --- | --- | --- | --- | --- | --- | --- |
| 2026-10-29 17:03 | 「D2-4 补跑 Day2/Day3」提示词 | 2026-10-29（星期四） | 2026-10-29 | **同日 → 门禁拒绝，不跑 Day2** | 未运行 `daily_gate.py`；未生成 `D2_DAY2_*` / `D2_DAY3_*` | `eval/D2R_DAY23_BOOT_CHECK.md` §5、§8 |

说明：

1. 同日触发的自检**只登记、不计数**，台账仍为 1/3 天。
2. 下一个自然日起，每次触发前先做 `eval/D2R_DAY23_BOOT_CHECK.md` 的 §5 日期检查；同日一律拒绝。
3. Day2/Day3 的报告命名、命令与验收标准见 §3，保持不变。
4. 本轮未改任何 `app/`、`prompts/`、`conf/`、`daily_gate.py`、探针与版本锁。
