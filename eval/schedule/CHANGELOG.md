# 调度配置变更记录（eval/schedule/）

## 2026-11-04 14:10 —— MySQL 宿主端口迁移 3307 → 13307（Windows 排除段）

### 背景

- Docker/WSL 重启后，Windows TCP 排除段变为 `3011-3210`、`3307-3806` 等；3307 无法绑定，`docker ps` 只显示 `3306/tcp`，宿主门禁 TCP 3307 被拒绝。
- 容器内 API 仍 healthy（走内部 3306），但宿主 `daily_gate` 会失败。

### 改动

1. 基础 compose `2_ziliao/docker/docker-compose.yaml`：mysql `13307:3306`。
2. 宿主配置 `conf/app_config.yaml`：`db_meta` / `db_dw` port=13307。
3. `deploy/bootstrap.ps1`、`eval/schedule/check_health.ps1`、`eval/schedule/run_daily_gate.ps1` 默认端口同步为 `13307,9080,6333,8081`。
4. `deploy/README.md`、`eval/CI_DAILY_GATE.md`、`eval/CI_SELF_HOSTED_RUNNER.md`、`eval/D3_PLAN.md` 同步 13307；历史验收记录保留 3307 作为迁移前事实。

### 验证

- `docker ps mysql` → `0.0.0.0:13307->3306/tcp`；宿主 TCP 13307 可连接。
- `check_health.ps1`：mysql(13307)/ES/Qdrant/TEI 全 OK，exit 0。
- `bootstrap.ps1 -SkipBuild`：api healthy，exit 0。
- `run_daily_gate.ps1 -DryRun -ScheduledDate 2026-11-04`：同日去重 exit 0。

## 2026-11-04 10:2x —— 四服务显式启动 + 等待 900s + PID 存活锁（改造⑤）

### 背景

- 11-03 门禁在 MySQL 3307 上空等 5 分钟：MySQL 自身日志显示引擎就绪后 13 分钟才启动——不是 OOM、也不是端口冲突，而是 Docker Desktop 冷启动时容器排队拉起。
- 11-04 ONLOGON 运行被 Ctrl+C/任务结束终止（计划任务 `Last Result=-1073741510`），未走 `finally`，残留锁又挡住主任务，导致当天没有产出任何门禁记录。

### 改动点

1. `Wait-ForServices` 在 `Ensure-DockerEngine` 成功后调用新增的 `Start-BaseServices`：显式 `docker start mysql/elasticsearch/qdrant/embedding`，不再依赖 Docker Desktop 的自动重启队列。
2. `-ServiceWaitSeconds` 默认 **600 → 900**（`Wait-ForServices` 内部默认同步；注释与测试断言同步）。
3. `Enter-DailyGateLock` **先解析 pid 并用 `Get-Process` 判活**：pid 已不存在 → 立即删锁并继续；pid 存活才按 age 判占用。覆盖“任务被硬终止、锁未释放”的场景。
4. 测试：新增 `C6b 锁PID已死则立即清理`；`C5/C6/C17a` 改用测试进程真实 PID；`C16` 断言默认 `900s`。

### 验证证据

| 项 | 结果 |
| --- | --- |
| `docker stop mysql` 后 `-DryRun` | 日志 `基础服务已显式启动：mysql` → `环境就绪（耗时 0s，第 1 次检查通过）`，`exit 0` |
| 真实环境 `-DryRun` | 四服务 `已运行`，`环境就绪 0s`，锁正常释放 |
| `test_dedup_scheduled_date.ps1` | **34/34 PASS**，`exit 0` |
| 真实台账 | sha256 前后一致；DryRun 不写报告、不改台账 |

### 已知取舍

- 900s 只是兜底；正常情况下显式启动后四服务在数十秒内就绪（TEI 模型预热约 2 分钟）。
- 计划任务被硬终止的根因（交互式控制台 Ctrl+C）没有在 Task Scheduler 日志中留下可追溯证据；本轮以“PID 判活 + 立即清理”保证下一次触发能接管，未改动任务启动方式。


## 2026-10-29 17:5x —— scheduled_date 去重 + 并发锁（改造①）

### 改前 / 改后

| 文件 | 改前 sha256 | 改后 sha256 |
| --- | --- | --- |
| `eval/schedule/run_daily_gate.ps1` | `9827A24BDD242E11C2898D3594464D84CDDA85FA8B6EB2112B343AC8C88A2EAA` | `4DA924EB370E0B5C49A881F1A60E2B7EDB1714E997B0CB1717535EF49A44E875` |
| `eval/schedule/test_dedup_scheduled_date.ps1`（新增） | — | `A3D53BFE0A4FA33F65A5FD6BA819281B61007E4D222C0793EA436AC8D2611885` |

- 编码：两文件均 **UTF-8 BOM**（PowerShell 5.1 正确识别中文的前提）；`Parser::ParseFile` 0 错误。
- 未改：`eval/daily_gate.py`、`eval/run_probes_D0.py`、`app/`、`prompts/`、`conf/`、三份版本锁、`uv.lock`、C5 数据集/split、holdout 文件。

### 改动点

1. **去重键**：`days[].date`（run_date 语义）→ **`effective_scheduled_date`**（`scheduled_date` 优先，缺失回退 `date` → `run_date`）。旧 Day1（仅 `date=2026-10-29`）自动回退，**不丢弃、不重计**。
2. **窗口计数**：记录条数 `days.Count >= 3` → **不同 `effective_scheduled_date` 数量 ≥ 3**；`n = 不同日期数 + 1`。
3. **并发锁**：新增 `eval/reports/schedule/.daily_gate.lock`（pid / created / scheduled_date / run_date / triggered_by）。
   - 存在且 `age < 2h` → 记日志“锁被占用”→ `exit 0`；
   - `age ≥ 2h` → 记日志“stale lock removed”→ 删除后继续；
   - `finally` 内释放；主任务与 ONLOGON **共用同一把锁**。
4. **新增参数**：`-ScheduledDate`（默认今天）、`-TriggeredBy`（`scheduled`/`manual_backfill`）、`-Reason`、`-DryRun`、`-LedgerPath`、`-LogDir`（**仅供单测隔离日志，默认仍是 `eval/reports/schedule`**）。
5. **台账字段**：在原有 `n/tag/report/verdict/exit` 之外新增 `scheduled_date`、`run_date`、`triggered_by`、`reason`、`counts_toward_window`。
6. **`-DryRun` 语义**：只做去重/窗口/锁检查并打印 `将执行 tag=…`，**不调用 `daily_gate.py`、不写报告、不改台账**，`exit 0`。
7. **退出码契约不变**：`0` 绿/黄/跳过；门禁非 0 原样透传（`1` = 红）；脚本异常 `2`。

### 验证证据（本轮）

| 项 | 结果 |
| --- | --- |
| 单测 `test_dedup_scheduled_date.ps1` | 7 例 + 3 条安全校验 **全部 PASS**，`exit 0`（两次执行均为 0） |
| 真实 `-DryRun`（默认参数） | 日志 `scheduled_date=2026-10-29 已有记录(tag=D2R2L_DAY1) → 去重 exit 0`，`exit 0` |
| 真实台账 | 仍 **1 条**，sha256 前后一致 `27D46532…0F5C` |
| 真实报告目录 | 无新增 `daily_gate_*` / `D2R2L_DAY2_*` |

### 对应风险

