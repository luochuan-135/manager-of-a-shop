# Day3 前夜改造总结（2026-10-30 11:2x–12:1x）

> 范围：`eval/schedule/run_daily_gate.ps1`、`eval/schedule/test_dedup_scheduled_date.ps1`、
> 台账**追加** TEST 记录并作废；未改 `daily_gate.py` / `run_probes_D0.py` / `app/` / `prompts/` / `conf/` /
> 版本锁 / C5 数据与 split / holdout / 任何历史报告。

## 1. 改造前后对照

| 能力 | 改造前（sha `0C0BC56D…5ADC`） | 改造后（sha `5C7B3109…E15A`） |
| --- | --- | --- |
| Docker 未运行 | 只能干等端口，300s 后 `exit 2` | **自动拉起** Docker Desktop（`Start-Process`），单独计时 `-EngineWaitSeconds` |
| 等待上限 | `-ServiceWaitSeconds` 300s | **600s**（引擎与容器**分段**计时） |
| 日志区分 | 只有“环境未就绪” | `引擎原本就绪` / `引擎由本脚本拉起（耗时）` / `容器启动慢（等待 Xs）` 三类可区分 |
| 并发锁 | `Test-Path` → `New-Item`（非原子，存在竞态） | `File.Open(CreateNew)` **原子创建**；`IOException` → 看 age；30m stale 清理后重试 |
| `-DryRun` | 不持锁，路径上可能漏释放 | 与正式运行同一把原子锁，`try/finally` 统一释放 |
| 失败语义 | `exit 2` 不写台账 | 不变（拉起失败/超时也 `exit 2`，**不写台账/报告**） |

- 新参数：`-DockerDesktopPath`（默认 `C:\Program Files\Docker\Docker\Docker Desktop.exe`）、`-EngineWaitSeconds`（默认 0 → 同 `-ServiceWaitSeconds`）。

## 2. 单测

- 文件 `eval/schedule/test_dedup_scheduled_date.ps1`（sha `EDFA4A49…63F9`，UTF-8 BOM，Parser 0 错误）。
- 结果：**23 条全 PASS，`exit 0`** = 既有 C1–C15（15）+ C16 + C17a/C17b（3）+ S4 + S5（2）+ S1–S3 安全校验（3）。
- 新增用例要点：
  - **S4** 自愈成功：假启动器 + 假 `docker.cmd`（标记文件出现前失败、之后成功）→ 日志两条关键字、标记文件存在、`exit 0`（引擎段 16s）；
  - **S5** 自愈失败：`-DockerDesktopPath` 不存在 + `-ServicePorts 1` + 3s → `exit 2`、`拉起失败/超时`、台账 sha 未变、无新报告；
  - **C16** 默认 `-ServiceWaitSeconds` → 日志 `等待上限 600s`；
  - **C17a** 新鲜锁（20m）顺序两次 → 均 `exit 0` + `锁被占用`；**C17b** 陈旧锁（3h）→ `stale lock removed` + 继续 + 锁释放。
- 隔离：套件启动即把“恒成功的假 `docker.cmd`”前置到 PATH，**用例不依赖本机 Docker**；真实台账 sha 前后一致（`F9DFE88F…BDB6`）、无新增报告、无残留锁。

## 3. 自愈实测（真实停 Docker）

| 时刻 | 事件 |
| --- | --- |
| 11:36:1x | `DockerCli.exe -Shutdown` 优雅停止；`docker version` 失败 |
| 11:36:45 | `Docker 引擎未运行，尝试启动 Docker Desktop...` |
| 11:37:06 | `Docker 引擎就绪（耗时 21s，来源=已拉起）` |
| 11:38:53 | `环境就绪（耗时 107s，第 8 次检查通过）` |
| 11:38:53 | `将执行 tag=D2R2L_DAY3` → **`exit 0`**，总 **129s** |
| 11:39 | Docker Desktop 随启动它的终端命令结束被回收；四服务不可用 |
| 11:46–12:02 | 手动恢复：`wsl --shutdown` + **WMI 脱离进程树**拉起 → 引擎 25s；随后发现 `ragflow-server` 抢占 9080 致 ES 退出，停掉它后 ES 12:02:10 恢复 200 |

- 结论：**自愈逻辑有效**；本环境下“拉起进程的存活”受进程树策略影响，属运维风险，不是脚本逻辑缺陷。

## 4. 端到端 TEST 记录

