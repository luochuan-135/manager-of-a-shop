# D2R2L 调度配置改造收口（2026-10-29 18:03）

- 改造范围：`eval/schedule/`（包装器 + ONLOGON XML + 单测 + README/CHANGELOG）、`eval/` D2R2L 文档
- 顺序：**① `scheduled_date` 去重 + 共用锁 → ② ONLOGON 补偿**（未反序）
- 时点：**2026-10-29 18:03 < 2026-10-30 10:00** → **10-30 是否漏跑仍未验证**

---

## 1. 去重改造前后对照

| 维度 | 改造前 | 改造后 |
| --- | --- | --- |
| 去重键 | `days[].date`（= run_date 语义） | **`effective_scheduled_date`**（`scheduled_date` 优先 → `date` → `run_date`） |
| 窗口计数 | 记录条数 `days.Count >= 3` | **不同 `effective_scheduled_date` 数 ≥ 3** |
| 编号 | `n = days.Count + 1` | `n = 不同日期数 + 1` |
| 并发锁 | 无 | `eval/reports/schedule/.daily_gate.lock`（`age<2h` 跳过 / `≥2h` 清理 / `finally` 释放 / **两任务共用**） |
| 台账字段 | `n/date/tag/report/verdict/exit` | + `scheduled_date`、`run_date`、`triggered_by`、`reason`、`counts_toward_window`（旧字段值不改写） |
| 参数 | 无 | `-ScheduledDate`（默认今天）、`-TriggeredBy`、`-Reason`、`-DryRun`、`-LedgerPath`、`-LogDir`（测试隔离） |
| 退出码 | 0 绿/黄/跳过；1 红；2 异常 | **不变**（门禁非 0 原样透传） |
| 旧 Day1 兼容 | — | `date=2026-10-29` 回退为 effective → 仍 1/3，**不丢弃不重计** |
| 手动补跑 | 无显式参数，易把补跑日当窗口日 | **必须显式 `-ScheduledDate`**；`manual_backfill` → tag 加 `_MANUAL` |
| ONLOGON | 无 | `Text2SQL_DailyGate_ONLOGON`（同一包装器、不传 `-ScheduledDate`、共用锁） |

### 1.1 变更 sha

| 文件 | sha256 |
| --- | --- |
| `eval/schedule/run_daily_gate.ps1` | 改前 `9827A24B…2EAA` → 改后 **`4DA924EB370E0B5C49A881F1A60E2B7EDB1714E997B0CB1717535EF49A44E875`** |
| `eval/schedule/daily_gate_onlogon.xml`（新增，UTF-16） | `F9BF6420769958A705A412A42DE8E35D373F5DFED6A8DD1B5424DE36F2BD3AFE` |
| `eval/schedule/test_dedup_scheduled_date.ps1`（新增） | `A3D53BFE0A4FA33F65A5FD6BA819281B61007E4D222C0793EA436AC8D2611885` |
| `eval/schedule/README.md` | `F818EA3FCA8B54BD08EA84AD3CB13DA76C8F7B021A3CBD20C78E9F324503B922` |
| `eval/reports/D2R2L_DAYS.json` | **`27D46532E0D3A3F3B4203034D6EDACE66C87B3B2ACCB0CD8CCFAA7DE92420F5C`（未变）** |

- 未改：`eval/daily_gate.py`、`eval/run_probes_D0.py`、`app/`、`prompts/`、`conf/`、三份版本锁、`uv.lock`、C5 数据集/split、holdout 报告；未写任何 workflow。

## 2. 单测（7 例 + 3 条安全校验）

脚本：`eval/schedule/test_dedup_scheduled_date.ps1`（临时台账 + `-DryRun` + 临时 `-LogDir`）。

| 用例 | 结果 |
| --- | --- |
| C1 旧 Day1（仅 `date=2026-10-29`）回退 → 同日去重 | **PASS**（exit 0，日志命中 `scheduled_date=2026-10-29 已有记录(tag=D2R2L_DAY1)`） |
| C2 同 `scheduled_date` 第二次触发 | **PASS**（exit 0） |
| C3 新 `scheduled_date 2026-10-30` 推进 | **PASS**（`tag=D2R2L_DAY2`） |
| C4 `manual_backfill -Reason not_triggered` | **PASS**（`tag=D2R2L_DAY2_MANUAL`） |
| C5 锁存在未超时 | **PASS**（exit 0，日志“锁被占用”，未进入执行） |
| C6 锁超时（改到 3 小时前） | **PASS**（日志 `stale lock removed`，继续打印 `tag=D2R2L_DAY2`） |
| C7 窗口 3 天 | **PASS**（exit 0，日志“窗口已满”） |
| S1 真实台账 sha 未变 | **PASS**（前后 `27D46532…0F5C`） |
| S2 未新增门禁/归档报告 | **PASS**（新增为空） |
| S3 测试锁已清理 | **PASS** |

- 汇总：**10/10 PASS，`exit 0`**（连续执行两次均通过）。

## 3. 真实验证（未产生新报告）

| 项 | 结果 |
| --- | --- |
| `run_daily_gate.ps1 -DryRun`（默认今天 2026-10-29） | 日志：`scheduled_date=2026-10-29 已有记录(tag=D2R2L_DAY1) → 去重 exit 0（不跑门禁、不写报告、不改台账）`；`exit 0` |
| 真实台账条数 | **1 条**（仍只有 Day1） |
| 真实台账 sha256 | 前 `27D46532…0F5C` / 后 **同一值** |
| `eval/reports/` 新增 | **无**新增 `daily_gate_*` / `D2R2L_DAY2_*` |
| 日志 | `eval/reports/schedule/daily_gate_20261029.log` 追加 3 行（17:59:08–17:59:09） |