| 风险 | 改造前 | 改造后 |
| --- | --- | --- |
| **E3 窗口被拉长**（10-30 漏跑、10-31 补跑时把补跑日当作窗口日） | 按 `date` 去重 → 会把窗口变成 10-29/10-31/11-01 | 按 `scheduled_date` 去重与计数；补跑显式传 `-ScheduledDate 2026-10-30` → 窗口归属不再漂移。**但“跨日补跑是否计入窗口”仍 pending_user_decision**（见 `eval/D2R2L_WINDOW_PENDING.md`），脚本只按默认 `true` 记录并写日志，不擅自改语义 |
| **E4 并发重复跑**（10:00 定时与手动/登录触发同时启动） | 无锁，两个进程都可能跑门禁并各自归档 | 共用锁文件；后启动者 `exit 0`；残留锁 2h 后自动清理 |

### 回滚

```powershell
# 恢复旧版脚本内容（如有备份），并删除新增文件
Remove-Item "eval\schedule\test_dedup_scheduled_date.ps1" -Force
# 锁目录残留清理（正常不会存在）
Remove-Item "eval\reports\schedule\.daily_gate.lock" -Force -ErrorAction SilentlyContinue
```

---

## 2026-10-29 晚间 —— `counts_toward_window` 防炸雷 + 锁超时 30m + 方案 A 固化（改造②）

### 改前 / 改后 sha256

| 文件 | 改前 sha256 | 改后 sha256 |
| --- | --- | --- |
| `eval/schedule/run_daily_gate.ps1` | `4DA924EB370E0B5C49A881F1A60E2B7EDB1714E997B0CB1717535EF49A44E875` | `7C463E53DF5C6162C44E9F73421D7F94C6A4105E945EDAF9F785E6108757DCF8` |
| `eval/schedule/test_dedup_scheduled_date.ps1` | `A3D53BFE0A4FA33F65A5FD6BA819281B61007E4D222C0793EA436AC8D2611885` | `2E301414FDF541F7C51FD2984DFD9E4816DC91344134D43D1284410E5E456BBA` |
| `eval/schedule/daily_gate_task.xml` | `2A9250328575AFF5649E4714C1B085251A8EFC1D366749AE9272AC3C7937B962` | **未改**（同 sha，mtime 仍 2026/10/29 17:31:59） |
| `eval/schedule/daily_gate_onlogon.xml` | `F9BF6420769958A705A412A42DE8E35D373F5DFED6A8DD1B5424DE36F2BD3AFE` | **未改**（同 sha，mtime 仍 2026/10/29 18:00:11） |

- 编码：两 ps1 仍为 **UTF-8 BOM**（BOM 字节 `239,187,191`），`Parser::ParseFile` **0 错误**。
- 未改：`eval/daily_gate.py`、`eval/run_probes_D0.py`、`app/`、`prompts/`、`conf/`、三份版本锁、`uv.lock`、C5 数据集/split、holdout。

### 改动点

1. **新增参数**
   - `-CountsTowardWindow`（三态：未传 / `true` / `false`）。
     **实现偏差说明**：规格要求 `[Nullable[bool]]`，但 PowerShell 5.1 在**参数绑定阶段**就拒绝
     字面量 `true|false`（`Cannot convert value "System.String" to type "System.Nullable[System.Boolean]"`，
     实测 exit 1）。因此改为 `[object]` 入参并在脚本内归一化（接受 `true/false/1/0/$true/$false`），
     语义仍是三态，`-CountsTowardWindow true|false` 可直接用。
   - `-LockTimeoutMinutes`（`[int]`，默认 **30**），替换原 `$LockTimeoutHours = 2` 硬编码。
2. **跨日必传（防炸雷核心）**
   - `$runDate` = 今天；`$schedDate` = `-ScheduledDate`（缺省=runDate）；`$crossDay = $schedDate -ne $runDate`；
   - `$crossDay` 且未传 → 日志 `跨日补跑必须显式指定 -CountsTowardWindow true|false，已中止` + **`exit 2`**；
   - `$crossDay` 且已传 → `$counts = $CountsTowardWindow`；
   - 同日 → 未传则 `$counts = $true`，传了则用显式值；
   - **自动触发路径（任务 XML 无参数）**：`scheduled_date = run_date` → 永不走中止分支。
   - `-DryRun` 同样执行该校验（便于测跨日报错），之后不跑门禁、不写报告、不改台账。
3. **台账**：`counts_toward_window = $counts`（**布尔**，不再是 `"pending"`/固定 `true`）；删除原“跨日补跑按默认 true 记录、pending_user_decision”的提示日志。
4. **窗口计数过滤（方案 A）**：新增 `Test-CountsTowardWindow`；不同 `effective_scheduled_date` 仅在
   `counts_toward_window != false` 的行上统计；`n = 计入窗口的不同日期数 + 1`。
   **去重仍按全部记录**的 `effective_scheduled_date`（已记录的日期不会重复跑）。
5. **锁**：日志写阈值（`age=… < 30 分钟，阈值 1800s` / `>= 30 分钟 / 1800s`）；`finally` 释放不变。
6. **不变**：去重键、`tag` 规则（`D2R2L_DAY<n>` + `_MANUAL`）、退出码 `0/1/2`、日志路径
   `eval/reports/schedule/daily_gate_<yyyyMMdd>.log`、报告归档与摘要。

### 单测更新（`test_dedup_scheduled_date.ps1`）

| 变更 | 说明 |
| --- | --- |
| C1–C7 | 补 `-CountsTowardWindow true`（跨日用例在新规则下必须显式；同时让套件不再依赖“当天日期”假设） |
| C5 | 锁老化改为 **20 分钟**（证明 `< 30m` 阈值 → 跳过） |
| C6 | 保留 3 小时老化，断言日志含 `30 分钟`（证明 `≥ 30m` → 清理残留并继续） |
| **C8（新增）** | 跨日缺 `-CountsTowardWindow` → **exit 2** 且日志含 `跨日补跑必须显式指定` |
| **C9（新增）** | 跨日传 `true` → exit 0、打印 `tag=D2R2L_DAY2`、日志 `counts_toward_window=True` |
| **C10（新增）** | 3 条记录中 1 条 `counts=false` → 计入窗口仍 2 天（日志 `不计入窗口 1 个`），推进到 `tag=D2R2L_DAY3` |

- 实测：**13 条全 PASS，`exit 0`**（10 用例 + 3 条安全校验：真实台账 sha 未变 `27D46532…0F5C`、无新增报告、测试锁已清理）。

### 重新注册与防炸雷实测

| 项 | 结果 |
| --- | --- |
| `schtasks /create /TN Text2SQL_DailyGate /XML … /F` | `SUCCESS`，`$LASTEXITCODE=0` |
| `schtasks /create /TN Text2SQL_DailyGate_ONLOGON /XML … /F` | `SUCCESS`，`$LASTEXITCODE=0` |
| 主任务 query | `Status=Ready`、`Next Run Time=2026/10/30 10:00:00`、`Last Run Time=2026/10/29 21:54:54`、`Last Result=0`、`Logon Mode=Interactive only` |
| ONLOGON query | `Status=Ready`、`Next Run Time=N/A`、`Schedule Type=At logon time`、`Last Run Time=2026/10/29 21:55:11`、`Last Result=0` |
| 主任务 `/run`（无参数） | 日志 `同日运行…counts_toward_window=true（默认）` → `去重 exit 0`；**无缺参/中止/参数错误**；`Last Result=0` |
| ONLOGON `/run`（无参数） | 同上；`Last Result=0` |
| 副作用 | 台账仍 **1 条**、sha `27D46532…0F5C`；无新增 `daily_gate_*` / `D2R2L_DAY2_*`；无残留锁 |
| 跨日报错实测（临时台账 + `-DryRun`） | 缺参 → `exit 2` + `跨日补跑必须显式指定`；传 `true` → `exit 0` + `tag=D2R2L_DAY2` |

