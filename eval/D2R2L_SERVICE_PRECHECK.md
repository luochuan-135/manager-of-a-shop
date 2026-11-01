# D2R2L 环境前置检查（`Wait-ForServices`）

> 起因：2026-10-30 10:10 的 Day2 定时任务在 Docker 未就绪时补跑，产出“环境型 red”
> （`D2R2L_DAY2_20261030_101413.json`）。本文件说明包装器新增的服务前置检查口径。
> 实现位置：`eval/schedule/run_daily_gate.ps1` 的 `Wait-ForServices` / `Test-TcpPort` / `Test-HttpOk`。

## 1. 检查项

| 服务 | 宿主端口 | 检查方式 | 通过条件 |
| --- | --- | --- | --- |
| MySQL | **3307**（`3307->3306`，**不是 3306**） | 仅 TCP | `127.0.0.1:3307` 可连接（2s 超时） |
| Elasticsearch | 9080 | TCP + HTTP | TCP 可连 **且** `GET http://127.0.0.1:9080/` → **200** |
| Qdrant | 6333 | TCP + HTTP | TCP 可连 **且** `GET http://127.0.0.1:6333/collections` → **200** |
| TEI | 8081 | TCP + HTTP | TCP 可连 **且** `GET http://127.0.0.1:8081/info` → **200** |

- TCP：`[System.Net.Sockets.TcpClient]` + `BeginConnect('127.0.0.1', <port>)`，**超时 2s**。
- HTTP：`Invoke-WebRequest -UseBasicParsing -TimeoutSec 3`，**要求 `StatusCode=200`**（重定向/5xx 均判失败）。
- **HTTP 校验只对端口号属于默认集合 9080/6333/8081 启用**；`-ServicePorts` 传入非默认端口
  （如 3307，或单测的临时 `TcpListener` 随机端口）时**只做 TCP**，避免对未知服务误发请求。
- 参数：`-ServicePorts`（默认 `"3307,9080,6333,8081"`）、`-ServiceWaitSeconds`（默认 `300`）。

## 2. 超时策略

1. 首次检查立即执行；**每 15s 重试一次**，直到 `-ServiceWaitSeconds` 用尽。
2. 每轮逐个端口检查，日志记录失败项（如 `6333(HTTP /collections)`）。
3. 正式运行：检查发生在**获取锁之后、调用 `daily_gate.py` 之前**（持锁等待上限 300s ≪ 锁超时 30m）。
4. `-DryRun`：同样执行检查（用于演练“环境是否就绪”，但仍不跑门禁、不写报告、不改台账）。

## 3. 失败行为

| 结果 | 日志 | 行为 |
| --- | --- | --- |
| 就绪 | `环境就绪（耗时 Xs，第 N 次检查通过）` | 继续跑门禁 |
| 超时 | `环境未就绪：<失败端口/服务>，等待 Xs 后放弃 → exit 2（不跑门禁、不写报告、不写台账）` | **`exit 2`**，**不写台账** |

- 意义：**绝不产出“环境型 red”台账记录**——`exit 2` 是本脚本自身异常码，与门禁判定的 `0/1` 区分，
  以后任何 `exit=2` 的调度记录都代表“环境/脚本问题”，而不是业务红。
- 不写台账 ⇒ 同 `scheduled_date` 不会留下假记录 ⇒ 不需要事后手工作废。

## 4. 对 ONLOGON 同样生效

- 主任务 `Text2SQL_DailyGate` 与登录补偿 `Text2SQL_DailyGate_ONLOGON` **共用同一个包装器**
  `eval/schedule/run_daily_gate.ps1`，XML 里只传 `-NoProfile -ExecutionPolicy Bypass -WindowStyle Hidden -File`，
  因此前置检查对两者**一律生效**（参数走默认值：端口 3307/9080/6333/8081，等待 300s）。
- 本轮**未改任何 XML**；若未来要调整等待时长，改包装器默认值即可，无需重新注册任务。

## 5. 已知局限（必须知道）

1. **只验端口/HTTP 可达，不验 DB 可查询**：端口通 + HTTP 200 不代表 MySQL 已完成初始化、
   schema/数据可用（容器 `starting` 阶段也可能放行 HTTP）。真正的“可查询”只能靠门禁首条 SQL 暴露。
2. **Docker Desktop 冷启动可能 > 5 分钟**：默认等待 300s 可能不够，超时即 `exit 2`（安全失败，
   但当天会“少跑一次”）。处置见 `eval/DAY2_FIX_SUMMARY.md` §9：由主控确认服务就绪后再手工重跑，
   或临时调大 `-ServiceWaitSeconds`。
3. **TCP 通 ≠ 服务健康**：Docker Desktop 的端口代理在容器未就绪时也可能接受 TCP 连接
   （本轮实测 9080/6333/8081 **TCP 全通但 HTTP 超时**），因此 3307 只做 TCP 属于**较低置信度**检查，
   以 HTTP 200 为主证据。
