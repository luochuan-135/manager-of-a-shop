# D2R2L 登录触发补偿任务（ONLOGON）交付记录

- 任务名：`Text2SQL_DailyGate_ONLOGON`
- 模板：`eval/schedule/daily_gate_onlogon.xml`（UTF-16，BOM `FF FE`，sha256 `F9BF6420…3AFE`）
- 决策前提：**先完成 `scheduled_date` 去重 + 共用锁改造，再注册 ONLOGON**（本文件在第 6 步产出，符合顺序）
- 当前时点：2026-10-29 18:00（**未到 2026-10-30 10:00**）

---

## 1. 注册方式与权限

| 项 | 值 |
| --- | --- |
| 会话权限 | **非管理员**（`LAPTOP-C92D47CN\luochuan`，`IsAdmin=False`） |
| 命令 | `schtasks /create /TN Text2SQL_DailyGate_ONLOGON /XML "…\eval\schedule\daily_gate_onlogon.xml" /F` |
| 结果 | `SUCCESS: The scheduled task "Text2SQL_DailyGate_ONLOGON" has successfully been created.` |
| `$LASTEXITCODE` | `0` |
| 错误码 | 无（未出现 `Access is denied` / `0x80070005`） |
| 是否提权 | **否**；未改任何系统策略 |

**结论：ONLOGON 用 XML 导入在非管理员下可行（实测成功）**，与主任务 XML 导入的权限路径一致。

模板关键项：

- `<LogonTrigger><UserId>LAPTOP-C92D47CN\luochuan</UserId></LogonTrigger>`（仅当前用户登录触发）
- `<Principal>`：`InteractiveToken` + `LeastPrivilege` + 当前用户
- `<Exec>`：`powershell.exe -NoProfile -ExecutionPolicy Bypass -WindowStyle Hidden -File "…\run_daily_gate.ps1"`，**不传 `-ScheduledDate`**
- `<WorkingDirectory>`：项目根
- `<ExecutionTimeLimit>PT1H</ExecutionTimeLimit>`

## 2. `schtasks /query` 输出（原样摘录）

```text
TaskName:                             \Text2SQL_DailyGate_ONLOGON
Next Run Time:                        N/A
Status:                               Ready
Logon Mode:                           Interactive only
Last Run Time:                        1999/11/30 0:00:00
Last Result:                          267011
Author:                               Text2SQL
Task To Run:                          powershell.exe -NoProfile -ExecutionPolicy Bypass -WindowStyle Hidden -File "…\eval\schedule\run_daily_gate.ps1"
Start In:                             E:\Project\ai_product\xiangmu2zu\6_agentwenjiaoxitong\3_code\data-agent\data-agent
Comment:                              Text2SQL 每日门禁登录补偿（同一包装器，按 scheduled_date 去重，与主任务共用锁）
Scheduled Task State:                 Enabled
Run As User:                          luochuan
Stop Task If Runs X Hours and X Mins: 01:00:00
Schedule Type:                        At logon time
```

- `Last Result: 267011` = `0x00041303` = `SCHED_S_TASK_HAS_NOT_RUN`（注册后未运行，正常）。
- `Next Run Time: N/A` 对登录触发任务属正常（无固定下一次时间）。

## 3. `/run` 去重防重复验证（关键证据）

链路：`schtasks /run` → ONLOGON 任务 → `run_daily_gate.ps1` → `scheduled_date` 去重 → `exit 0`。

执行与结果：

```text
schtasks /run /TN Text2SQL_DailyGate_ONLOGON
SUCCESS: Attempted to run the scheduled task "Text2SQL_DailyGate_ONLOGON".
```

`eval/reports/schedule/daily_gate_20261029.log` 新增（原样）：

```text
[2026-10-29 18:00:34] 开始：项目根=…\data-agent；scheduled_date=2026-10-29；run_date=2026-10-29；triggered_by=scheduled；reason=；dry_run=False
[2026-10-29 18:00:34] 台账记录 1 条，不同 effective_scheduled_date 1 个（2026-10-29）；窗口上限 3 天；台账=…\eval\reports\D2R2L_DAYS.json
[2026-10-29 18:00:34] scheduled_date=2026-10-29 已有记录(tag=D2R2L_DAY1) → 去重 exit 0（不跑门禁、不写报告、不改台账）
```