### XML 说明

两个 XML 的 `<Arguments>` **均未改动**（仍只有 `-NoProfile -ExecutionPolicy Bypass -WindowStyle Hidden -File "…run_daily_gate.ps1"`，无任何业务参数），
`<WorkingDirectory>` 指向代码根，`<ExecutionTimeLimit>` 主任务 `PT2H` / ONLOGON `PT1H`，均核对无误。
→ **自动触发走默认值（`counts=true`），不会因缺参中止。**

### 回滚

```powershell
# 恢复旧版脚本（sha 4DA924EB…E875，如有备份）
# 或把 -CountsTowardWindow 分支与 Test-CountsTowardWindow 过滤回退，锁超时恢复 $LockTimeoutHours = 2
Remove-Item "eval\reports\schedule\.daily_gate.lock" -Force -ErrorAction SilentlyContinue
```

---

## 2026-10-30 10:3x —— 环境前置检查（防炸雷 2.0）+ invalidated 作废语义（改造③）

### 事故（10:30 误报 red）

| 时间 | 事件 |
| --- | --- |
| 2026-10-30 10:09:50 | 机器开机 |
| 2026-10-30 10:10 | 主任务 `Text2SQL_DailyGate` 因 XML `StartWhenAvailable=true` 立即补跑 |
| 2026-10-30 10:13:51 | **Docker Desktop 才启动**（容器未就绪） |
| 2026-10-30 10:14:13 | `D2R2L_DAY2_20261030_101413.json` 落盘，`verdict=red`、`exit=1`；smoke/探针大面积 `execution_error`（`WinError 1225` / `ClientConnectorError`） |

- 结论：**环境未就绪，不是业务缺陷**；但台账被写入 `D2R2L_DAY<n>`（`counts_toward_window=true`、`verdict=red`），会污染 3 天窗口。
- 修复方向：①门禁前先验服务；②作废该条记录并让作废记录不再阻塞重跑。

### 改前 / 改后 sha256

| 文件 | 改前 sha256 | 改后 sha256 |
| --- | --- | --- |
| `eval/schedule/run_daily_gate.ps1` | `7C463E53DF5C6162C44E9F73421D7F94C6A4105E945EDAF9F785E6108757DCF8` | `0C0BC56D422970CA7CAEBCD901BBFED89A1192EBDC8C21A8527F00F2A4825ADC` |
| `eval/schedule/test_dedup_scheduled_date.ps1` | `2E301414FDF541F7C51FD2984DFD9E4816DC91344134D43D1284410E5E456BBA` | `0D5A23243B42171BB3DF0928DD4DC363CCC5E6B93BFEEBC99E0209095B6B498E` |
| `eval/reports/D2R2L_DAYS.json` | `0E3021164AA0016D627241DE088A7EDB71EFB57906100CEEAB204F2AABA59E6A` | `6BD173EF3F4C2F443072259E7B860B200EC3D95DE8BEFF7B0FEB5E450CAC8D9B` |
| `eval/schedule/daily_gate_task.xml` / `daily_gate_onlogon.xml` | — | **未改**（本轮不动 XML） |

- 编码：两 ps1 仍为 **UTF-8 BOM**（`239,187,191`），`Parser::ParseFile` **0 错误**。
- 未改：`eval/daily_gate.py`、`eval/run_probes_D0.py`、`app/`、`prompts/`、`conf/`、版本锁、C5 数据/split、holdout。

### 改动点

1. **新增参数**
   - `-ServicePorts`（默认 `"3307,9080,6333,8081"`）——宿主端口，**MySQL 是 3307（`3307->3306`），不是 3306**；
   - `-ServiceWaitSeconds`（默认 `300`）；
   - `-Tag`（可选，覆盖自动 tag：报告名与台账 `tag` 都用它；`n` 仍按“窗口有效天数 + 1”；去重仍按 `scheduled_date`）。
2. **新增 `Wait-ForServices`**（正式运行在**拿锁之后、`daily_gate.py` 之前**；`-DryRun` 同样执行）：
   - 每个端口 `[System.Net.Sockets.TcpClient]` 连 `127.0.0.1:<port>`，超时 2s；
   - **9080/6333/8081** 额外 `Invoke-WebRequest -UseBasicParsing -TimeoutSec 3` 要求 `StatusCode=200`（ES `/`、Qdrant `/collections`、TEI `/info`）；3307 只做 TCP；**HTTP 校验只在端口号属于默认集合时启用**，非默认端口（含单测随机端口）只做 TCP；
   - 每 15s 重试，直到 `-ServiceWaitSeconds` 超时；
   - 超时 → 日志 `环境未就绪：<失败端口/服务>，等待 Xs 后放弃 → exit 2`，**exit 2，不跑门禁、不写报告、不写台账**；就绪 → `环境就绪（耗时 Xs）` 继续。
3. **`invalidated` 语义**（关键修复）
   - 读取：`invalidated=true` 的记录**既不计数、也不参与去重**；
   - `counts_toward_window=false` 且未标 `invalidated` 的记录**仍参与去重**（仅不计入窗口，保持 C10 方案 A 语义）；
   - 新写入记录显式带 `invalidated=false`。
4. **不变**：同日缺省 `counts=true`、跨日缺参 `exit 2`、锁 30m、退出码 `0/1/2`、报告归档与摘要格式。

### 单测（`test_dedup_scheduled_date.ps1`）

| 变更 | 说明 |
| --- | --- |
| C1–C12 | 追加 `-ServicePorts <临时 TcpListener 随机端口>`（套件启动时起监听器，用例不依赖本机 Docker，也不等 300s） |
| C8 | 跨日日期由固定 `2026-10-30` 改为 `(Get-Date).AddDays(1)`（固定日期在 10-30 当天会退化成同日，用例失效） |
| **C11（新增）** | 台账含 `invalidated=true` 的同 `scheduled_date` 记录 → **不阻塞**，打印“将执行” |
| **C12（新增）** | `invalidated=true` 不计入窗口（即使 `counts_toward_window=true`），与 C10 区分 |
| **C13（新增）** | 环境检查超时（`-ServicePorts 1` + `-ServiceWaitSeconds 1`）→ `exit 2`、未打印“将执行”、临时台账 sha 未变 |
| **C14（新增）** | 环境检查通过（随机端口仅 TCP）→ `环境就绪` → 正常打印 `tag=D2R2L_DAY2` |
| **C15（新增）** | `-Tag D2R2L_DAY2_FIX` → DryRun 输出含指定 tag、日志含“-Tag 覆盖生效” |

- 实测：**18 条全 PASS**（15 用例 + 3 条安全校验），`exit 0`；真实台账 sha `6BD173EF…8D9B` 前后一致、无新增报告、无残留锁。

### 实测补充（本轮自检）

| 项 | 结果 |
| --- | --- |
| 默认端口 `-DryRun`（`-ServiceWaitSeconds 10`） | **`exit 2`**：`环境未就绪：6333(HTTP /collections)；8081(HTTP /info)；9080(HTTP /)` → 证明 HTTP 校验能在“端口通但容器没起”时拦住（TCP 三项均通过） |
| 仅 `-ServicePorts 3307 -ServiceWaitSeconds 5` 的 `-DryRun` | `环境就绪（耗时 0s）` → `将执行 tag=D2R2L_DAY2_FIX`，`exit 0`，台账 sha 未变 |