4. **不做重试上限外的退避**：固定 15s 间隔，不做指数退避（避免脚本复杂化）。
5. **300s 只能兜“容器启动慢”，兜不住“Docker Desktop 没运行”**（本轮实测证据）：
   - 时间线：**10:13:51 Docker Desktop 启动 → 约 11:10 容器真正可用，约 1 小时**，期间还发生过一次
     Docker Desktop **退出并重拉**（处置：`wsl --shutdown` + 重启 Docker Desktop + 等待引擎）。
   - 表征：10:41:35 包装器实跑检查报 `6333(HTTP /collections)；8081(HTTP /info)；9080(HTTP /) → exit 2`
     （TCP 全通、HTTP 超时）；10:42 的 `-DryRun` 曾短暂 `环境就绪（耗时 0s）`，随后 Docker 退出重拉——
     说明单次通过也不等于持续可用。
   - 结论：**Docker Desktop 未运行时端口直接不可达/HTTP 不通，`Wait-ForServices` 只能一直等到 300s 超时再 `exit 2`**，
     也就是说 `Text2SQL_DailyGate_ONLOGON`（登录即跑）与主任务（10:00）**仍可能因环境未起而 `exit 2`**。
   - 处置：`exit 2` 是**安全失败**（不跑门禁、不写报告、不写台账，不污染窗口），
     此时按 `eval/DAY2_BATTLE_PLAN.md` 的战备清单**手动启动 Docker Desktop 并确认四服务后重跑**
     （重跑带 `-CountsTowardWindow true`，tag 用 `D2R2L_DAY<n>_FIX`）。

## 6. 自愈能力（2026-10-30 实测）

> 对应改造：`run_daily_gate.ps1` 的 `Ensure-DockerEngine`（`Wait-ForServices` 最前端）。
> 参数：`-DockerDesktopPath`（默认 `C:\Program Files\Docker\Docker\Docker Desktop.exe`）、
> `-EngineWaitSeconds`（默认与 `-ServiceWaitSeconds` 相同）、`-ServiceWaitSeconds` 默认 **600s**。

### 6.1 行为

| 场景 | 日志关键字 | 行为 |
| --- | --- | --- |
| 引擎原本可用 | `Docker 引擎原本就绪（来源=已运行）` | 直接进入四服务检查 |
| 引擎不可用 → 拉起成功 | `Docker 引擎未运行，尝试启动 Docker Desktop...` → `Docker 引擎就绪（耗时 Xs，来源=已拉起）` | 继续四服务检查 |
| 启动路径不存在 / 启动异常 / 引擎超时 | `Docker 引擎拉起失败/超时（路径=…，已等 Xs）→ exit 2` | **`exit 2`**，不写台账/报告 |
| 引擎已起、容器慢 | `环境检查第 N 次未通过（…），容器启动慢，15s 后重试（已等待 Xs / 上限 Ys）` | 每 15s 重试直到 600s |

- 探测：`docker version --format "{{.Server.Version}}"`，`$LASTEXITCODE=0` 即可用。
- `-DryRun` **同样执行自愈与等待**（用于验证），但仍不跑门禁、不写报告、不改台账。

### 6.2 实测（2026-10-30 11:36–11:39）

| 项 | 结果 |
| --- | --- |
| 停止方式 | `C:\Program Files\Docker\Docker\DockerCli.exe -Shutdown`（**4.50 无 `-Stop`**）→ `docker version` 失败 |
| 触发命令 | `run_daily_gate.ps1 -DryRun -ScheduledDate 2026-10-31 -CountsTowardWindow true` |
| 引擎自愈 | 11:36:45 `Docker 引擎未运行，尝试启动 Docker Desktop...` → 11:37:06 `引擎就绪（耗时 **21s**，来源=已拉起）` |
| 四服务 | 11:38:53 `环境就绪（耗时 **107s**，第 8 次检查通过）`（ES/TEI 容器慢，前 7 次失败） |
| 结果 | `将执行 tag=D2R2L_DAY3`，**`exit 0`**，总耗时 **129s** |
| 锁 | 原子创建 → 正常释放，无残留 |
| 结论 | **自愈路径可用**；600s 对“普通冷启动（引擎 ~21s + 容器 ~107s）”余量充足 |

### 6.3 仍存风险（实测暴露）

1. **进程树回收**：由包装器 `Start-Process` 拉起的 Docker Desktop，在“启动它的终端命令/进程树结束”时
   **可能被一并回收**（本终端环境实测：11:39 前后 Docker 进程全部消失、四服务随即不可用）。
   处置：手动恢复用 `wsl --shutdown` + 脱离进程树启动（WMI `Win32_Process.Create`）；任务计划场景需 Day3 观察。