- 命令：`run_daily_gate.ps1 -ScheduledDate 2030-01-01 -Tag D2R2L_TEST_SELFHEAL -CountsTowardWindow false`
- 结果：green、`exit 0`、**147s**；smoke 12/12、探针 stable 41/41、flaky 0、`holdout_run=false`。
- 报告：`eval/reports/D2R2L_TEST_SELFHEAL_20261030_120508.json`（含摘要 md）。
- 台账：追加该条后立即标 `invalidated=true` / `invalidated_reason=selftest` / `invalidated_at=2026-10-30T12:05:33+08:00`；
  **真实 Day 记录未改**，有效天数仍 **2/3**。
- 台账 sha：`F9DFE88F…BDB6` → `BF49CC31…B7AF`（仅新增 + 作废测试条目）。

## 5. 风险清单

| 风险 | 影响 | 现状 / 处置 |
| --- | --- | --- |
| 进程树回收 | 自愈拉起的 Docker 可能随宿主命令/任务结束而退出 | 本终端实测发生；任务计划场景待 Day3 观察，失败即 `exit 2` + 人工兜底 |
| 端口冲突 `ragflow-server` | 抢占 9080 → 项目 ES 失败 | 已停止 ragflow-server；**每日开机需确认 9080 归属**（见 §6.③） |
| 冷启动超 600s | Docker 崩溃 + 全量重建可能 >600s | 显式传更大 `-EngineWaitSeconds`；否则 `exit 2` 安全失败 |
| UAC / 非交互会话 | 拉起失败 | 本机实测无 UAC；失败即 `exit 2`，不污染台账 |
| 单次通过 ≠ 持续可用 | 容器可能随后退出 | 沿用 HTTP 200 主证据 + Day3 人工巡检 |

## 6. 缺口审计（必答四条）

### ① 拉起 Docker Desktop 是否可能弹 UAC 阻塞？

- **本机实测（非管理员 luochuan）**：11:36:45 与 11:46/12:00 两次拉起均**未弹 UAC**，进程正常启动、引擎 21–25s 就绪。
- 判断：Docker Desktop 为用户级安装（`Program Files` 可执行但服务已预先注册），常规启动不提权。
- 残余风险：若未来重装到需提权路径，或服务未注册，`Start-Process` 在**非交互会话**下无法弹窗 → 静默失败 →
  表现为 `exit 2`（安全失败）。**结论：本机不阻塞；非交互场景以 `exit 2` 兜底，不写台账。**

### ② 600s 是否覆盖容器冷启动（MySQL 初始化 / TEI 加载模型）？不够怎么办？

- 实测：引擎 21s + 容器 107s（ES/TEI 前 7 次未就绪，第 8 次通过），**总计 129s**，600s 余量约 4.6 倍。
- 分段设计已存在：引擎用 `-EngineWaitSeconds`，容器用 `-ServiceWaitSeconds`，互不挤占。
- 不够的场景：Docker 崩溃后全量重建（本晚 ES 恢复实际约 5 分钟以上）。处置优先级：
  1. 显式 `-EngineWaitSeconds 900`（或更大），**不建议**把两个阶段合并成一个大数；
  2. 仍失败 → `exit 2` 安全失败 → 按 `DAY3_BATTLE_PLAN.md §3.1` 人工恢复后 `_FIX` 补跑。
- **结论：600s 覆盖常规冷启动；极端重建场景用参数放大 + 人工兜底，参数化已具备。**

### ③ 自愈拉起是否会与 ONLOGON 同时启动两个 Docker Desktop 实例？

- 机制一：主任务与 ONLOGON **共用同一把原子锁**，后到者直接 `exit 0`，不会进入自愈分支。
- 机制二：即便两进程同时探测失败并同时 `Start-Process`，Docker Desktop 是**单实例应用**（第二次启动会激活已有实例，不会起第二个引擎）。
- 实测：连续两次 WMI/Start-Process 拉起，始终只有一组 `Docker Desktop`/`com.docker.backend` 进程、一个引擎。
- **结论：不会产生两个实例/两个引擎；最坏是多等一个 15s 探测周期。**

### ④ 锁原子化后是否仍可能“持锁进程崩溃导致锁残留”？30m 超时够不够？

- 可能：锁是**标记文件**而非持有句柄，进程崩溃不会自动删除文件 → 文件残留。
- 兜底：`age ≥ 30 分钟` 自动 `stale lock removed` 并重试原子创建；正常单次运行 2.5–5 分钟，远小于 30m。
- 影响：崩溃后 30 分钟内，同日再次触发会被 `锁被占用 → exit 0` 跳过（**不会双跑**，最坏是延迟到 30m 后由 ONLOGON/手动补跑）。
- **结论：30m 够用且偏保守；不建议缩短（会误杀正常长跑）。后续可加“锁内 pid 存活检测”，本轮不做（超范围）。**

## 7. 明日（Day3）清单