### 回滚

```powershell
# 回退到改造②版本（sha 7C463E53…DCF8），并去掉台账 Day2 的 invalidated 字段
Remove-Item "eval\reports\schedule\.daily_gate.lock" -Force -ErrorAction SilentlyContinue
```

---

## 2026-10-30 11:2x–12:0x —— Docker 自愈 + 等待 600s + 锁原子化（改造④）

### 动机（今早 10:10 事故）

- 10:09:50 开机 → 10:10 主任务/ONLOGON 立即补跑，**Docker Desktop 尚未运行**（10:13:51 才起）。
- 旧版 `Wait-ForServices` 只能干等 300s；端口不可达 → `exit 2`，当日漏跑；
  10:14:13 的 `D2R2L_DAY2` 更是环境型 red（已 `invalidated`）。
- 旧锁是“先 `Test-Path` 再 `New-Item`”的非原子写法：主任务与 ONLOGON 同时启动时，
  两者都可能通过检查后各写锁、各跑门禁（理论竞态，今早未观测到双跑）。

### 改前 / 改后 sha256

| 文件 | 改前 sha256 | 改后 sha256 |
| --- | --- | --- |
| `eval/schedule/run_daily_gate.ps1` | `0C0BC56D422970CA7CAEBCD901BBFED89A1192EBDC8C21A8527F00F2A4825ADC` | `5C7B310973C09B16E5DA2391945F0999476128825D926FF7B0B85FC72584E15A` |
| `eval/schedule/test_dedup_scheduled_date.ps1` | `0D5A23243B42171BB3DF0928DD4DC363CCC5E6B93BFEEBC99E0209095B6B498E` | `EDFA4A49DACE18A08CF0F81293F489198A504E8FC2F54111075CDFBF25CC63F9` |
| `eval/reports/D2R2L_DAYS.json` | `F9DFE88F0305EE9D22A5BD1061CEA33FD7409AD56868DFFA5A1F5220F228BDB6` | `BF49CC314EEEA50B3C062CBFA24D0764CE1DDE7F4059F188CF589ACEA23DB7AF`（仅**追加** TEST 记录并标 `invalidated`） |

- 编码：两 ps1 仍为 **UTF-8 BOM**（`239,187,191`），`Parser::ParseFile` **0 错误**。
- 未改：`eval/daily_gate.py`、`eval/run_probes_D0.py`、`app/`、`prompts/`、`conf/`、版本锁、C5 数据/split、holdout、历史报告（含今早 red 报告）。

### 改动点

1. **参数**
   - `-ServiceWaitSeconds` 默认 **300 → 600**（容器/四服务等待）；
   - 新增 `-DockerDesktopPath`（默认 `C:\Program Files\Docker\Docker\Docker Desktop.exe`，供单测注入假启动器）；
   - 新增 `-EngineWaitSeconds`（默认 `0` → 归一化为 `-ServiceWaitSeconds`，即“默认相同”；引擎就绪单独计时）。
2. **Docker 自愈**（`Ensure-DockerEngine`，位于 `Wait-ForServices` 最前端、有效端口列表之后）
   - 探测：`docker version --format "{{.Server.Version}}"`，`$LASTEXITCODE=0` 即可用（`docker` 缺失抛异常按不可用）；
   - 不可用 → 日志 `Docker 引擎未运行，尝试启动 Docker Desktop...` → `Start-Process`（无参数）；
   - 每 **15s** 重探，直到 `-EngineWaitSeconds`；
   - 路径不存在 / 启动异常 / 超时 → 日志 `Docker 引擎拉起失败/超时（路径=…，已等 Xs）→ exit 2`，**不写台账/报告**；
   - 就绪 → `Docker 引擎就绪（耗时 Xs，来源=已拉起）`；原本可用 → `Docker 引擎原本就绪（来源=已运行）`；
   - 容器阶段失败重试日志加 `容器启动慢`，与引擎阶段可区分。
3. **锁原子化**（`Enter-DailyGateLock`）
   - `[System.IO.File]::Open($lockPath,'CreateNew','Write')`：成功即持锁；
   - `IOException`（已存在）→ 读 `LastWriteTime`：
     - `age < LockTimeoutMinutes(30m)` → 日志 `锁被占用：…（pid=…，age=…）→ 本轮跳过 exit 0`；
     - `age ≥ 30m` → 日志 `stale lock removed` → 删除并**重试**原子创建（最多 5 次）；
   - 彻底移除“先 `Test-Path` 再 `New-Item`”的写法；`-DryRun` 也走同一把锁，并纳入 `try/finally` 释放（修复 DryRun 路径漏释放）。
4. **不变**：去重键、窗口计数（方案 A）、`invalidated` 语义、跨日必传 `-CountsTowardWindow`、退出码 `0/1/2`、报告/摘要格式。

### 单测（`test_dedup_scheduled_date.ps1`）

| 变更 | 说明 |
| --- | --- |
| 既有 C1–C15 | 全部保留；套件启动时把“假 `docker.cmd`（恒 exit 0）”前置到 PATH，**不再依赖本机 Docker 状态** |
| **S4（新增）** | 自愈成功：假 `docker.cmd` 在标记文件出现前 exit 1、之后返回版本号；`-DockerDesktopPath` 指向 `fake-docker.cmd`（写 `%TEMP%\d2r2l_fake_launched.txt`）→ 断言两条日志 + 标记文件 + `exit 0`（实测引擎段 16s） |
| **S5（新增）** | 自愈失败：`-DockerDesktopPath` 不存在 + `-ServicePorts 1` + `-ServiceWaitSeconds 3` → `exit 2`、日志 `拉起失败/超时`、台账 sha 未变、无新报告 |
| **C16（新增）** | 不传 `-ServiceWaitSeconds` → DryRun 日志 `等待上限 600s`（默认值生效） |
| **C17（新增）** | 原子锁：C17a 新鲜锁（20m）顺序两次均 `exit 0` + `锁被占用`（读 pid 成功）；C17b 陈旧锁（3h）→ `stale lock removed` + 继续执行 + 结束后锁不存在 |

- 实测：**23 条全 PASS，`exit 0`**（C1–C17 拆为 20 条 + S4/S5 + S1–S3 安全校验），
  真实台账 sha `F9DFE88F…BDB6` 前后一致、无新增报告、无残留锁。

### 自愈实测（真实停 Docker）

| 时间 | 事件 |
| --- | --- |
| 11:36:1x | `DockerCli.exe -Shutdown` 优雅停止；确认 `docker version` 失败 |
| 11:36:45 | `run_daily_gate.ps1 -DryRun -ScheduledDate 2026-10-31 -CountsTowardWindow true` 启动 |
| 11:36:45 | `Docker 引擎未运行，尝试启动 Docker Desktop...` |
| 11:37:06 | `Docker 引擎就绪（耗时 21s，来源=已拉起）` |
| 11:38:53 | `环境就绪（耗时 107s，第 8 次检查通过）`（期间 ES/TEI 容器慢） |
| 11:38:53 | `-DryRun：将执行 tag=D2R2L_DAY3` → `exit 0`，**总 129s** |
| 11:39 前后 | **Docker Desktop 随启动它的终端命令结束被回收**（疑似 job 对象绑定）；已按预案 `wsl --shutdown` + 脱离进程树（WMI）拉起恢复 |

