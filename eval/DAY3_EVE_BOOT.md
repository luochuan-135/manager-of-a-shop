# Day3 战备自检（DAY3_EVE_BOOT）

- 自检时间：**2026-10-30 11:26:57（Asia/Shanghai）**
- 执行人：自动化代理（非管理员会话）
- 目的：Day3（scheduled_date=2026-10-31）前的环境固化与 Docker 自愈改造基线

## 1. 四服务实测

| 服务 | 端口 | TCP（2s） | HTTP | 结果 |
| --- | --- | --- | --- | --- |
| MySQL | 3307（`3307->3306`） | OK | —（只做 TCP） | 就绪 |
| Elasticsearch | 9080 | OK | `GET /` → **200** | 就绪 |
| Qdrant | 6333 | OK | `GET /collections` → **200** | 就绪 |
| TEI | 8081 | OK | `GET /info` → **200** | 就绪 |

- 结论：**四服务全绿**（与当日 11:11:58 的 `D2R2L_DAY2_FIX` green 一致）。
- Docker 进程：`com.docker.backend` / `Docker Desktop` 共 6 个进程，启动时间 2026-10-30 11:07:11–11:07:30。

## 2. 计划任务关键字段（`schtasks /query /v`）

### 2.1 主任务 `Text2SQL_DailyGate`

| 字段 | 值 |
| --- | --- |
| TaskName | `\Text2SQL_DailyGate` |
| Status | **Ready** |
| Next Run Time | **2026/10/31 10:00:00** |
| Schedule Type | Daily |
| Logon Mode | Interactive only |
| Run As User | `luochuan`（非管理员） |
| Last Run Time | 2026/10/30 10:16:17 |
| Last Result | **0** |
| Task To Run | `powershell.exe -NoProfile -ExecutionPolicy Bypass -WindowStyle Hidden -File "…\eval\schedule\run_daily_gate.ps1"`（**无业务参数**） |
| Start In | 代码根 `…\3_code\data-agent\data-agent` |
| Repeat | Disabled |

### 2.2 登录补偿 `Text2SQL_DailyGate_ONLOGON`

| 字段 | 值 |
| --- | --- |
| TaskName | `\Text2SQL_DailyGate_ONLOGON` |
| Status | **Ready** |
| Next Run Time | N/A（At logon time） |
| Schedule Type | At logon time |
| Logon Mode | Interactive only |
| Run As User | `luochuan` |
| Last Run Time | **2026-10-30 10:10:11** |
| Last Result | **1** |
| Task To Run | 同一包装器，**无业务参数** |
| Start In | 代码根 |

**Last Result=1 说明（重要，避免误判）**：今早 10:10:11 登录触发时，Docker Desktop 尚在启动
（10:13:51 才起，容器未就绪），包装器的 `Wait-ForServices` 在旧版 300s 内无法就绪后 `exit 2`；
同时该次门禁产出的 `D2R2L_DAY2_20261030_101413.json` 为 **red（环境型）**，台账条目已标
`invalidated=true`。**这是环境型失败，不是业务失败**；`Last Result=1` 只反映那一次退出码，
今日已由 `D2R2L_DAY2_FIX`（11:11:58 green，manual_backfill）补齐。

## 3. 台账现状（`eval/reports/D2R2L_DAYS.json`）

| # | tag | scheduled_date | verdict | counts | invalidated |
| --- | --- | --- | --- | --- | --- |
| 1 | `D2R2L_DAY1` | 2026-10-29（旧字段 `date` 回退） | green | 缺省=true | 否 |
| 2 | `D2R2L_DAY2` | 2026-10-30 | red | false | **true**（environment_not_ready_invalid） |
| 3 | `D2R2L_DAY2_FIX` | 2026-10-30 | green | true | false |

- 记录条数 **3**；`invalidated` **1** 条；
- 不同有效 `scheduled_date`：**2026-10-29、2026-10-30 → 有效 2/3 天**（Day3 为 2026-10-31，尚缺）。
- 台账 sha256（自检时点）：`F9DFE88F0305EE9D22A5BD1061CEA33FD7409AD56868DFFA5A1F5220F228BDB6`。

## 4. 包装器基线

| 项 | 值 |
| --- | --- |
| `eval/schedule/run_daily_gate.ps1` sha256 | `0C0BC56D422970CA7CAEBCD901BBFED89A1192EBDC8C21A8527F00F2A4825ADC` |
| `eval/schedule/test_dedup_scheduled_date.ps1` sha256 | `0D5A23243B42171BB3DF0928DD4DC363CCC5E6B93BFEEBC99E0209095B6B498E` |
| 已有能力 | `Wait-ForServices`（300s）、`invalidated` 语义、`-Tag` 覆盖、锁 30m、跨日必传 `-CountsTowardWindow` |
| 已有缺口 | ①默认等待仅 300s；②**Docker Desktop 未运行时不拉起**；③锁为“先查后建”非原子 |

## 5. Docker Desktop / 引擎

| 项 | 值 |
| --- | --- |
| Docker Desktop 版本（`Docker Desktop.exe` FileVersion） | **4.50.0.209931** |
| 引擎版本（`docker version --format "{{.Server.Version}}"`） | **28.5.1**（`$LASTEXITCODE=0`） |
| CLI 路径 | `C:\Program Files\Docker\Docker\Docker Desktop.exe`（存在） |
| 结论 | 引擎可用；可用于 Task 4 的“停止→自愈拉起”实测 |

## 6. 结论

- 环境基线**健康**，台账**有效 2/3**，两任务均 Ready，主任务明日 10:00 自动跑。
- 今日事故根因是**“Docker Desktop 未运行 + 300s 不够”**，本晚改造目标：
  **自愈拉起 + 600s 等待 + 锁原子化**，确保 Day3 10:00 不因环境失败而漏跑。

## 7. 改造后基线（本晚收尾，2026-10-30 12:1x）

| 项 | 值 |
| --- | --- |
| `run_daily_gate.ps1` sha256 | `5C7B310973C09B16E5DA2391945F0999476128825D926FF7B0B85FC72584E15A` |
| `test_dedup_scheduled_date.ps1` sha256 | `EDFA4A49DACE18A08CF0F81293F489198A504E8FC2F54111075CDFBF25CC63F9` |
| 台账 sha256 | `BF49CC314EEEA50B3C062CBFA24D0764CE1DDE7F4059F188CF589ACEA23DB7AF`（4 条，其中 2 条 invalidated：Day2 环境红 + TEST_SELFHEAL） |
| 有效天数 | **2/3**（2026-10-29、2026-10-30） |
| 单测 | 23/23 PASS（含 S4/S5/C16/C17a/C17b） |
| 自愈实测 | 停 Docker 后引擎 21s、容器 107s，总 129s，`exit 0` |
| 端到端 TEST | `D2R2L_TEST_SELFHEAL` green 147s，已标 `invalidated=selftest` |
| 收尾四服务 | 3307/9080/6333/8081 全通，HTTP 200 |

> 注意：本晚 Docker 重启后 `ragflow-server` 抢占 9080 导致项目 ES 退出，已停止 ragflow-server 并恢复；
> 明日开机后需确认 `ragflow-server` 不自动抢占 9080（详见 `DAY3_EVE_SUMMARY.md §6.③` 与 `D2R2L_SERVICE_PRECHECK.md §6.3`）。

