# 每日门禁定时任务（D2R2-lite 3 天窗口）

- 环境：Windows 11 + PowerShell 5；代码目录 `E:\Project\ai_product\xiangmu2zu\6_agentwenjiaoxitong\3_code\data-agent\data-agent`
- 任务（两个，**同一包装器**）：
  | 任务名 | 触发 | 作用 |
  | --- | --- | --- |
  | `Text2SQL_DailyGate` | 每天 10:00（首次 2026-10-30） | 主定时 |
  | `Text2SQL_DailyGate_ONLOGON` | 当前用户登录时（`<LogonTrigger>`） | 登录补偿（漏跑后登录即补一次） |
- 执行：`powershell.exe -NoProfile -ExecutionPolicy Bypass -WindowStyle Hidden -File "…\eval\schedule\run_daily_gate.ps1"`
  - 主任务 `ExecutionTimeLimit=PT2H`；ONLOGON `ExecutionTimeLimit=PT1H`
  - ONLOGON **不传 `-ScheduledDate`**（默认取登录当日），从而与主任务保持同一 `scheduled_date` 口径
- 日志：`eval/reports/schedule/daily_gate_<yyyyMMdd>.log`（两任务共用）
- 台账：`eval/reports/D2R2L_DAYS.json`
- 锁：`eval/reports/schedule/.daily_gate.lock`（两任务共用）

## 1. 包装脚本的幂等逻辑

1. 读 `eval/reports/D2R2L_DAYS.json`；
2. 对每条记录算 **`effective_scheduled_date`**（`scheduled_date` 优先；缺失回退 `date`，再回退 `run_date`）；
3. 本次 `-ScheduledDate` 已出现在该集合 → **exit 0**（同 `scheduled_date` 去重，不跑门禁、不写报告、不改台账）；
4. 不同 `effective_scheduled_date` 数 ≥ 3 → **exit 0**（窗口已满）；
5. 否则 `n = 不同日期数 + 1`，跑 `eval/daily_gate.py --tag D2R2L_DAY<n>`（`-TriggeredBy manual_backfill` 时 tag 追加 `_MANUAL`）；
6. 新报告归档为 `eval/reports/D2R2L_DAY<n>_<ts>.json`，写 `D2R2L_DAY<n>_摘要.md`，追加台账（含 `scheduled_date` / `run_date` / `triggered_by` / `reason` / `counts_toward_window`）；
7. **并发锁**：进入执行前创建 `.daily_gate.lock`（`age < 2h` → 跳过；`age ≥ 2h` → 视为残留，清理后继续），`finally` 释放；
8. 退出码：0 绿/黄/跳过；门禁非 0 原样透传（红 = 1）；脚本自身异常 = 2。

### 1.1 参数

| 参数 | 说明 |
| --- | --- |
| `-ScheduledDate` | 应运行自然日（`yyyy-MM-dd`），默认今天；**手动补跑必须显式传** |
| `-TriggeredBy` | `scheduled`（默认）/ `manual_backfill` |
| `-Reason` | 补跑根因（如 `not_triggered` / `triggered_failed` / `dedupe_misfire`） |
| `-DryRun` | 只做去重/窗口/锁检查并打印 `将执行 tag=…`，不跑门禁、不写报告、不改台账 |
| `-LedgerPath` | 台账路径（默认 `eval/reports/D2R2L_DAYS.json`；单测可指向临时文件） |
| `-LogDir` | 日志目录（默认 `eval/reports/schedule`；**仅供单测隔离**） |

## 2. 注册命令（PowerShell，非管理员可执行）

### 2.1 主任务（XML 模板，推荐）

```powershell
schtasks /create /TN Text2SQL_DailyGate /XML "E:\Project\ai_product\xiangmu2zu\6_agentwenjiaoxitong\3_code\data-agent\data-agent\eval\schedule\daily_gate_task.xml" /F
```

### 2.2 登录补偿任务（XML 模板）

