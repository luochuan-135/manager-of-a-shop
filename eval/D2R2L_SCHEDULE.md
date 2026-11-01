# D2R2-lite 每日门禁定时任务（Windows）交付记录

- 代码目录：`E:\Project\ai_product\xiangmu2zu\6_agentwenjiaoxitong\3_code\data-agent\data-agent`
- 操作系统：**Windows 11**（当前会话 **非管理员**）
- Shell：PowerShell 5
- 任务名：`Text2SQL_DailyGate`
- 触发：**每天 10:00**，首次 `2026-10-30 10:00:00`（窗口 Day2 起）
- 执行：`powershell.exe -NoProfile -ExecutionPolicy Bypass -WindowStyle Hidden -File "…\eval\schedule\run_daily_gate.ps1"`
- 工作目录：`E:\Project\ai_product\xiangmu2zu\6_agentwenjiaoxitong\3_code\data-agent\data-agent`
- 日志：`eval/reports/schedule/daily_gate_<yyyyMMdd>.log`
- 资产目录：`eval/schedule/`（`run_daily_gate.ps1` / `daily_gate_task.xml` / `daily_gate.cron` / `README.md`）

---

## 1. 注册命令（实际执行）

```powershell
schtasks /create /TN Text2SQL_DailyGate /XML "E:\Project\ai_product\xiangmu2zu\6_agentwenjiaoxitong\3_code\data-agent\data-agent\eval\schedule\daily_gate_task.xml" /F
```

实际结果（非管理员会话，**未提权即成功**）：

```text
SUCCESS: The scheduled task "Text2SQL_DailyGate" has successfully been created.
```

- 未出现 `Access is denied` / `0x80070005`，因此**无需**走“管理员 PowerShell”兜底；
- 备用注册方式（若 XML 方式在别的机器上被拒）：`schtasks /create /SC DAILY /ST 10:00 /TN Text2SQL_DailyGate /TR "powershell -NoProfile -File …\run_daily_gate.ps1"`（不带 `/RU`，以当前用户身份运行），详见 `eval/schedule/README.md` §2.2 / §2.3。

> `daily_gate_task.xml` 已保存为 **UTF-16**（BOM `FF FE`），符合 `schtasks /create /XML` 的编码要求。

## 2. `schtasks /query` 输出（原样）

命令：`schtasks /query /TN Text2SQL_DailyGate /V /FO LIST`

```text
Folder: \
HostName:                             LAPTOP-C92D47CN
TaskName:                             \Text2SQL_DailyGate
Next Run Time:                        2026/10/30 10:00:00
Status:                               Ready
Logon Mode:                           Interactive only
Last Run Time:                        1999/11/30 0:00:00
Last Result:                          267011
Author:                               Text2SQL
Task To Run:                          powershell.exe -NoProfile -ExecutionPolicy Bypass -WindowStyle Hidden -File "E:\Project\ai_product\xiangmu2zu\6_agentwenjiaoxitong\3_code\data-agent\data-agent\eval\schedule\run_daily_gate.ps1"
Start In:                             E:\Project\ai_product\xiangmu2zu\6_agentwenjiaoxitong\3_code\data-agent\data-agent
Comment:                              Text2SQL 每日门禁（smoke 12 + 五套探针，D2R2-lite 新口径，3 天窗口，幂等）
Scheduled Task State:                 Enabled
Idle Time:                            Disabled
Power Management:
Run As User:                          luochuan
Delete Task If Not Rescheduled:       Disabled
Stop Task If Runs X Hours and X Mins: 02:00:00
Schedule:                             Scheduling data is not available in this format.
Schedule Type:                        Daily
Start Time:                           10:00:00
Start Date:                           2026/10/30
End Date:                             N/A
Days:                                 Every 1 day(s)
Months:                               N/A
Repeat: Every:                        Disabled
Repeat: Until: Time:                  Disabled
Repeat: Until: Duration:              Disabled
Repeat: Stop If Still Running:        Disabled
```

说明：

- `Last Result: 267011` = `0x00041303` = `SCHED_S_TASK_HAS_NOT_RUN`（任务尚未运行过），注册后首次查询的正常值。
- `Logon Mode: Interactive only`：**用户未登录时不会运行**（见 §5 常见失败）。