- 结论：**引擎自愈路径可用**；但“由脚本拉起的 Docker Desktop 是否能在脚本退出后存活”取决于宿主进程树策略
  （本终端环境会被回收；Task Scheduler 任务树默认不回收子进程，仍需 Day3 实跑观察）。
- 附带发现：Docker Desktop 4.50 的 CLI 是 `C:\Program Files\Docker\Docker\DockerCli.exe`，参数为 **`-Shutdown`**（**没有** `-Stop`）。
- 附带发现：`ragflow-server` 的 `9380->9080` 映射与项目 ES 的 `9080` 冲突；Docker 重启后它抢到 9080，
  导致 `elasticsearch` 退出（`Exited (255)`），`docker start` 报 `port is already allocated`。停止 ragflow-server 后 ES 恢复。

### 端到端 TEST 记录

- `run_daily_gate.ps1 -ScheduledDate 2030-01-01 -Tag D2R2L_TEST_SELFHEAL -CountsTowardWindow false`
- 结果：**green**、`exit 0`、147s；smoke 12/12、探针 stable 41/41、`holdout_run=false`。
- 报告：`eval/reports/D2R2L_TEST_SELFHEAL_20261030_120508.json`；台账该条已标
  `invalidated=true`、`invalidated_reason=selftest`（真实 Day1/Day2 记录未动，有效天数仍 **2/3**）。

### 风险

| 风险 | 说明 / 处置 |
| --- | --- |
| **UAC** | 本机非管理员实测两次拉起均未弹 UAC（用户级安装）；若安装在需提权的路径，非交互任务会话可能静默失败 → 表现为 `exit 2`（安全失败，不污染台账） |
| **冷启动时长** | 实测引擎 21–25s、容器 107s；600s 足够一次普通冷启动，但不足“Docker 崩溃重启 + 容器全量重建”（本晚 ES 恢复约 5 min）→ 需要时显式传更大的 `-EngineWaitSeconds` |
| **进程树回收** | 由脚本 `Start-Process` 拉起的 Docker Desktop 在“父终端的 job 结束”时可能被一并结束（本终端实测）；任务计划场景需 Day3 观察，失败则 exit 2 + 手工兜底 |
| **端口冲突** | 机器上另有 `ragflow-server` 争用 9080；自愈只保证 Docker 引擎与四服务，不解决宿主机端口冲突 |

### 回滚

```powershell
# 回退到改造③版本（run_daily_gate.ps1 sha 0C0BC56D…5ADC；test sha 0D5A2324…498E）
# 即把 -ServiceWaitSeconds 默认改回 300、移除 Ensure-DockerEngine / Enter-DailyGateLock
Remove-Item "eval\reports\schedule\.daily_gate.lock" -Force -ErrorAction SilentlyContinue
```

---

## 2026-10-30 12:2x–12:4x —— WMI 脱离进程树（改造⑤）

### 动机

- 改造④用 `Start-Process` 拉起 Docker Desktop，实测该进程属于调用方的**任务/终端进程树**：
  Task Scheduler 结束任务、或启动它的终端命令结束时，Docker Desktop 被连带回收（11:39 实测）。
- 目标：拉起方式改为 WMI `Win32_Process.Create`，新进程父为 `WmiPrvSE`，**脱离任务进程树**，
  任务结束后 Docker 应继续存活。

### 改前 / 改后 sha256

| 文件 | 改前 sha256 | 改后 sha256 |
| --- | --- | --- |
| `eval/schedule/run_daily_gate.ps1` | `5C7B310973C09B16E5DA2391945F0999476128825D926FF7B0B85FC72584E15A` | `32EF4C7A54060ED5B59ABB997B96919C83D5A3F3DE2EB7D736179136C8058610` |
| `eval/schedule/test_dedup_scheduled_date.ps1` | `EDFA4A49DACE18A08CF0F81293F489198A504E8FC2F54111075CDFBF25CC63F9` | `B3DC1B99555A65A6ABB8657B43309E9621669CF297E49799CF0EEE78FACDA2BE` |
| `eval/reports/D2R2L_DAYS.json` | `BF49CC314EEEA50B3C062CBFA24D0764CE1DDE7F4059F188CF589ACEA23DB7AF` | **未改**（同 sha） |

- 编码：两 ps1 仍为 **UTF-8 BOM**，`Parser::ParseFile` **0 错误**。
- 未改：`eval/daily_gate.py`、`eval/run_probes_D0.py`、`app/`、`prompts/`、`conf/`、版本锁、C5 数据/split、
  holdout、历史报告、已有有效台账记录。

### 改动点

1. **新增参数** `-DockerLauncher`（`ValidateSet('auto','wmi','start')`，默认 `auto`），透传到
   `Wait-ForServices` → `Ensure-DockerEngine`；`Wait-ForServices` 的端口/HTTP 检查、门禁调用、
   台账写入、去重、锁、`-Tag`、`invalidated` 语义**均未改**。
2. **新增 `Start-DockerProcessViaWmi`**：
   - `New-CimInstance -ClassName Win32_ProcessStartup -ClientOnly -Property @{ ShowWindow = [uint16]1 }`
     创建启动配置（**不能**直接对 `[wmiclass]` 设属性，实测不可靠）；
   - `Invoke-CimMethod -ClassName Win32_Process -MethodName Create -Arguments @{ CommandLine = '"<path>"'; ProcessStartupInformation = <startup> }`；
   - 成功判据：`ReturnValue -eq 0` **且** `ProcessId` 非空/非 0。
3. **`Ensure-DockerEngine` 拉起逻辑**
   - 路径为空/不存在 → 日志 `Docker 引擎拉起失败/超时（路径不存在：…）` → 不尝试任何拉起，`exit 2`；
   - `auto`/`wmi` → 先 WMI；成功日志 `Docker Desktop 已通过 WMI 启动（PID=…，已脱离任务进程树）`；
   - WMI 失败（`ReturnValue != 0` / 抛异常）→ 日志 `WMI 启动失败（rc=… /异常=…）→ 回退 Start-Process`，
     再用 `Start-Process` 兜底，记 `launcher=start_fallback`。
     （`wmi` 模式同样回退，保证可用性；`start` 模式不尝试 WMI。）
   - `start` → 直接 `Start-Process`，记 `launcher=Start-Process`；
   - 就绪日志 `Docker 引擎就绪（耗时 Xs，来源=已拉起，launcher=WMI|Start-Process|start_fallback）`。
4. **ShowWindow 取值**：**`1`（正常显示）**。理由：保证主窗口与托盘图标正常创建、后续可交互；
   `0`（隐藏）虽可减少弹窗干扰，但存在托盘/交互不可见的风险，未采用。
5. **日志关键字（可 grep）**：`尝试启动 Docker Desktop（WMI）`、`已通过 WMI 启动`、
   `WMI 启动失败`、`回退 Start-Process`、`引擎就绪（…来源=已拉起，launcher=…）`。

### 单测（`test_dedup_scheduled_date.ps1`）