## 4. ONLOGON 注册与 `/run` 去重证据

| 项 | 值 |
| --- | --- |
| 注册方式 | `schtasks /create /TN Text2SQL_DailyGate_ONLOGON /XML "…\daily_gate_onlogon.xml" /F` |
| 权限 | **非管理员**（`IsAdmin=False`），**未提权、未改策略** |
| 结果 | `SUCCESS: … successfully been created`（`$LASTEXITCODE=0`，无 `0x80070005`） |
| Query | `Status=Ready`、`Logon Mode=Interactive only`、`Schedule Type=At logon time`、`Next Run Time=N/A`、`Stop … 01:00:00`、`Run As=luochuan` |
| `/run` | `SUCCESS: Attempted to run …`；`Last Run Time=2026/10/29 18:00:29`、`Last Result=0` |
| 去重日志片段 | `[2026-10-29 18:00:34] scheduled_date=2026-10-29 已有记录(tag=D2R2L_DAY1) → 去重 exit 0（不跑门禁、不写报告、不改台账）` |
| 台账 | 前后均 **1 条**，sha 未变 |
| 新报告 / 残留锁 | **无** / **无** |
| 触发状态 | **已注册，登录触发待验证**（本会话无法制造真实登录事件；`Last Result=0` 是手动 `/run` 去重，非触发证据） |

回滚命令：`schtasks /delete /TN Text2SQL_DailyGate_ONLOGON /F`（本轮未触发回滚条件）。

## 5. 两任务 query 关键字段（2026-10-29 18:00 后）

| 字段 | `Text2SQL_DailyGate` | `Text2SQL_DailyGate_ONLOGON` |
| --- | --- | --- |
| Status | `Ready` | `Ready` |
| Next Run Time | `2026/10/30 10:00:00` | `N/A` |
| Last Run Time | `2026/10/29 17:35:12` | `2026/10/29 18:00:29` |
| Last Result | `0` | `0` |
| Logon Mode | `Interactive only` | `Interactive only` |
| 运行时限 | `02:00:00` | `01:00:00` |

> 两处 `Last Result=0` **均来自手动 `/run`（同日去重）**，**不是自然触发证据**。

## 6. 风险状态

| 风险 | 状态 | 证据/说明 |
| --- | --- | --- |
| 去重按 run_date（E3 窗口拉长） | **已处理**（口径层面） | 改为 `effective_scheduled_date`；C1–C3 通过 |
| 无并发锁（E4） | **已处理** | 共用锁 + stale 清理；C5/C6 通过 |
| 无 ONLOGON（未登录漏跑） | **已处理（注册级）** | 已注册 + `/run` 去重；真实登录触发待验证 |
| `powercfg /waketimers`（唤醒） | **未决** | 需管理员，本轮未验证 |
| 休眠/关机错过 10:00 | **未决** | 仍可能漏跑，靠 ONLOGON + 手动补跑兜底 |
| 跨日补跑窗口归属 | **pending_user_decision** | `eval/D2R2L_WINDOW_PENDING.md` |
| **10-30 是否漏跑** | **仍未验证** | 时点未到；只能写“已降低未登录漏跑概率” |

## 7. 缺口审计（5 条特别判断）

1. **锁超时 2 小时是否合理**：合理但偏保守。单次门禁实测 ≈100s，主任务 `ExecutionTimeLimit=PT2H`；2h 与主任务上限对齐，能覆盖正常跑批与异常残留。**副作用**：若主任务真的被强杀在 <2h，锁会残留至多 2h，期间 ONLOGON 只会 `exit 0`（当日可能漏补）。建议 10-30 观察后再考虑降到 30–60 分钟（需用户确认，本轮不改）。
2. **两任务是否共用同一把锁**：**是**。两者调用同一 `run_daily_gate.ps1`，锁路径硬编码为 `eval/reports/schedule/.daily_gate.lock`，与 `-LogDir`/`-LedgerPath` 参数无关；单测 C5 已用真实锁路径验证“占用即跳过”。
3. **`counts_toward_window` 是否需用户显式确认**：**需要**，但仅限**跨日补跑**场景。同日（`scheduled_date == run_date`）自动 `true` 属安全默认；跨日时脚本只记默认 `true` + 写日志提示，**实质等于倾向方案 A**，这属于口径选择，必须由用户确认（见 `WINDOW_PENDING` 方案 A/B）。
4. **窗口 pending 是否必须 10-30 当日决策**：**不必在 10-30 10:00 前决策**；但**最迟要在 10-31 补跑之前**决策——因为补跑一经写入台账就产生 `counts_toward_window=true` 的记录，事后回改需人工改台账。若 10-30 未漏跑，pending 自动失效。
5. **退出码契约是否先写 CI 草案**：**本轮只写文档契约，不写 workflow**（符合“3 天未满不挂 CI”）。契约（0 绿/黄/跳过、1 红、2 异常、其余透传）已固定，后续可直接复用；**不建议**在 3 天窗口满之前落地 CI 文件。

## 8. 遗留

1. **10-30 自然触发未验证**（含 ONLOGON 登录触发）：需 10-30 当日按 `eval/D2R2L_NEXTDAY_CHECKLIST.md` 核验。
2. `powercfg /waketimers` 未验证（需管理员）。
3. 跨日补跑窗口归属 `pending_user_decision`。
4. 窗口仍 **1/3**，CI 继续暂缓，未写任何 workflow。
5. 锁超时阈值 2h 是否下调，待 10-30 观察后决定。
