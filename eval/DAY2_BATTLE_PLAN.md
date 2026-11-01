# Day2 战备手册（2026-10-30）

- 目标：10-30 自然触发 **Day2**（`scheduled_date=2026-10-30`），把窗口从 **1/3** 推进到 **2/3**
- 台账：`eval/reports/D2R2L_DAYS.json`（当前 1 条，sha `27D46532…0F5C`）
- 任务：`Text2SQL_DailyGate`（每日 10:00，`Next Run=2026/10/30 10:00:00`）+ `Text2SQL_DailyGate_ONLOGON`（登录补偿）
- 包装器：`eval/schedule/run_daily_gate.ps1`（sha `7C463E53…DCF8`，锁超时 30m，跨日必传 `-CountsTowardWindow`）

> **红线**：10-30 当天**不得跑 Day3**；窗口满 3 天后才谈挂 CI；跑完只做只读归因，绝不改码。

---

## 1. 10:00 后 5 分钟内（首轮核对）

```powershell
cd E:\Project\ai_product\xiangmu2zu\6_agentwenjiaoxitong\3_code\data-agent\data-agent

# 1) Day2 报告是否产出
Get-ChildItem eval\reports -Filter 'D2R2L_DAY2_*' | Select-Object Name,Length,LastWriteTime

# 2) 两任务关键字段
schtasks /query /TN Text2SQL_DailyGate /V /FO LIST | Select-String 'Status|Next Run Time|Last Run Time|Last Result'
schtasks /query /TN Text2SQL_DailyGate_ONLOGON /V /FO LIST | Select-String 'Status|Next Run Time|Last Run Time|Last Result'

# 3) 台账是否 2 条 / 窗口是否 2 天
Get-Content eval\reports\D2R2L_DAYS.json -Raw
(Get-Content eval\reports\D2R2L_DAYS.json -Raw | ConvertFrom-Json).days | Select-Object n,scheduled_date,run_date,tag,verdict,exit,counts_toward_window | Format-Table -AutoSize

# 4) 当日日志尾部
Get-Content eval\reports\schedule\daily_gate_20261030.log -Tail 20

# 5) 锁是否残留
Test-Path eval\reports\schedule\.daily_gate.lock
```

**通过标准**：`D2R2L_DAY2_20261030_*.json` 存在；台账 `days.Count = 2`、`scheduled_date=2026-10-30`、`counts_toward_window=true`、`verdict=green`、`exit=0`；两任务 `Last Result=0`；无残留锁。

## 2. 10:30 复查（未触发则按此处置）

| 情形 | 判断 | 处置 |
| --- | --- | --- |
| 无 `D2R2L_DAY2_*` 且两任务 `Last Run Time` 仍是 10-29 | **10:00 未触发** | **登录电脑**（触发 ONLOGON），等 8s 看日志：ONLOGON 会用 `scheduled_date=2026-10-30` 补跑（**同日补跑，无需传 counts**） |
| 登录后仍无产出 | 触发失败/锁占用/异常 | 查 `daily_gate_20261030.log` 是否 `锁被占用`/`脚本异常`；无异常则手动补跑（见下） |
| 有产出但判红 | 门禁失败 | **只读归因**（摘要 `red/yellow`、`flaky_rate`、`KNOWN_FAILS`），不改码；登记证据，另开修复轮 |

**同日手动补跑命令（不需要传 `-CountsTowardWindow`，脚本默认 true）**：

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File "eval\schedule\run_daily_gate.ps1" `
  -ScheduledDate 2026-10-30 -TriggeredBy manual_backfill -Reason not_triggered
```

（先加 `-DryRun` 只看计算也行：`-DryRun` 会打印 `tag=D2R2L_DAY2`、`counts_toward_window=true`。）

> **禁止**在 10-30 传 `-ScheduledDate 2026-10-31` 或跑 Day3；也禁止在 10-30 用 `-CountsTowardWindow false`。

## 3. 三类判定表（证据 → 处置）