| 变更 | 说明 |
| --- | --- |
| 既有 C1–C17（20 例） | 全部保留并通过（假 `docker.cmd` 隔离，不依赖本机 Docker） |
| **S4（改写）** | 改为 `-DockerLauncher start` + 假启动器（写标记）+ 临时 TcpListener + `-DryRun` → 标记文件生成、`launcher=Start-Process`、日志**无** `尝试启动 Docker Desktop（WMI）` / `回退 Start-Process`、`exit 0` |
| **S6（新增）** | `-DockerLauncher wmi` + 不存在的路径 + `-ServiceWaitSeconds 3` → `exit 2`、日志 `路径不存在`、**未尝试 WMI**、临时台账 sha 未变 |
| **S7（新增）** | `-DockerLauncher wmi` + 存在的 `.vbs`（WMI Create 返回 `rc=8`）→ 日志 `WMI 启动失败` + `回退 Start-Process` → `.vbs` 写标记 → 假 docker CLI 可用 → `exit 0`、`launcher=start_fallback` |

- 实测：**25 条全 PASS，`exit 0`**（C1–C17 拆为 20 条 + S4/S5/S6/S7 + S1–S3 安全校验）；
  真实台账 sha `BF49CC31…B7AF` 前后一致、无新增报告、无残留锁。
- 实测细节：WMI 对 `.cmd` 会成功执行（rc=0），无法触发失败分支，故 S7 用 `.vbs`（WMI rc=8）。

### 实测（真实脱离验证）

| 时刻 | 事件 |
| --- | --- |
| 12:30:48 | `C:\Program Files\Docker\Docker\DockerCli.exe -Shutdown` → `docker version` exit 1、Docker 进程 0 |
| 12:32:42 | `run_daily_gate.ps1 -DryRun -ScheduledDate 2026-10-31 -CountsTowardWindow true`（默认 `auto`）启动 |
| 12:32:43 | `尝试启动 Docker Desktop（WMI）` → `已通过 WMI 启动（PID=12060，已脱离任务进程树）` |
| 12:33:14 | `Docker 引擎就绪（耗时 31s，来源=已拉起，launcher=WMI）` |
| 12:34:45 | `环境就绪（耗时 91s，第 7 次检查通过）` → `将执行 tag=D2R2L_DAY3` → **`exit 0`**（总 123.4s） |
| 12:34:45+ | **DryRun 进程已退出，同一会话 `docker version` exit 0、`docker ps` 正常 → 脱离成功** |
| 12:35 | Docker 进程链：`Docker Desktop.exe(7508) ← com.docker.backend.exe(11256) ← com.docker.backend.exe(7400) ← WMI 创建 PID 12060（已交接退出）`；同法 WMI 探针父进程实测为 **`WmiPrvSE.exe`** |
| 12:36 | 四服务 3307 TCP、9080/6333/8081 HTTP 200 全绿 |

- 附带修正：Docker 4.50 的 CLI 实际路径是 `C:\Program Files\Docker\Docker\DockerCli.exe`（不是 `resources\DockerCli.exe`）。

### 回滚

```powershell
# 回退到改造④版本（run_daily_gate.ps1 sha 5C7B3109…E15A；test sha EDFA4A49…63F9）
# 或运行时显式传 -DockerLauncher start（无需改代码）
Remove-Item "eval\reports\schedule\.daily_gate.lock" -Force -ErrorAction SilentlyContinue
```

---

## 2026-10-30 13:xx —— ShowWindow 取值实测（0 vs 7）

### 实测结论

| 取值 | 结果 | 证据 |
| --- | --- | --- |
| `0`（SW_HIDE） | **无效** | WMI 拉起的 Docker Desktop 主窗口仍出现：`Get-Process "Docker Desktop"` 报 `MainWindowHandle=526168`、`MainWindowTitle="Containers - Docker Desktop"`，截图确认窗口弹出。原因：Docker Desktop 是 Electron 应用，会忽略 STARTUPINFO 的隐藏标志并自行显示 Dashboard。 |
| `7`（SW_SHOWMINNOACTIVE） | **有效** | 窗口处于最小化：`IsIconic=True`、`IsWindowVisible=True`，标题仍为 `Containers - Docker Desktop`；不遮挡屏幕，引擎与四服务正常。 |

### 耗时（两次实测一致）

| 项 | 结果 |
| --- | --- |
| 引擎 | **31s** |
| 四服务 | **91s** |
| DryRun 总 | **123s**，`exit 0` |
| 退出后 `docker version` | **28.5.1 仍可用 → 脱离进程树成功** |

### 托盘可见性

- `HKCU\Control Panel\NotifyIconSettings` 中存在 Docker 条目（`ExecutablePath=…\frontend\Docker Desktop.exe`，有 `IconSnapshot`），但 `IsPromoted` 为空。
- 用 UI Automation 在桌面根下按名字 `Docker Desktop` 查找 → **匹配 0 个元素** → 图标位于**“隐藏的图标（溢出区）”**，**不在可见托盘条上**。
- 提升方法：把该项 `IsPromoted` 设为 `1` 并重启 explorer，或用户手动拖到托盘（**非阻断项**）。

### 最终取值

- 固定 **`ShowWindow=7`**；`0` 与 `1` 均不采用。
- `run_daily_gate.ps1` 新 sha256：`DA980A6EB010CC7A2F12FBDE6687C43B3663A66508A4B8560D2F7AB09CAF4EEB`（**以主控汇报为准**）。
- 未改：`daily_gate.py`、`run_probes_D0.py`、`app/`、`prompts/`、`conf/`、版本锁、C5 数据/split、holdout、台账 JSON。

---

## 2026-10-31 10:3x —— 滚动 3 天窗口（改造⑥）

### 动机

- 3/3 达成后，旧逻辑 **“不同有效 `scheduled_date` ≥ 3 → 直接 `exit 0`（窗口满，永不运行）”**
  会让 **2026-11-01 起静默跳过**：任务照常触发、日志只写“窗口已满”，不再产出任何报告，
  每日门禁失去守护作用（且这种跳过不易被察觉）。
- 改为**滚动窗口**：每天照跑（同日去重仍生效），窗口始终取**最近 3 个有效日期**评估；
  历史记录**保留不删**，仅用 `in_window` 标记是否在窗口内。

### 改前 / 改后 sha256

| 文件 | 改前 sha256 | 改后 sha256 |
| --- | --- | --- |
| `eval/schedule/run_daily_gate.ps1` | `DA980A6EB010CC7A2F12FBDE6687C43B3663A66508A4B8560D2F7AB09CAF4EEB` | `FAC510260C21A41912F883B03FDACB9632BCD777FB0B276B43374574385661F2` → **`75D5557829FD73EE0569A4F1EC7F7F15B8CF99F2E5C7DF82E548E1FB94DC5B46`**（后续仅改日志文案：`窗口上限 3 天` → `滚动窗口 3 天（取最近 N 天评估，不阻断当日运行）`；逻辑未变，29 单测复跑仍全绿） |
| `eval/schedule/test_dedup_scheduled_date.ps1` | `B3DC1B99555A65A6ABB8657B43309E9621669CF297E49799CF0EEE78FACDA2BE` | `16390622873FB24B8412830E00676AB195DD53EBAC90FE62250A5DE2A90DD764` |
| `eval/reports/D2R2L_DAYS.json` | `803F8377126E1D129D9239E700023B818E968B8FAB95995F04B7088C67171703` | **未改**（两次真实 `-DryRun` 前后同 sha） |

- 编码：两份 ps1 仍为 **UTF-8 BOM**（`239,187,191`），`Parser::ParseFile` **0 错误**。
- 未改：`eval/daily_gate.py`、`eval/run_probes_D0.py`、`app/`、`prompts/`、`conf/`、版本锁、
  C5 数据/split、holdout、历史报告、已有台账条目的 `verdict` / `counts` / `invalidated`。
