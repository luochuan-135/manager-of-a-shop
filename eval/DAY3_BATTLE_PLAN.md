# Day3 作战计划（scheduled_date=2026-10-31）

> 前置：2026-10-30 晚已完成“Docker 自愈 + 600s + 锁原子化”改造（见 `eval/schedule/CHANGELOG.md` 改造④）。
> 本计划只指导 **Day3 当天** 的观察与兜底，不改代码、不跑 holdout、不碰 C6/D3 之外的窗口。

## 1. 时间线

| 时刻 | 预期 |
| --- | --- |
| 10:00:00 | 主任务 `Text2SQL_DailyGate` 自动启动（无参数 → `scheduled_date=run_date=2026-10-31`，`counts=true`） |
| 10:00–10:10 | 若 Docker 未运行：日志 `Docker 引擎未运行，尝试启动 Docker Desktop...` → `Docker 引擎就绪（耗时 Xs，来源=已拉起）`；随后四服务等待（`容器启动慢` 重试日志） |
| 10:10 | 正常应已开始/完成门禁（门禁本体约 2.5 分钟）；若仍在等容器属正常 |
| 10:10–10:20 | 检查结果（见 §2） |
| 10:20 之后 | 如需人工补跑，按 §3 执行；**窗口已改为滚动 3 天**（11-01 起每天照跑，取最近 3 天评估），不再“窗口满即停止” |

**耗时预期**：自愈场景 3–10 分钟（引擎 20–60s + 容器 1–5 分钟 + 门禁 2.5 分钟）。
比平时（约 2.5 分钟）变长属**正常**，不是故障；只要最终 `exit 0` 且台账新增 Day3 即可。

**进程存活（2026-10-30 12:3x 已用 WMI 脱离）**：自愈拉起已改为 WMI `Win32_Process.Create`
（`-DockerLauncher auto`，默认），Docker Desktop 的根进程父为 `WmiPrvSE`，
**脱离任务进程树**；实测 DryRun 进程结束后 `docker version` 仍可用（详见 `eval/D2R2L_SERVICE_PRECHECK.md §7`）。
**窗口行为（实测）**：自愈以**最小化**方式拉起（`ShowWindow=7`，窗口 `IsIconic=True`，**不遮挡屏幕**，`0` 实测无效、`1` 未采用）；
托盘图标默认在“隐藏的图标（溢出区）”里，若需常驻可见需手动提升（`IsPromoted=1` + 重启 explorer，或拖到托盘）——**非阻断项**。
若 Day3 仍观测到“任务结束即回收”，回退 `-DockerLauncher start` 并在当日记录（该模式为本机已知会被回收的旧行为）。

## 2. 10:10 / 10:20 检查清单

```powershell
# 1) 两任务状态与退出码
schtasks /query /tn "Text2SQL_DailyGate" /v /fo LIST
schtasks /query /tn "Text2SQL_DailyGate_ONLOGON" /v /fo LIST
# 关注：Status / Last Run Time / Last Result（0=正常，1=门禁红，2=环境或脚本失败）

# 2) 本次报告是否落盘
Get-ChildItem .\eval\reports\D2R2L_DAY3* -ErrorAction SilentlyContinue
Get-ChildItem .\eval\reports\D2R2L_DAY3*_摘要.md -ErrorAction SilentlyContinue

# 3) 台账有效天数是否达到 3
$j = Get-Content .\eval\reports\D2R2L_DAYS.json -Raw -Encoding UTF8 | ConvertFrom-Json
$valid = $j.days | Where-Object { -not $_.invalidated -and ($_.counts_toward_window -ne $false) }
($valid | ForEach-Object { if ($_.scheduled_date) { $_.scheduled_date } else { $_.date } } | Sort-Object -Unique)
# 期望：2026-10-29, 2026-10-30, 2026-10-31 → 3/3

# 4) 当天日志
Get-Content .\eval\reports\schedule\daily_gate_20261031.log -Tail 60 -Encoding UTF8
```

**通过标准（三条全满足）**：
1. `D2R2L_DAY3*` 报告（json）与摘要存在；
2. 台账有效不同日期 = **3/3**（Day3 的 `verdict=green`）；
3. 主任务 / ONLOGON 最近一次 `Last Result=0`（或 ONLOGON 未触发属正常）。

## 3. 异常处置

### 3.1 10:10 仍 `exit 2` / 未写台账（Docker 拉起失败或四服务超时）

