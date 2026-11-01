# D2R2L 次日检查清单（2026-10-30 之后，首件事）

> 用途：10-30 10:00 定时任务触发后，在**当天**完成“实际漏跑判定”。
> 前提：当前 2026-10-29 18:05 < 10-30 10:00 → 本清单**尚未执行**，`10-30 是否漏跑 = 未验证`。
> 日志目录**统一**为 `eval/reports/schedule/`（**不要**找 `eval/schedule/logs/`，该目录不存在）。
> 台账口径：以 **`scheduled_date`** 为窗口归属日（旧 Day1 无该字段 → 回退 `date`）。

## 0. 触发前提醒

- 10-30 10:00 若 **未登录 / 已关机 / 已休眠**：主任务（`Interactive only`）不会跑；**登录时** ONLOGON 补偿会试跑一次（但只补“登录当日”）。
- 若登录后仍未生成 Day2，先按 §3 判定根因，再按 §4 补跑。

## 1. 第 1 步：先查 `D2R2L_DAY2_*`（scheduled_date=2026-10-30）

```powershell
cd "e:\Project\ai_product\xiangmu2zu\6_agentwenjiaoxitong\3_code\data-agent\data-agent"
Get-ChildItem "eval\reports" -Filter "D2R2L_DAY2*" | Select-Object Name, LastWriteTime
Get-Content "eval\reports\D2R2L_DAYS.json" -Raw -Encoding UTF8
```

判定：

- 有 `D2R2L_DAY2_<ts>.json`，且台账出现 `scheduled_date=2026-10-30` 的记录 → 进入 §2 核对 verdict；
- 无 Day2 报告 / 台账无 `scheduled_date=2026-10-30` → 进入 §3 根因判定。

## 2. 未漏跑时（有 Day2）

1. 打开 `eval/reports/D2R2L_DAY2_摘要.md`，记录 `verdict`、`exit`、`red`、`yellow`、smoke、探针 stable/fail/flaky、`KNOWN_FAILS`、`answer_empty_sql`/`default_empty_sql`。
2. 确认台账新记录的字段齐全：`n=2`、`scheduled_date=2026-10-30`、`run_date=2026-10-30`、`tag=D2R2L_DAY2`、`triggered_by=scheduled`、`counts_toward_window=true`。
3. **两任务都要 query**：

```powershell
schtasks /query /TN Text2SQL_DailyGate /V /FO LIST | Select-String "Status|Next Run Time|Last Run Time|Last Result|Logon Mode"
schtasks /query /TN Text2SQL_DailyGate_ONLOGON /V /FO LIST | Select-String "Status|Next Run Time|Last Run Time|Last Result|Logon Mode"
```

- 主任务 `Last Run Time` 应 ≈ `2026-10-30 10:00`；`Last Result` 应 0（或门禁透传值）；`Next Run Time` 应 `2026-10-31 10:00`。
- ONLOGON 的 `Last Run Time` 若也落在 10-30，说明登录补偿曾触发，但**同日去重后 exit 0**，属正常。
4. 更新 `eval/D2_DAILY_GATE_3DAYS.md` 的 Day2 行（口径 = D2R2-lite；`triggered_by=scheduled`）。
5. 若 verdict 为红：**只读归因**（不改 `daily_gate.py`/业务代码），记录红规则命中的套件与探针 id，等确认后再开小批。

## 3. 漏跑根因判定（无 Day2 时，必须给结论）

```powershell
schtasks /query /TN Text2SQL_DailyGate /V /FO LIST | Select-String "Last Run Time|Last Result|Next Run Time|Status"
schtasks /query /TN Text2SQL_DailyGate_ONLOGON /V /FO LIST | Select-String "Last Run Time|Last Result|Status|Logon Mode"
Get-ChildItem "eval\reports\schedule" -Filter "daily_gate_2026103*.log" | Select-Object Name, LastWriteTime
Get-Content "eval\reports\schedule\daily_gate_20261030.log" -Tail 30 -Encoding UTF8 -ErrorAction SilentlyContinue
```