1. 09:50 前确认：Docker Desktop 在运行、四服务 3307/9080/6333/8081 全绿、`ragflow-server` 未占用 9080。
2. 10:00 后看日志：`Docker 引擎原本就绪` 或 `来源=已拉起`；总耗时 3–10 分钟属正常。
3. 10:10 / 10:20 按 `eval/DAY3_BATTLE_PLAN.md §2` 检查：`D2R2L_DAY3*`、两任务 `Last Result`、台账有效 3/3。
4. 若 `exit 2` 未写台账：人工起 Docker → `-Tag D2R2L_DAY3_FIX -ScheduledDate 2026-10-31 -CountsTowardWindow true`。
5. **禁止同日跑 Day4**；3 天满（有效 3/3）才谈 CI，不跑 holdout、不进 D3/C6。
6. 结束后复核四服务健康与台账 sha，记录到当日报告。

## 8. 本轮补充：WMI 脱离进程树（2026-10-30 12:2x–12:4x，改造⑤）

### 8.1 结论

- `run_daily_gate.ps1` 新增 `-DockerLauncher auto|wmi|start`（默认 `auto`）；`auto/wmi` 用
  `Invoke-CimMethod Win32_Process.Create`（`ProcessStartupInformation.ShowWindow=7`，取值依据见 §9）拉起，
  成功判据 `ReturnValue=0` 且 `ProcessId` 非空；失败回退 `Start-Process`（`launcher=start_fallback`）。
- sha：script `5C7B3109…E15A` → **`32EF4C7A…8610`**；test `EDFA4A49…63F9` → **`B3DC1B99…A2BE`**；
  台账**未改**（`BF49CC31…B7AF`）。
- 单测：**25 条全 PASS，exit 0**（C1–C17 20 条 + S4/S5 + S6/S7 + S1–S3）。
  S4 改走 `-DockerLauncher start`；S6（wmi+路径不存在→exit 2）；S7（wmi + `.vbs` → WMI rc=8 → 回退 → exit 0）。
- 真实脱离实测：停 Docker（进程 0、`docker version` exit 1）→ `-DryRun`（默认 auto）→
  WMI 拉起 PID 12060 → 引擎 **31s** → 四服务 **91s** → `将执行 tag=D2R2L_DAY3`、**exit 0**（总 123.4s）；
  **DryRun 进程退出后同一会话 `docker version` exit 0、`docker ps` 正常 → 脱离成功**。
- 父进程：WMI 创建进程父为 **`WmiPrvSE.exe`**（同法探针实测）；Docker 交接后最终 `Docker Desktop.exe`
  直接父为 `com.docker.backend.exe`，其根祖先仍为 WMI PID 12060（不挂在 PowerShell 下）。
- 收尾：四服务 3307 TCP、9080/6333/8081 HTTP 200 全绿；无残留锁；无新增台账/报告。

### 8.2 仍未解决项

1. **真实 Task Scheduler 任务树结束条件未复测**：本轮以“终端子进程退出后 Docker 仍存活”模拟；
   父进程已是 `WmiPrvSE`，理论上不被任务树回收，仍以 Day3 10:00 实跑观察为准。
2. **`ShowWindow=0/7` 已实测（见 §9）**：`0`（隐藏）**无效**（Electron 自行显示窗口）；最终固定 `7`（最小化）。
3. **Docker 进程交接**：WMI 创建的首个进程会退出并交接给 `com.docker.backend`，
   后续父进程检查需看“根祖先”，不能只看直接父名。
4. **Docker 自更新/交互升级**：升级可能重启引擎或要求交互，600s 后 `exit 2`（安全失败但会少跑一天）；
   Day3 前应确认 Docker 已更新完毕并关闭窗口期自动更新。
5. **`ragflow-server` 9080 冲突**仍需每日巡检（自愈不解决宿主机端口冲突）。

### 8.3 缺口审计（本轮四条）

#### ① `ShowWindow=0/7` 对托盘图标与用户可见性的影响（实测结论，详见 §9）

- **最终取 `7`（最小化）**，`0` 与 `1` 均不采用。实测 `7`：窗口最小化（`IsIconic=True`、`IsWindowVisible=True`），
  不遮挡屏幕；引擎 31s、四服务 91s、DryRun 总 123s、`exit 0`。
- `0`（隐藏）实测**无效**：Electron 应用忽略 STARTUPINFO 隐藏标志，主窗口仍显示
  （`MainWindowHandle=526168`、标题 `Containers - Docker Desktop`）。