前后核对：

| 项 | 前 | 后 |
| --- | --- | --- |
| `D2R2L_DAYS.json` 条数 | 1 | **1** |
| `D2R2L_DAYS.json` sha256 | `27D46532…0F5C` | **`27D46532…0F5C`（未变）** |
| `eval/reports/D2R2L_DAY2_*` | 无 | **无** |
| 新增 `daily_gate_*` 报告 | — | **无** |
| 锁文件 | 无 | **无**（正常释放） |
| ONLOGON `Last Result` | 267011 | **0** |

**结论：去重防重复生效，未产生重复记录或新报告，无需回滚。**

## 4. 触发验证状态（如实）

> **已注册，登录触发待验证**——本会话无法制造一次真实登录事件（当前已处于登录会话）。
> `Last Result=0` 来自**手动 `/run` 的同日去重**，**不是**登录触发证据。

待验证（下一次真实登录后）：

1. `schtasks /query /TN Text2SQL_DailyGate_ONLOGON /V /FO LIST` 的 `Last Run Time` 是否 ≈ 登录时刻；
2. `eval/reports/schedule/daily_gate_<登录日>.log` 是否出现该任务的 `开始：…dry_run=False` 行；
3. 若当日主任务已跑过：应出现“`scheduled_date=… 已有记录 → 去重 exit 0`”；
4. 若当日主任务未跑（漏跑）：应出现“`开始第 n 天门禁`”并生成 `D2R2L_DAY<n>_<ts>.json`。

## 5. 回滚命令

```powershell
schtasks /delete /TN Text2SQL_DailyGate_ONLOGON /F
```

触发条件（出现任一即回滚并报告）：

- `/run` 后 `D2R2L_DAYS.json` 出现重复 `scheduled_date` 记录；
- `/run` 后新增 `D2R2L_DAY2_*` / 新 `daily_gate_*` 报告；
- 锁文件残留（`.daily_gate.lock` 存在且无进程）。

本轮上述三项**均未出现**，故保留任务。

## 6. 已知边界（不当场解决）

1. ONLOGON 只补“登录当日”，**不补历史漏跑日**（如 10-30 全未登录、10-31 登录 → 只补 10-31）；10-30 的补跑必须显式 `-ScheduledDate 2026-10-30`。
2. ONLOGON 仍是 `Interactive only`，注销状态下不触发（登录即触发，属预期）。
3. 与主任务的窗口语义**一致**；跨日补跑窗口归属仍 `pending_user_decision`（见 `eval/D2R2L_WINDOW_PENDING.md`）。

## 7. 更新：真实登录触发已验证（2026-10-29 21:42 补记）

- 事件：电脑于 **21:36:04** 重启完成，当前用户登录；ONLOGON 任务 **21:36:23** 自动触发（`Last Run Time = 2026/10/29 21:36:23`、`Last Result = 0`）。
- 日志证据（`eval/reports/schedule/daily_gate_20261029.log`）：

  ```text
  [2026-10-29 21:36:28] 开始：…；scheduled_date=2026-10-29；run_date=2026-10-29；triggered_by=scheduled；reason=；dry_run=False
  [2026-10-29 21:36:29] 台账记录 1 条，不同 effective_scheduled_date 1 个（2026-10-29）；窗口上限 3 天
  [2026-10-29 21:36:29] scheduled_date=2026-10-29 已有记录(tag=D2R2L_DAY1) → 去重 exit 0（不跑门禁、不写报告、不改台账）
  ```

- 结果：**登录触发链路真实跑通一次，且去重生效**（台账仍 1 条、无新报告、无残留锁）。
- 口径修正：本文件前文第 4 节的“登录触发待验证”**已被本次真实登录事件验证一次**；但“每日 10:00 定时触发”仍未验证（Next Run `2026/10/30 10:00`）。
- 附带结论：**关机后只要当天登录就会自动补跑**（`scheduled_date=登录当日`），因此“10-30 关机漏跑、10-31 才补”的概率显著下降；窗口 pending 仍需你确认（见 `eval/D2R2L_WINDOW_PENDING.md`）。