2. **宿主机端口冲突**：`ragflow-server` 配置了 `9380->9080`，与项目 ES 的 `9080` 冲突。Docker 重启时它抢到 9080，
   导致 `elasticsearch` 退出（`Exited (255)`），`docker start` 报 `port is already allocated`；
   停止 `ragflow-server` 后 ES 正常（12:02:10 恢复 200）。**自愈只保证 Docker 引擎，不解决端口冲突**。
3. **冷启动超 600s 的极端场景**（Docker 崩溃重启 + 容器全量重建）仍需显式传更大的 `-EngineWaitSeconds`，
   否则 `exit 2`（安全失败）。
4. **UAC**：本机非管理员实测两次拉起未弹 UAC（用户级安装）；若安装路径/服务需提权，非交互会话可能静默失败（同样是 `exit 2`）。

## 7. 脱离进程树实测（2026-10-30 12:30–12:36）

> 对应改造⑤：`Ensure-DockerEngine` 新增 `-DockerLauncher`（`auto|wmi|start`，默认 `auto`）。
> `auto`/`wmi` 用 WMI `Win32_Process.Create`（`ProcessStartupInformation.ShowWindow=1`）拉起，
> 失败回退 `Start-Process`（`launcher=start_fallback`）；`start` 只用 `Start-Process`（测试/兜底）。

| 项 | 结果 |
| --- | --- |
| 停止 | `C:\Program Files\Docker\Docker\DockerCli.exe -Shutdown`（**实际路径无 `resources\`**；4.50 无 `-Stop`）→ `docker version` exit 1、Docker 进程 0 |
| 触发 | `run_daily_gate.ps1 -DryRun -ScheduledDate 2026-10-31 -CountsTowardWindow true`（默认 `auto`） |
| WMI 拉起 | 12:32:43 `尝试启动 Docker Desktop（WMI）` → `已通过 WMI 启动（PID=12060，已脱离任务进程树）` |
| 引擎耗时 | **31s**（12:33:14 `来源=已拉起，launcher=WMI`） |
| 四服务耗时 | **91s**（12:34:45 第 7 次检查通过；前 6 次 8081/9080 未就绪） |
| DryRun 结果 | `将执行 tag=D2R2L_DAY3`，**`exit 0`**，总 **123.4s** |
| 退出后 `docker version` | **exit 0，仍可用 → 脱离成功**（同一 PowerShell 会话、gate 子进程已退出） |
| 退出后 `docker ps` | 正常列出 9 个容器（ES/MySQL/Qdrant/TEI 等 Up） |
| 父进程名 | WMI 创建进程的父为 **`WmiPrvSE.exe`**（同法探针实测）；Docker 交接链 `Docker Desktop.exe ← com.docker.backend.exe ← com.docker.backend.exe ← WMI PID 12060（已退出）`，整条链不挂在 PowerShell 下 |
| 四服务收尾 | 3307 TCP、9080/6333/8081 HTTP 200 全绿 |

## 8. 静默启动实测：ShowWindow 0 vs 7（2026-10-30）

> 对应改造⑤的 `Start-DockerProcessViaWmi`：`ProcessStartupInformation.ShowWindow` 取值实测。

| 取值 | 结果 | 证据 |
| --- | --- | --- |
| `0`（SW_HIDE） | **无效** | WMI 拉起的 Docker Desktop 主窗口仍然出现：`Get-Process "Docker Desktop"` 报 `MainWindowHandle=526168`、`MainWindowTitle="Containers - Docker Desktop"`，截图确认窗口弹出。原因：Docker Desktop 是 Electron 应用，忽略 STARTUPINFO 隐藏标志并自行显示 Dashboard。 |
| `7`（SW_SHOWMINNOACTIVE） | **有效** | 窗口最小化：`IsIconic=True`、`IsWindowVisible=True`，标题仍为 `Containers - Docker Desktop`；不遮挡屏幕，引擎与四服务正常。 |

- 耗时（两次一致）：引擎 **31s**、四服务 **91s**、DryRun 总 **123s**、`exit 0`；脚本退出后 `docker version`（28.5.1）仍可用 → **脱离进程树成功**。
- 托盘可见性：`HKCU\Control Panel\NotifyIconSettings` 存在 Docker 条目（`ExecutablePath=…\frontend\Docker Desktop.exe`，有 `IconSnapshot`），`IsPromoted` 为空；UI Automation 在桌面根按 `Docker Desktop` 查找匹配 **0 个元素** → 图标在**“隐藏的图标（溢出区）”**，**不在可见托盘条上**。
- 提升方法：`IsPromoted=1` + 重启 explorer，或手动拖到托盘（**非阻断项**）。
- 结论：**固定 `ShowWindow=7`**；`0` 与 `1` 均不采用。`run_daily_gate.ps1` 新 sha256 以主控汇报为准。