- 保留原样：同日去重（`effective_scheduled_date`，invalidated 不参与去重）、原子锁 30m、
  跨日必传 `-CountsTowardWindow`、`-Tag` 覆盖、Docker 自愈（WMI，`ShowWindow=7`）、
  `Wait-ForServices`（600s）、退出码 `0/1/2`。

### 改动点

1. **删除“窗口满 → exit 0”**（原脚本第 3 步整块移除）：只要本次 `scheduled_date`
   未在有效记录中出现，就正常跑门禁；同日已有记录仍 `exit 0`（去重逻辑不变）。
2. **滚动窗口计算**（`Update-RollingWindow`，每次写台账后执行）：
   - 有效记录 = `invalidated != true` **且** `counts_toward_window != false`；
   - 按 `effective_scheduled_date` **降序**排序，取**最近 3 个日期**为窗口内
     （同一日期只占一个槽，取最后写入的那条）；
   - 窗口内标 `in_window=true`，第 4 条及更早 / invalidated / `counts=false` 一律标 `in_window=false`；
   - 台账展示顺序为日期**升序**（旧→新），便于与日志对照。
3. **台账顶层新增 `rolling_window`**：

   ```json
   {"size":3,"days":["2026-10-29","2026-10-30","2026-10-31"],
    "verdicts":["green","green","green"],"all_green":true,"flaky_max":0.0,
    "healthy":true,"critical_flaky_zero":true,
    "evaluated_at":"2026-10-31T10:30:32+08:00",
    "rules":{"all_green":true,"flaky_le":0.05,"critical_flaky_zero":true}}
   ```

   - `flaky_max`：从窗口内各 `report` 字段指向的 JSON 读 `probes.flaky_rate` 取最大值；
     任一读不到 → `null`（日志注明不可读 tag），此时 `healthy=false`（保守兜底）；
   - `critical_flaky_zero`：`probes.suites.forbidden.flaky == 0` 且 `greeting.flaky == 0`；
     报告缺该字段 → `null` + 日志注明；
   - `healthy = all_green && flaky_max <= 0.05`（`critical_flaky_zero` 仅记录，不参与公式）。
4. **日志**：写台账后输出
   `滚动窗口：最近 3 天 [2026-10-29,2026-10-30,2026-10-31]；verdicts [green,green,green]；flaky_max=0.0；healthy=true`；
   不健康追加 `滚动窗口不健康（原因=…）`，**不改变当日退出码**（退出码仍由当日门禁决定）。
5. **`n` 与 tag 不变**：`n = 有效日期数 + 1`、`tag = D2R2L_DAY<n>`（11-01 即 `DAY4`）；
   `-Tag` 覆盖规则不变。
6. **`-DryRun`**：同样计算并打印滚动窗口（不写台账）；真实台账只读。
7. **摘要 md**：`窗口进度` 行未改（仅真实运行生成，属历史格式）。

### 单测（`test_dedup_scheduled_date.ps1`）

| 变更 | 说明 |
| --- | --- |
| 既有 C1–C6、C8–C17b、S4–S7 | 全部保留 |
| **C7（改写）** | 台账 3 个有效日期 + `-DryRun -ScheduledDate 2026-11-01 -CountsTowardWindow true` → **不再跳过**、打印 `tag=D2R2L_DAY4`、日志含 `滚动窗口`、无“窗口已满” |
| **C18（新增）** | 4 个有效日期 → 窗口只取后 3 天 `[10-29,10-30,10-31]`，`10-28` 不在窗口行 |
| **C19（新增）** | 最近 3 天含 1 个 red → 日志 `healthy=false` + `滚动窗口不健康（原因=…）`，`exit` 仍 **0**（DryRun） |
| **C20（新增）** | 1 条 invalidated + 3 条有效 → 窗口仍是 3 条有效日期（invalidated 不进入窗口） |
| **C21（新增）** | 同日去重回归（滚动改造后仍 `exit 0`、不打印“将执行”） |

- 实测：**共 29 条（26 用例 + 3 条安全校验）全 PASS，`exit 0`**；
  真实台账 sha `803F8377…1703` 前后一致、无新增报告、无残留锁。

### 实跑验证（真实台账只读）

| 命令 | 关键日志 | exit |
| --- | --- | --- |
| `run_daily_gate.ps1 -DryRun -ScheduledDate 2026-11-01 -CountsTowardWindow true` | `-DryRun：将执行 tag=D2R2L_DAY4`；`滚动窗口：最近 3 天 [2026-10-29,2026-10-30,2026-10-31]；verdicts [green,green,green]；flaky_max=0.0；healthy=true` | 0 |
| `run_daily_gate.ps1 -DryRun`（默认今天 10-31） | `scheduled_date=2026-10-31 已有记录(tag=D2R2L_DAY3) → 去重 exit 0` | 0 |

- 真实台账 sha 两次运行前后均 `803F8377…1703`；未生成 `D2R2L_DAY4*` 报告；无残留锁。

### 回滚

```powershell
# 回退到改造⑤版本（run_daily_gate.ps1 sha DA980A6E…4EEB；test sha B3DC1B99…A2BE）
# 即恢复“窗口满 → exit 0”块、移除 Update-RollingWindow / rolling_window / in_window
Remove-Item "eval\reports\schedule\.daily_gate.lock" -Force -ErrorAction SilentlyContinue
```

### 缺口审计（滚动窗口）

1. **`n`/tag 持续增长（DAY4、DAY5…）是否可接受？**
   - **可接受（短期）**：`n` 只是报告名与台账序号，不参与判定；`n = 有效日期数 + 1` 是既定契约，
     滚动窗口下单调递增，与“窗口内位置”解耦。
   - **长期隐患**：`n` 无上界，`D2R2L_DAY10` 在字典序/资源管理器排序里会排在 `D2R2L_DAY2` 之前；
     且 tag 与自然日无法直接对应（排障需回查台账）。
   - **结论：本轮不改**。若长期运行（>30 天或有审计需求），建议另开一轮改为
     `D2R2L_DAY_<yyyyMMdd>`（或 tag 追加日期后缀），`n` 继续作为自增序号保留；
     该改动会牵动历史报告命名检索与摘要模板，不在本次范围。
2. **某天失败/未跑：缺日还是自然顺延？**
   - 当前是**自然顺延**：按有效记录排序取最近 3 条，不做“自然日历补缺”。
   - 后果：漏跑一天后窗口自动前移一天，**可能把更早的旧 red 拉回窗口**（窗口跨度变长而非变窄）。
   - 评价：对“最近 3 次有效运行”的语义正确；对“最近 3 个自然日”的语义偏松。
     若需严格日历窗口，应增加 `missing_dates` / `slots` 字段并单独决策（本轮不做）。
3. **`flaky_max` 读不到时 `healthy` 兜底是否安全？**
   - 现行：任一窗口报告不可读 → `flaky_max=null`、`healthy=false`（保守），并写日志列出不可读 tag。
   - **安全（不会洗白）**；副作用是临时台账/`-DryRun` 用例因报告不存在而恒为 `healthy=false`，
     属预期噪声，不影响真实运行（真实报告必落盘）。
   - 注意：只按 `report` 字段（相对项目根）解析；若历史报告被移动/删除，窗口会持续不健康（红线禁止删报告，风险可控）。