| 现象 | 判定 | 根因分类 |
| --- | --- | --- |
| 有 Day2 报告 + 台账含 `scheduled_date=2026-10-30` + Last Result=0（且时间 ≈10:00 或登录时刻） | 未漏跑 | — |
| 无报告 + 日志出现 `scheduled_date=2026-10-30 已有记录 … 去重 exit 0` | **去重命中**（台账里已有人写过 10-30；需核对是否真的是有效 Day2） | `dedupe_misfire` |
| 无报告 + 两任务 `Last Run Time` 为空或早于 10:00（且无登录事件） | **未触发**（未登录 / 休眠 / 关机） | `not_triggered` |
| 无报告 + `Last Result ≠ 0` | **触发但失败**（记录错误码：1=门禁红、2=脚本异常） | `triggered_failed` |
| 无报告 + 日志出现 `窗口已满` / `锁被占用` / `未识别到本次新增报告` | 包装器主动跳过或异常跳过 | `wrapper_skip` |

> 禁止把 `2026-10-29 17:35`（主任务）或 `2026-10-29 18:00`（ONLOGON）的 `Last Result=0` 当作 10-30 的证据。

## 4. 补跑与登记（仅漏跑/失败时）

### 4.1 先确认未重复

台账中**不得**已有 `scheduled_date=2026-10-30` 的记录；已有则**不得**重复补跑。

### 4.2 补跑命令（必须显式传三个参数）

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File "eval\schedule\run_daily_gate.ps1" `
  -ScheduledDate 2026-10-30 -TriggeredBy manual_backfill -Reason <code>
```

- `<code>` 取 §3 根因分类之一：`not_triggered` / `triggered_failed` / `dedupe_misfire` / `wrapper_skip`。
- **不得**省略 `-ScheduledDate`（否则会被当作“今天”，窗口归属漂移）。
- 补跑由包装器自动归档 `D2R2L_DAY2_MANUAL_<ts>.json` + 摘要 + 台账（无需手工 `daily_gate.py`）。

### 4.3 台账登记字段（包装器自动写入，检查是否齐全）

| 字段 | 期望值（10-30 当日补跑） |
| --- | --- |
| `n` | `2` |
| `scheduled_date` | `2026-10-30` |
| `run_date` | `2026-10-30`（若跨日则写实际日） |
| `tag` | `D2R2L_DAY2_MANUAL` |
| `triggered_by` | `manual_backfill` |
| `reason` | §3 根因码 |
| `counts_toward_window` | `true`（**跨日补跑见 §5，pending**） |

### 4.4 补跑后

1. 写 `eval/D2R2L_BACKFILL.md`：判定、命令、报告路径、登记字段、窗口影响。
2. `schtasks /query` 复核：主任务 `Next Run Time` 仍是 **2026-10-31 10:00**（未被改坏）。
3. 确认无残留锁 `eval/reports/schedule/.daily_gate.lock`。

## 5. 跨日补跑 / 窗口处理：**pending_user_decision**

- 若 10-30 漏跑、到 **10-31 或更晚**才补跑：`scheduled_date=2026-10-30` 但 `run_date=2026-10-31`，**窗口是否计入、Day3 是否顺延**由用户决策，见 `eval/D2R2L_WINDOW_PENDING.md`。
- 在此之前：包装器只按默认 `counts_toward_window=true` 记录并写日志 `跨日补跑 … pending_user_decision`，**不自动改语义**；人工**不得**擅自改台账口径。

## 6. 硬约束提醒

- **禁止**同日跑 Day2 + Day3；Day3 必须在 10-31（或经确认顺延后的下一个自然日）。
- **禁止**因漏跑改 `daily_gate.py`、`run_probes_D0.py`、业务代码、版本锁。
- 调度配置如需再改，只允许改 `eval/schedule/*`，并写 `eval/schedule/CHANGELOG.md` + 重新注册 + 贴 `schtasks /query`，且只能写“已注册，下次触发待验证”。
- 若补跑发生在 10-31 或之后：**不得**把补跑与 Day3 记在同一天。

## 7. 完成后的下一步

1. 台账满 2/3 → 更新 `eval/D2R2L_3DAYS_SUMMARY.md`（verdict / flaky / `KNOWN_FAILS` / `answer_empty_sql` / `default_empty_sql` 趋势）。
2. 3 天未满 → **挂 CI 暂缓**，不写 workflow。
3. 3 天满 → 按已确认规则判：3 天全 green 且 flaky ≤0.05 且 `forbidden`/`greeting` flaky=0 → 建议挂 CI（本轮只给建议，平台待确认）。