```powershell
schtasks /create /TN Text2SQL_DailyGate_ONLOGON /XML "E:\Project\ai_product\xiangmu2zu\6_agentwenjiaoxitong\3_code\data-agent\data-agent\eval\schedule\daily_gate_onlogon.xml" /F
```

> 两个 XML 均为 **UTF-16（BOM `FF FE`）**，符合 `schtasks /create /XML` 要求。
> 实测：2026-10-29 非管理员会话下，两条命令均返回 `SUCCESS: ... successfully been created`（无 `0x80070005`）。
> 若在别的机器被拒（`Access is denied` / `0x80070005`）：改用下面的方式 B，或以管理员身份重跑。

### 2.3 主任务命令行直建（无 XML，不带 `/RU`，以当前用户身份运行）

```powershell
schtasks /create /SC DAILY /ST 10:00 /TN Text2SQL_DailyGate /F `
  /TR "powershell.exe -NoProfile -ExecutionPolicy Bypass -WindowStyle Hidden -File \"E:\Project\ai_product\xiangmu2zu\6_agentwenjiaoxitong\3_code\data-agent\data-agent\eval\schedule\run_daily_gate.ps1\"" `
  /SD 2026-10-30
```

- 不带 `/RU`/`/RP`：任务以注册者（当前登录用户）身份运行，`InteractiveToken`，无需保存密码。
- `/SD 2026-10-30`：首次触发日设为窗口 Day2，避免当天已手动跑过 Day1 后再触发。

### 2.4 管理员提权兜底

```powershell
Start-Process powershell -Verb RunAs -ArgumentList '-NoProfile','-Command',"schtasks /create /TN Text2SQL_DailyGate /XML 'E:\Project\ai_product\xiangmu2zu\6_agentwenjiaoxitong\3_code\data-agent\data-agent\eval\schedule\daily_gate_task.xml' /F"
```

## 3. 查询命令

```powershell
schtasks /query /TN Text2SQL_DailyGate /V /FO LIST
schtasks /query /TN Text2SQL_DailyGate_ONLOGON /V /FO LIST
```

关注字段：

| 字段 | 判读 |
| --- | --- |
| `Status` | `Ready` 正常；`Running` 正在跑；`Disabled` 被停用 |
| `Next Run Time` | 主任务应显示 `2026/10/30 10:00:00`；ONLOGON 为 `N/A`（登录触发，无固定下次时间） |
| `Last Run Time` | **必须区分自然触发与手动 `/run`** |
| `Last Result` | 0 绿/黄/跳过；1 红；2 脚本异常（`267011`=0x00041303=从未运行） |
| `Logon Mode` | `Interactive only` = 未登录不运行 |
| `Stop Task If Runs X Hours` | 主任务 `02:00:00`；ONLOGON `01:00:00` |

## 4. 卸载命令

```powershell
schtasks /delete /TN Text2SQL_DailyGate_ONLOGON /F
schtasks /delete /TN Text2SQL_DailyGate /F
```

## 5. 立即手动触发一次（验证用；包装脚本会做去重）

```powershell
schtasks /run /TN Text2SQL_DailyGate
schtasks /run /TN Text2SQL_DailyGate_ONLOGON
```

或直接前台跑包装脚本（可看到完整输出）：

```powershell
# 只看计算，不跑门禁
powershell -NoProfile -ExecutionPolicy Bypass -File "…\eval\schedule\run_daily_gate.ps1" -DryRun

# 手动补跑某一天（必须显式 -ScheduledDate）
powershell -NoProfile -ExecutionPolicy Bypass -File "…\eval\schedule\run_daily_gate.ps1" `
  -ScheduledDate 2026-10-30 -TriggeredBy manual_backfill -Reason not_triggered