- 托盘：Docker 条目在 `NotifyIconSettings` 中存在但 `IsPromoted` 为空，UI Automation 匹配 0 个元素 →
  **图标位于“隐藏的图标（溢出区）”，不在可见托盘条上**；需常驻可见时手动提升（`IsPromoted=1` + 重启 explorer，或拖到托盘）。

#### ② 无 WMI 权限时的行为（本机实测 + 回退策略）

- **本机实测（非管理员 luochuan）**：`Win32_Process.Create` 返回 `rc=0`、`ProcessId` 非空 → 有权限，
  成功脱离。WMI 探针同样返回父进程 `WmiPrvSE.exe`。
- **无权限时**：`Invoke-CimMethod` 抛 `Access denied`（或 `ReturnValue=5`）→ 被 `try/catch` 捕获 →
  日志 `WMI 启动失败（异常=… / rc=5）→ 回退 Start-Process` → 用 `Start-Process` 兜底（`launcher=start_fallback`）；
  若 `Start-Process` 也失败（非交互会话）→ `exit 2`，**不写台账/报告**。可用性优先，安全失败兜底。

#### ③ WMI 拉起的进程会不会被后续 Docker 自我更新/重启杀掉

- WMI 只决定**首次创建**时的父子关系（父 `WmiPrvSE`）；Docker Desktop 自更新/重启由其自身
  `com.docker.backend` 生命周期管理，会结束并重启相关进程。新进程由 backend 派生，
  **不会重新挂回 PowerShell/任务树**，因此“任务结束回收”的根因已消除。
- 但更新期间引擎会短暂不可用；若更新要求交互/提权，可能迟迟不恢复 → 表现为等待超时 `exit 2`（见 ④）。

#### ④ 若 Docker Desktop 版本升级需要交互，自愈是否会卡住（600s 后 exit 2 是否可接受）

- **会卡住**：脚本无法代替用户完成升级交互；表现为每 15s 重探失败，`-EngineWaitSeconds`（默认 600s）
  用尽 → `exit 2`（不跑门禁、不写报告、不写台账）。
- **可接受**：这是**安全失败**，不污染 3 天窗口；代价是当日少跑一次，可由人工升级后按
  `DAY3_BATTLE_PLAN.md §3.1` 用 `_FIX` 补跑。
- **处置**：Day3 前（09:50 巡检）确认 Docker 已是最新且无待重启更新，窗口期内关闭自动更新；
  如确需升级，预留足够时间并在升级完成后手动 `-DryRun` 验证。

## 9. ShowWindow 取值决策（2026-10-30 追加）

### 9.1 0 → 7 的实测依据

| 取值 | 结果 | 证据 |
| --- | --- | --- |
| `0`（SW_HIDE） | **无效** | WMI 拉起的 Docker Desktop 主窗口仍出现：`Get-Process "Docker Desktop"` 报 `MainWindowHandle=526168`、`MainWindowTitle="Containers - Docker Desktop"`，截图确认窗口弹出。原因：Electron 应用忽略 STARTUPINFO 隐藏标志并自行显示 Dashboard。 |
| `7`（SW_SHOWMINNOACTIVE） | **有效** | 窗口最小化：`IsIconic=True`、`IsWindowVisible=True`，标题仍为 `Containers - Docker Desktop`；不遮挡屏幕，引擎与四服务正常。 |

- 耗时两次一致：引擎 **31s**、四服务 **91s**、DryRun 总 **123s**、`exit 0`；退出后 `docker version`（28.5.1）可用 → **脱离进程树成功**。
- 决策：固定 **`7`**；`0` 与 `1` 均不采用。`run_daily_gate.ps1` new sha 以主控汇报为准。

### 9.2 托盘结论

- `HKCU\Control Panel\NotifyIconSettings` 存在 Docker 条目（`ExecutablePath=…\frontend\Docker Desktop.exe`，有 `IconSnapshot`），`IsPromoted` 为空。
- UI Automation 在桌面根按 `Docker Desktop` 查找 → **匹配 0 个元素** → 图标位于**“隐藏的图标（溢出区）”**，**不在可见托盘条上**。
- 提升方法：`IsPromoted=1` + 重启 explorer，或手动拖到托盘（**非阻断项**）。

### 9.3 对明日（Day3）无影响

- 最小化不影响自愈与门禁：引擎 31s、四服务 91s、DryRun 123s 与既有基线一致。
- 不遮挡屏幕，10:00 自动跑不会弹窗干扰；托盘是否常驻可见属可选运维优化，非阻断项，不影响 Day3 判定。
- 本轮仅更新 Markdown 文档；未改 `daily_gate.py`、`run_probes_D0.py`、`app/`、`prompts/`、`conf/`、版本锁、C5 数据/split、holdout、台账 JSON。