## 3. 任务动作联通验证（非定时触发）

为确认“任务 → 包装脚本 → 同日去重 → exit 0”链路可用，手动触发了一次：

```text
schtasks /run /TN Text2SQL_DailyGate
SUCCESS: Attempted to run the scheduled task "Text2SQL_DailyGate".
```

触发后查询：

```text
Last Run Time:                        2026/10/29 17:35:12
Last Result:                          0
Status:                               Ready
Next Run Time:                        2026/10/30 10:00:00
```

包装脚本日志同步新增（`eval/reports/schedule/daily_gate_20261029.log`）：

```text
[2026-10-29 17:35:17] 开始：项目根=E:\...\data-agent；今天=2026-10-29
[2026-10-29 17:35:17] 台账已记录 1 天（窗口上限 3 天）
[2026-10-29 17:35:17] 今天 2026-10-29 已有记录（tag=D2R2L_DAY1），同日去重，不重复运行
```

结论：**任务动作端到端可用，同日去重生效，未产生重复报告**（`D2R2L_DAYS.json` 仍为 1 条）。

## 4. 触发验证状态（如实）

> **已注册，定时触发未验证**——本会话无法等到 `2026-10-30 10:00`。
> 待 **2026-10-30** 检查 `eval/reports/D2R2L_DAY2_*.json` 与 `eval/reports/schedule/daily_gate_20261030.log` 是否生成：
> - 生成且 `D2R2L_DAYS.json` 变为 2 天 → 定时触发成功；
> - 未生成 → 定时触发失败（未登录 / 睡眠错过 / 权限），按 §5 兜底手动补跑并登记。

## 5. 失败兜底

| 情形 | 处理 |
| --- | --- |
| **次日会话首件事** | 检查 `eval/reports/D2R2L_DAY2_*.json` 是否存在；不存在则手动跑 `eval/schedule/run_daily_gate.ps1`（或在代码目录跑 `daily_gate.py --tag D2R2L_DAY2` 后按 `README.md` 归档），并把结果登记进 `D2R2L_DAYS.json` |
| **未登录不运行**（`Interactive only`） | 保持会话登录；或改“无论用户是否登录都运行”（需保存凭据，通常要管理员） |
| **权限不足**（`Access is denied` / `0x80070005`） | 管理员 PowerShell 执行：`schtasks /create /TN Text2SQL_DailyGate /XML "…\daily_gate_task.xml" /F` |
| **睡眠/关机错过 10:00** | `StartWhenAvailable=true`，恢复后自动补跑；包装脚本同日去重，不会重复 |
| **门禁判红（Last Result = 1）** | 只读归因：看 `D2R2L_DAY2_摘要.md` 与日志；**不改码**，登记后另开修复轮次 |
| **包装脚本异常（Last Result = 2）** | 查日志定位（Python 路径 / ES 可达性 / 报告未生成 / JSON 解析） |
| **窗口满 3 天仍每天触发** | 包装脚本自动 `exit 0`；确认后可 `schtasks /delete /TN Text2SQL_DailyGate /F` 卸载 |

## 6. 同日去重逻辑

1. 读 `eval/reports/D2R2L_DAYS.json` 的 `days[].date`；
2. **今天日期已存在** → 直接 `exit 0`，**不跑门禁、不新增报告**（同日多次只算一次，沿用 `D2_DAILY_GATE_3DAYS.md` §1 规则 2）；
3. **已记录 3 天** → 直接 `exit 0`（窗口已满，不再跑）；
4. 否则 `n = 已记录天数 + 1`，`--tag D2R2L_DAY<n>`；
5. 报告归档 `D2R2L_DAY<n>_<ts>.json`，摘要 `D2R2L_DAY<n>_摘要.md`，台账追加 `{n, date, tag, report, verdict, exit}`；
6. 退出码：门禁非 0 原样透传（红 = 1）；包装脚本异常 = 2。

> 结果：同一天无论手动触发几次（含 `schtasks /run` 叠加定时触发），只有第一次会真正跑门禁，后续一律 `exit 0`。