4. **窗口不健康只告警不阻断，会否“长期红但每天 exit 0”？**
   - 存在这个可能：退出码只由当日门禁决定。若每天都绿但历史窗口含 red / `flaky>0.05`，
     表现为 `exit 0` + 每天一行“滚动窗口不健康”。
   - 这是**有意设计**（历史瑕疵不污染当日判定）；风险是告警被日志淹没、无人处理。
   - 缓解（未实施）：CI 阶段把 `rolling_window.healthy=false` 作为**软失败标注**
     （不阻断合并但打 tag/评论），或连续 N 天不健康升级人工介入。

---

## 2026-10-31 20:4x —— 日期制 tag + 引擎异常自愈补强（改造⑦）

### 动机

1. **日期制 tag**：`D2R2L_DAY<n>` 与自然日无法对应，长期运行后 `DAY10` 在字典序中反而排在
   `DAY2` 之前，排障需回查台账（改造⑥缺口审计已记录该隐患）。改为**日期制**，
   tag 直接携带 `scheduled_date`，报告名、台账 tag 一致。
2. **引擎“进程在但 API 不可用”自愈**：当晚实测两次 Docker Desktop 进程存在、但引擎探测失败
   （API 500），此时再拉起一个新实例**不能恢复**；必须 `docker desktop stop` +
   `wsl --shutdown` 后重拉才恢复。

### 改前 / 改后 sha256

| 文件 | 改前 sha256 | 改后 sha256 |
| --- | --- | --- |
| `eval/schedule/run_daily_gate.ps1` | `75D5557829FD73EE0569A4F1EC7F7F15B8CF99F2E5C7DF82E548E1FB94DC5B46` | `38FDF1EC1B690FE6EBDC66490D77B14E40CE031C94D3ABCE723CBB7B31CBC054` |
| `eval/schedule/test_dedup_scheduled_date.ps1` | `16390622873FB24B8412830E00676AB195DD53EBAC90FE62250A5DE2A90DD764` | `4F32AE803A97E6E212978A7DF1FEA5A9AA19F1B3919B61698EA70CA0542D1ADA` |
| `eval/reports/D2R2L_DAYS.json` | `803F8377126E1D129D9239E700023B818E968B8FAB95995F04B7088C67171703` | **未改**（单测 + 两次真实 DryRun 前后同 sha） |

- 编码：两份 ps1 仍为 **UTF-8 BOM**（`239,187,191`），`Parser::ParseFile` **0 错误**。
- 未改：`eval/daily_gate.py`、`eval/run_probes_D0.py`、`app/`、`prompts/`、`conf/`、版本锁、
  C5 数据/split、holdout、历史报告；**旧台账记录 tag 一律不改写**（`D2R2L_DAY1/DAY2_FIX/DAY3`
  原样保留，仅作为历史数据）。
- 保留原样：同日去重、原子锁 30m、跨日必传 `-CountsTowardWindow`、`-Tag` 覆盖、Docker 自愈
  （WMI，`ShowWindow=7`）、`Wait-ForServices`（600s）、退出码 `0/1/2`、滚动窗口计算。

### 改动点

1. **默认 tag 改为日期制**（`-Tag` 覆盖优先）：
   `tag = "D2R2L_" + ([datetime]$ScheduledDate).ToString("yyyyMMdd")`；
   报告名 `eval/reports/<tag>_<ts>.json`、台账 `tag` 都用它；`n = 有效日期数 + 1`
   **仍写入台账仅作追溯**，不再进入 tag/报告名；`manual_backfill` 不再追加 `_MANUAL`。
2. **引擎异常自愈分支**（`Ensure-DockerEngine`，探测失败后）：
   - 触发条件：`Test-DockerEngine` 失败 **且** `Get-Process 'Docker Desktop'` 存在
     （进程名无 `.exe`；进程在 ≠ 引擎可用）**且** docker CLI 可解析（`Get-Command docker`）；
   - 命令序列：日志 `Docker 引擎异常（进程存在但 API 不可用），执行 docker desktop stop +
     wsl --shutdown 后重拉` → `docker desktop stop`（失败忽略）→ `wsl --shutdown`（失败忽略）
     → `Start-Sleep 5` → 走既有拉起路径（WMI/Start-Process），并记
     `engine_recovery=stop_wsl_relaunch`；
   - `docker desktop` CLI 不存在 → 仅跳过该分支，仍走原 WMI 拉起，不报错退出。

### 单测（`test_dedup_scheduled_date.ps1`）

| 变更 | 说明 |
| --- | --- |
| 既有断言改写 | `D2R2L_DAY<n>` 全部改为日期制（如 `D2R2L_20261030`、`D2R2L_20261101`）；C1 旧记录兼容用例保留 `D2R2L_DAY1` 字样（仅作历史数据） |
| **C22（新增）** | `-DryRun -ScheduledDate 2027-01-01 -CountsTowardWindow true` → 输出 `tag=D2R2L_20270101`（跨年不截断），exit 0 |
| **C23（新增）** | `-DryRun -ScheduledDate 2026-11-01 -Tag D2R2L_20261101_FIX` → 输出该 tag（覆盖生效） |
| **C24（新增）** | 引擎异常分支**静态断言**（源码含异常日志、`engine_recovery=stop_wsl_relaunch`、`docker desktop stop`、`wsl --shutdown`、进程存在判定）；无法在不破坏本机 Docker 的前提下真实造 500 |
| 单测隔离 | 新增假 `wsl.cmd`（恒 exit 0）前置到子进程 PATH，吸收自愈分支的 `wsl --shutdown`，**绝不真的关停本机 WSL** |

- 实测：**共 32 条（29 用例 + 3 条安全校验）全 PASS，FAIL 0，`exit 0`**；
  真实台账 sha `803F8377…1703` 前后一致、无新增报告、无残留锁。

### 实跑验证（真实台账只读，四服务健康）

| 命令 | 关键日志 | exit |
| --- | --- | --- |
| `run_daily_gate.ps1 -DryRun -ScheduledDate 2026-11-01 -CountsTowardWindow true` | `-DryRun：将执行 tag=D2R2L_20261101`；`滚动窗口：最近 3 天 […]；verdicts [green,green,green]；flaky_max=0.0；healthy=true` | 0 |
| `run_daily_gate.ps1 -DryRun`（默认今天 10-31） | `scheduled_date=2026-10-31 已有记录(tag=D2R2L_DAY3) → 去重 exit 0`（旧 tag 只读，兼容） | 0 |

- 真实台账 sha 两次运行前后均 `803F8377…1703`；无新增报告；无残留锁。

### 风险

| 风险 | 说明 |
| --- | --- |
| `wsl --shutdown` 影响面 | 会关停**本机所有 WSL 发行版**（不止 docker-desktop）；当前本机仅有 `docker-desktop`，影响可控。若未来安装其他发行版，running 状态的任务会被中断。 |
| 自愈耗时 | 自愈分支固定 `Start-Sleep 5`，且 `docker desktop stop` 在真实环境可能较慢；引擎等待上限仍受 `-EngineWaitSeconds` / `-ServiceWaitSeconds`（默认 600s）约束。 |
| 误判进程 | 以进程名 `Docker Desktop` 判定；若用户手动关闭引擎但保留进程（正常启动中），也会先 stop 再重拉，属预期的“彻底重启”语义。 |
| tag 命名切换 | 新报告前缀由 `D2R2L_DAY<n>` 变为 `D2R2L_<yyyyMMdd>`；按旧前缀检索的脚本/人工习惯需同步调整（历史报告与台账均保留，不删不改）。 |