```

> `schtasks /run` 得到的 `Last Result=0` **不是自然触发证据**，只能证明“任务→包装器→去重→exit 0”链路可用。

## 6. 日志位置

| 内容 | 路径 |
| --- | --- |
| 包装脚本日志（两任务共用，含门禁全量输出） | `eval/reports/schedule/daily_gate_<yyyyMMdd>.log` |
| 并发锁 | `eval/reports/schedule/.daily_gate.lock`（运行中存在，`finally` 删除） |
| 门禁原件 | `eval/reports/daily_gate_<ts>.json` |
| 归档副本 | `eval/reports/D2R2L_DAY<n>_<ts>.json` |
| 可读摘要 | `eval/reports/D2R2L_DAY<n>_摘要.md` |
| 窗口台账 | `eval/reports/D2R2L_DAYS.json` |

> 注意：日志目录**只有** `eval/reports/schedule/`；不存在 `eval/schedule/logs/`。

## 7. 两个任务的关系

1. **同一包装器**：两者都执行 `run_daily_gate.ps1`，逻辑完全一致，不存在第二套实现。
2. **同一去重键**：都以 `effective_scheduled_date` 判重。主任务在 10:00 跑过 → 之后登录触发的 ONLOGON 命中同一天 → `exit 0`。
3. **同一把锁**：`.daily_gate.lock` 共用；两者在 10:00 附近并发时，后启动者 `exit 0`。
4. **ONLOGON 只在登录瞬间触发一次**：不补“登录之前错过的历史日期”（如 10-30 整天未登录、10-31 登录，ONLOGON 只会补 10-31，不会补 10-30）。历史日期补跑必须显式 `-ScheduledDate`。

## 8. 常见失败与处理

| 现象 | 原因 | 处理 |
| --- | --- | --- |
| 任务 `Last Result = 0x1` | 门禁判红（探针 flaky / smoke 失败 / 未登记 stable_fail） | **只读归因**，看 `eval/reports/D2R2L_DAY<n>_摘要.md` 与日志；不改码 |
| 任务 `Last Result = 0x2` | 包装脚本自身异常（Python/报告/JSON/路径问题） | 看日志首行时间戳定位；确认 `.venv\Scripts\python.exe` 存在、ES `localhost:9080` 可达 |
| 任务显示 `Running` 长时间不结束 | ES 不可达导致 smoke/探针超时 | 检查 ES；主任务 2 小时强杀、ONLOGON 1 小时强杀 |
| 日志出现 `锁被占用` | 另一任务正在跑，或残留锁未超时 | 正常跳过；确认无进程后等待 2 小时或手动删除 `.daily_gate.lock` |
| 日志出现 `stale lock removed` | 上次异常退出留下锁，已超过 2 小时 | 自动恢复，无需人工 |
| **未登录不运行** | 两任务都是 `InteractiveToken` | 保持登录；ONLOGON 会在下次登录时补跑当日 |
| **权限不足**（`Access is denied` / `0x80070005`） | 非管理员创建/修改任务被拒 | 用管理员 PowerShell 按 §2.4；或按 §2.3 重试 |
| **睡眠/关机错过 10:00** | 机器睡眠或关机 | 主任务 `StartWhenAvailable=true` 会在恢复后补跑；否则登录时由 ONLOGON 补当日 |
| 同日重复触发 | 手动 `/run` 叠加定时/登录触发 | 包装脚本按 `scheduled_date` 去重，第二次起 `exit 0` |
| 3 天窗口满了仍在触发 | 任务未卸载 | 包装脚本“不同日期 ≥ 3”时 `exit 0`；确认后可 `schtasks /delete` |

## 9. 单测

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File "eval\schedule\test_dedup_scheduled_date.ps1"
```

- 7 例：旧 Day1 回退去重、同日二次去重、新日期推进 DAY2、`manual_backfill` 标签、锁未超时跳过、锁超时清理后继续、窗口满跳过。
- 附加 3 条安全校验：真实台账 sha 未变、无新增门禁/归档报告、测试锁已清理。
- 全部使用临时台账 + `-DryRun` + 临时 `-LogDir`，**不产生门禁报告**。

## 10. Linux 参考

见同目录 `daily_gate.cron`（crontab 行 + 安装说明）；本环境以 Task Scheduler 为准。