| 类型 | 证据 | 结论 | 处置 |
| --- | --- | --- | --- |
| **A. 未触发** | 无 `D2R2L_DAY2_*`；主任务 `Last Run Time` 未更新到 10-30；日志无 10-30 行 | 10:00 关机/休眠/未登录（`Interactive only` + 不唤醒） | 登录触发 ONLOGON；仍无则同上手动补跑（同日，不传 counts） |
| **B. 去重误判** | 有日志行 `scheduled_date=2026-10-30 已有记录` 但台账里没有 10-30 记录；或窗口计数与实际记录不符 | 台账被手工改坏 / 旧记录 `effective_scheduled_date` 解析错误 | 只读核对 `days[].scheduled_date/date/run_date`；修正需另开轮，**不得**当日直接改台账重跑 |
| **C. 触发失败** | 任务 `Last Result` ≠ 0（=1 红 / =2 脚本异常），或日志出现 `脚本异常` / `跨日补跑必须显式指定` | 参数/环境异常（例如误带 `-ScheduledDate`） | 查日志首行参数；确认 XML `Arguments` 无业务参数；修复配置后重跑；`exit 2` 需人工介入 |

## 4. 节奏红线

1. **10-30 只跑 Day2**；同日不得跑 Day3（会破坏“每天一条、按应跑日编号”）。
2. 窗口满 **3/3** 之前**不挂 CI**、不进 D3、不启 C6；本轮**未写任何 workflow**（草案见 `eval/CI_DAILY_GATE.md`）。
3. 不跑 holdout；不改 `daily_gate.py`、`run_probes_D0.py`、`app/`、`prompts/`、`conf/`、版本锁、C5 数据/split。
4. 报告与台账**只增不改**；红则只读归因，修复另开轮次并重跑完整门禁。

## 5. 10-31 若 10-30 漏跑的衔接

按 **方案 A**（`eval/D2R2L_WINDOW_PENDING.md`）：10-31 **先**补 10-30
（`-ScheduledDate 2026-10-30 -TriggeredBy manual_backfill -Reason not_triggered -CountsTowardWindow true`），
**在 10-31 的 10:00 定时触发/登录补偿跑之前执行**；Day3 顺延到 **11-01**。

## 6. 已发生案例（2026-10-30）

> 完整时间线、根因、环境恢复步骤、指标与复盘结论见 **`eval/DAY2_FIX_SUMMARY.md`**（本轮已闭环）。

- **实际发生**：10:09:50 开机 → 10:10 主任务因 `StartWhenAvailable=true` 立即补跑 → 10:13:51 Docker Desktop 才启动
  → 10:14:13 产出 **red**（`D2R2L_DAY2_20261030_101413.json`，smoke/探针大面积 `execution_error`，`WinError 1225`/`ClientConnectorError`）。
- **判定**：**环境未就绪误报**，不是业务缺陷；该条已作废（`invalidated=true`、`counts_toward_window=false`、`invalidated_at=10:37:31`），
  报告文件保留不删。
- **恢复**：Docker Desktop 曾退出 → `wsl --shutdown` + 重启 Docker Desktop 并等待引擎 → 四服务实测通过
  （mysql 3307 TCP + `select 1`→1、ES 9080→200、Qdrant 6333→200、TEI 8081→200）。
- **重跑**：11:11:58 `-Tag D2R2L_DAY2_FIX` → **green / exit 0**（smoke 12/12、探针 41/0/0、耗时 140.26s、`holdout_run=false`），
  窗口推进到 **2/3 有效天**。

### 10-31（Day3）检查重点

1. **Day3 是否产出**：确认存在 `eval/reports/D2R2L_DAY3_*.json`（`scheduled_date=2026-10-31`），
   且摘要 `verdict=green`、`exit=0`、`red=[]`/`yellow=[]`；台账 `D2R2L_DAYS.json` 有效天是否变成 **3/3**。
2. **若 Docker 未起**（主任务/ONLOGON 报 `exit 2`，或日志出现 `环境未就绪 → exit 2`）：
   **先启动 Docker Desktop**（必要时 `wsl --shutdown` 后重拉）→ 确认四服务（3307 TCP、9080/6333/8081 HTTP 200）→ **再手动重跑**：

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File "eval\schedule\run_daily_gate.ps1" `
  -Tag D2R2L_DAY3_FIX -ScheduledDate 2026-10-31 -CountsTowardWindow true
```

3. 依然是**只读归因**：红则登记证据、不改码；`exit 2` 属环境/脚本问题，不写台账，重跑前先修环境。
4. 窗口满 **3/3** 之前**仍不挂 CI**（未写任何 workflow，草案见 `eval/CI_DAILY_GATE.md`）。