```powershell
# 1) 先人工起 Docker（若已在运行则跳过）；用 WMI 脱离进程树，避免随终端/任务结束被回收
$startup = New-CimInstance -ClassName Win32_ProcessStartup -ClientOnly -Property @{ ShowWindow = [uint16]7 }
Invoke-CimMethod -ClassName Win32_Process -MethodName Create -Arguments @{
    CommandLine = '"C:\Program Files\Docker\Docker\Docker Desktop.exe"'
    ProcessStartupInformation = $startup
}
# 2) 等四服务（3307/9080/6333/8081）全部 HTTP 200 / TCP 通
# 3) 同日补跑（跨日不适用；10-31 当天 run_date=scheduled_date，counts 显式 true）
.\eval\schedule\run_daily_gate.ps1 -ScheduledDate 2026-10-31 -TriggeredBy manual_backfill `
    -Reason "day3_env_selfheal_failed" -Tag D2R2L_DAY3_FIX -CountsTowardWindow true
```

- `exit 2` 是**安全失败**：没有写台账/报告，不会污染窗口；
- 补跑成功后台账有效天数应为 3/3。

### 3.2 门禁 `exit 1`（红）——先只读归因，不改码

| 红的原因 | 判定 | 处置 |
| --- | --- | --- |
| smoke/探针大面积 `execution_error`（`WinError 1225` / `ClientConnectorError` 等） | **环境型** | 把该条标 `invalidated=true` / `invalidated_reason=environment_not_ready_invalid`，待四服务稳定后按 §3.1 用 `_FIX` 补跑 |
| 少量稳定失败、可复现的业务错误 | **业务型** | **不改码**，记录并升级决策；当日仍保留该条 red 记录 |

### 3.3 日志出现“锁被占用”

- 说明主任务与 ONLOGON 同时触发，属**预期去重**；看 `Last Result=0` 即正常，无需干预。
- 若 `锁被占用` 连续出现且始终没有报告，按 §3.1 检查是否前一次运行卡死（锁 30 分钟后自动 stale 清理）。

## 4. 判定表

| 现象 | 判定 | 动作 |
| --- | --- | --- |
| 10:00 后无日志、无任务启动记录 | **未触发** | 查任务 `Status/Next Run Time`；确认后按 §3.1 同日补跑（`_FIX`） |
| `<scheduled_date> 已有记录` 且台账无 10-31 | **去重误判** | 检查台账是否已有 10-31 条目（含 `date` 回退）；不应出现则记录证据，不擅自改台账 |
| `Docker 引擎拉起失败/超时` 或 `环境未就绪` → `exit 2` | **环境失败** | 人工起 Docker + §3.1 `_FIX` 补跑 |
| 门禁 `exit 1` + 大面积 execution_error | **环境型红** | 标 `invalidated` + `_FIX` 补跑 |
| 门禁 `exit 1` + 可复现业务失败 | **业务红** | 只读归因，升级决策，不改码 |
| `exit 0` 且台账 3/3 | **Day3 成功** | 3/3 达成后进入**滚动窗口**：11-01 起每天照跑（`DAY4`、`DAY5`…），窗口取最近 3 天评估；旧日期标 `in_window=false` 保留 |

## 5. 铁律

- **窗口 = 滚动 3 天**（2026-10-31 改造⑥）：**每天照跑，取最近 3 个有效日期评估**；
  不再存在“窗口满 3 天 → 跳过”的旧行为。同日重复运行仍由同日去重挡住（1 次/自然日）。
- **3 天满（有效 3/3）才谈 CI**；未满前不挂 CI、不跑 holdout、不进 D3/C6。
- 不修改 `daily_gate.py`、`app/`、`prompts/`、`conf/`、版本锁、C5 数据/split、历史报告。
- 任何人工补跑都必须显式 `-ScheduledDate` 与 `-CountsTowardWindow`，并在 `-Reason` 写清根因。

## 6. 托盘图标处理（延后，2026-10-30 决策）

- 现状：`ShowWindow=7`（最小化启动，实测不遮挡屏幕）；托盘图标存在但位于 **“隐藏的图标（溢出区）”**（`NotifyIconSettings` 中 `IsPromoted` 为空，UIA 在可见托盘区匹配 0 个元素）。
- **决策：本次不重启 explorer、不改注册表**，等 Day3 自愈跑完后再处理，避免今天动桌面shell影响战备。
- Day3 收口后（确认台账 3/3）可选二选一：
  1. **手动**把 Docker 图标从“隐藏的图标”拖到托盘条（一次性，无需重启）；
  2. 或把 `HKCU\Control Panel\NotifyIconSettings` 对应项的 `IsPromoted` 设为 `1` 并重启 explorer（桌面闪断约 5 秒）。
- 非阻断项：图标不可见不影响引擎、容器、门禁与任何指标。

## 7. 后续

Day3 已完成（2026-10-31 09:30 green，窗口 3/3）。**11-01 及以后请看 `eval/DAY4_BATTLE_PLAN.md`**：日期制 tag、`rolling_window` 首次写入、引擎异常自愈三项检查都在那里。
