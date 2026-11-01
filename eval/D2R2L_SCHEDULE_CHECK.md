# D2R2L 定时任务漏跑检查：风险检查（2026-10-29 17:40）

- 模式：**风险检查**（当前 < 2026-10-30 10:00，按提示词 §3 停止，不进入实际漏跑判定）
- **10-30 是否漏跑：未验证**（等次日检查清单）
- 本轮未改：`daily_gate.py`、`run_probes_D0.py`、业务代码、版本锁、holdout 文件、调度配置（`eval/schedule/*` 一字未改）
- 只读核对对象：`schtasks`、`powercfg`、`eval/schedule/run_daily_gate.ps1`、`eval/reports/`、`eval/reports/schedule/`

---

## 1. 任务注册状态复核（`schtasks /query /TN Text2SQL_DailyGate /V /FO LIST`）

| 字段 | 实测值 | 判读 |
| --- | --- | --- |
| TaskName | `\Text2SQL_DailyGate` | 已注册 |
| Status | `Ready` | 就绪 |
| Next Run Time | `2026/10/30 10:00:00` | 与预期一致 |
| Last Run Time | `2026/10/29 17:35:12` | **来自 17:35 手动 `/run`，不是自然触发** |
| Last Result | `0` | 同上，**不得当作自然触发证据** |
| Schedule Type | `Daily` | 每日 |
| Start Time / Start Date | `10:00:00` / `2026/10/30` | 首个自然触发日为 10-30 |
| Repeat | `Disabled`（Every/Until 均 Disabled） | 一天只跑一次，符合“同日只算一次” |
| Run As User | `luochuan` | 当前用户 |
| **Logon Mode** | **`Interactive only`** | **高风险**（见 §2） |
| Task To Run | `powershell.exe -NoProfile -ExecutionPolicy Bypass -WindowStyle Hidden -File "...\eval\schedule\run_daily_gate.ps1"` | 指向包装器 |
| Start In | `...\3_code\data-agent\data-agent` | 工作目录正确 |

日志侧印证（`eval/reports/schedule/daily_gate_20261029.log`）：17:32:12 与 17:35:17 两次手动触发均输出
`今天 2026-10-29 已有记录（tag=D2R2L_DAY1），同日去重，不重复运行` → 同日去重生效、且 `Last Result=0` 是“跳过”而非“跑完”。

## 2. 登录模式风险（高）

- 现状 `Interactive only`：**仅在 `luochuan` 已登录（含锁屏）时运行**；若 10-30 10:00 处于注销/切换用户状态 → **不会触发**。
- 两种可选改法（**本轮只评估，未执行**）：
  1. 改为“无论用户是否登录都运行”：需保存凭据（`/RU` + `/RP`）或提权，家庭版可能被策略限制，且有凭据落盘风险；
  2. **保持 Interactive，增加“登录时触发”补偿**（`ONLOGON` 触发器）：漏跑后一旦登录立刻补跑一次，由包装器的同日去重避免重复。**推荐先做 2**，风险低、无需凭据。
- 判定：当前**不能排除“10-30 未登录导致漏跑”**。

## 3. 电源与唤醒风险（中）

| 检查 | 实测 | 判读 |
| --- | --- | --- |
| `powercfg /a` | 支持 **待机 (S0 低电量待机) 连接的网络**；S1/S2/S3 均不可用 | 现代待机（Connected Standby），任务通常可在 S0 后台执行 |
| `powercfg /waketimers` | **失败：需要管理员权限** | **未验证**：无法确认任务是否配置唤醒定时器 |
| `schtasks` 字段 | 未出现 `Wake To Run` 相关项（`/V` 输出无该字段） | 默认不唤醒 → 若进入休眠/关机则错过 |
| 关机/休眠 | 未检查（需人工确认机器是否整夜开机） | **未知** |

- 结论：**S0 待机 ≠ 一定执行**（取决于设备是否真正睡眠、是否断开网络）；若 10-30 10:00 机器关机或休眠 → 必然漏跑。
- 建议（未执行）：① 保持“登录时触发”补偿；② 若允许，管理员执行 `powercfg /waketimers` 并考虑给任务加 `WakeToRun`。

## 4. 同日去重逻辑复核（`eval/schedule/run_daily_gate.ps1`）

| 逻辑 | 代码位置 | 实测/判读 |
| --- | --- | --- |
| 同日去重 | L73–L77：`$days \| Where-Object { $_.date -eq $Today }`，命中即 `exit 0` | 已由 17:32/17:35 两次手动运行验证（日志见 §1） |
| 窗口已满 | L80–L83：`$days.Count -ge 3` → `exit 0` | 当前 1 条，未触发；逻辑正确 |
| 天数推进 | L86–L87：`$n = $days.Count + 1` | 当前 1 条 → 10-30 触发时 n=2（Day2），符合预期 |
| 报告归档 | L106–L120：按 `daily_gate_*.json` 的“新增文件”定位，复制为 `D2R2L_DAY<n>_<ts>.json` | 依赖“运行前快照 + 运行后差集”，并发时会误判（见下） |
| 台账写入 | L122–L142：追加 `n/date/tag/report/verdict/exit` | **只记 run_date，没有 `scheduled_date` 字段** |
| 摘要 | L144–L225：写 `D2R2L_DAY<n>_摘要.md`（UTF-8 BOM） | 正确 |
| 退出码 | L227–L233：门禁非 0 原样透传；异常 `exit 2` | 契约清晰，可被 CI 复用 |

**反例检查（逐条推演，未实跑）**

| # | 场景 | 推演结果 | 风险 |
| --- | --- | --- | --- |
| E1 | 10-30 10:00 触发时台账仍 1 条 | `n=2`、`tag=D2R2L_DAY2`、写 Day2 → **正确** | 无 |
| E2 | 若脚本把“今日日期”与“最近记录日期”比较（错误实现） | 会误跳过 Day2 | **当前实现按 `date -eq $Today` 判定，不会犯此错** |
| E3 | 10-30 漏跑，10-31 手动补跑 | 台账新增 `date=2026-10-31, n=2`；10-31 再跑 Day3 会被**同日去重**挡住 → 窗口变成 10-29 / 10-31 / 11-01 | **窗口被拉长 1 天**（待确认项） |
| E4 | 手动与定时任务在 10-30 10:00 并发 | 两者都读到 1 条 → 都可能执行；后写者覆盖台账，可能产生两份 `daily_gate_*` 报告并归档成同名不同 ts | 低概率，但**无锁** |
| E5 | 台账存在“未来日期”或重复日期 | `n = count + 1` 会偏移编号 | 手写台账时才可能 |

## 5. 报告落盘路径可写性

| 路径 | 实测 | 判读 |
| --- | --- | --- |
| `eval/reports/` | 写入探测成功（True） | 可写 |
| **实际日志目录** `eval/reports/schedule/`（脚本 L30 `$LogDir` 指向此处） | 存在且有 `daily_gate_20261029.log`；写入探测成功 | 可写 |
| `eval/schedule/logs/`（提示词提到的路径） | **不存在**（脚本不写这里） | **口径差异**：实际日志在 `eval/reports/schedule/`；本次检查时临时创建的空目录已删除，避免误导 |

> 结论：路径可写性无问题；但“日志目录到底是哪个”必须在文档与次日清单里统一为 `eval/reports/schedule/`，否则次日会查错位置。

## 6. 风险结论汇总

| 风险 | 等级 | 证据 | 是否已排除 |
| --- | --- | --- | --- |
| `Interactive only`（未登录不运行） | **高** | `schtasks` Logon Mode | 否（需加登录触发器或改运行模式） |
| 休眠/关机错过 10:00 | **中** | `powercfg /a` 支持 S0；`/waketimers` 需管理员 | 否（未验证唤醒） |
| 去重逻辑误判 | **低** | 代码 L73–L87 + 两次同日跳过日志 | 是（逻辑正确；E3/E4 为已知边界） |
| 路径不可写 | **无** | 两处写入探测成功 | 是 |
| 任务未注册 | **无** | `Status=Ready`、`Next Run=10-30 10:00` | 是 |
| holdout 被误跑 | **无** | 三组 holdout mtime 未变、无新增 | 是 |

## 7. 建议（本轮只评估，未执行）

1. **加“登录时触发”补偿**（推荐）：新增一个 `ONLOGON` 任务调用同一包装器；登录后立即补跑，同日去重兜住不重复。
2. **不要强改“无论是否登录”**：家庭版 + 无管理员，凭据落盘不划算。
3. **唤醒**：如允许提权，管理员跑 `powercfg /waketimers` 并在任务里设 `WakeToRun`；否则靠“登录时补偿”。
4. **去重口径**（建议下一轮，不作为本轮动作）：台账增加 `scheduled_date`，去重按 `scheduled_date` 判定，避免 E3 把窗口拉长。
5. **并发锁**（建议下一轮）：包装器加一个简单锁文件，避免 E4 手动/定时并发。

## 8. 明确声明

- **10-30 是否漏跑：未验证**。当前时点 2026-10-29 17:40，未到 10-30 10:00，任何“已漏跑/未漏跑”的结论都不成立。
- 本轮**未改** `eval/schedule/*`；`17:35` 的 `Last Result=0` 是**手动 `/run` 的同日去重**结果，**不得**当作自然触发证据。

---

## 9. 改造后复核（2026-10-29 18:05，调度配置改造轮）

> 本节由 `scheduled_date` 去重 + 并发锁 + ONLOGON 补偿轮次追加；§1–§8 为改造前历史结论，保留不改。

### 9.1 三条遗留问题：已处理

| # | 原问题（改造前） | 状态 | 证据 |
| --- | --- | --- | --- |
| 1 | **去重按 `run_date`（`days[].date`）**，跨日补跑会把窗口拉长（E3） | **已处理** | `run_daily_gate.ps1` 去重键改为 `effective_scheduled_date`（`scheduled_date` 优先，缺失回退 `date`）；单测 C1/C2/C3 通过；真实 `-DryRun` 日志 `scheduled_date=2026-10-29 已有记录(tag=D2R2L_DAY1) → 去重 exit 0`（17:59:09） |
| 2 | **无并发锁**，手动/定时可能同时跑（E4） | **已处理** | 新增 `eval/reports/schedule/.daily_gate.lock`（age<2h 跳过、≥2h 清理、`finally` 释放、两任务共用）；单测 C5/C6 通过 |
| 3 | **无 ONLOGON**，未登录时段漏跑无法补偿 | **已处理（注册级）** | `Text2SQL_DailyGate_ONLOGON` 已注册：`Status=Ready`、`Logon Mode=Interactive only`、`Schedule Type=At logon time`、`Stop … 01:00:00`；`/run` 去重证据见 `eval/D2R2L_ONLOGON.md` §3 |

### 9.2 两任务 query 关键字段（2026-10-29 18:00 后）

| 字段 | `Text2SQL_DailyGate`（主） | `Text2SQL_DailyGate_ONLOGON`（补偿） |
| --- | --- | --- |
| Status | `Ready` | `Ready` |
| Next Run Time | `2026/10/30 10:00:00` | `N/A`（登录触发） |
| Last Run Time | `2026/10/29 17:35:12` | `2026/10/29 18:00:29` |
| Last Result | `0` | `0` |
| Logon Mode | `Interactive only` | `Interactive only` |
| 运行时限 | `02:00:00` | `01:00:00` |

> **两处 `Last Result=0` 均来自手动 `/run`（同日去重），不是自然触发证据。**
> 主任务的 `Last Run Time` 仍是改造前的 17:35，说明本轮**没有**触发主任务。

### 9.3 仍未决

| 项 | 状态 | 说明 |
| --- | --- | --- |
| `powercfg /waketimers`（唤醒定时器） | **未决** | 需管理员权限，本轮未提权，未验证 |
| 10-30 自然触发 | **仍需验证** | 2026-10-30 10:00 后查 `D2R2L_DAY2_*`、台账、日志；见 `eval/D2R2L_NEXTDAY_CHECKLIST.md` |
| 跨日补跑的窗口归属 | **pending_user_decision** | 见 `eval/D2R2L_WINDOW_PENDING.md` |

### 9.4 本轮结论（不夸大）

- 已降低“未登录时段漏跑”的概率（登录触发补偿 + 幂等去重），**但不能保证 10-30 一定跑到**；
- **10-30 是否漏跑：仍未验证**；实际触发结果待 2026-10-30 当日核验。

---

## 10. 风险表状态更新（2026-10-29 晚间，锁超时 30m + 跨日必传 + 方案 A 固化轮）

> §1–§9 为历史结论，保留不改；本节为**当前有效状态**（以此为准）。

### 10.1 已关闭项

| 原风险 | 原判读 | 现状态 | 证据 |
| --- | --- | --- | --- |
| **ONLOGON 未验证**（只有注册、无真实登录触发证据） | 高/未决 | **已验证真实登录触发** | 10-29 **21:36:23** 自然登录触发，`Last Result=0`；日志 `scheduled_date=2026-10-29 已有记录(tag=D2R2L_DAY1) → 去重 exit 0`（**同日去重成功**，未重跑门禁、未改台账） |
| **无锁 / 锁超时过长**（2h 无法覆盖“进程被强制终止”后的快速恢复；无锁时并发可双跑） | 中 | **已加锁，超时 30m** | 共用 `eval/reports/schedule/.daily_gate.lock`；`-LockTimeoutMinutes` 默认 **30**；`age < 30m` → `exit 0`，`age ≥ 30m` → `stale lock removed` 后继续；`finally` 释放。单测 C5（20 分钟锁 → 跳过）/ C6（3 小时锁 → 清理）均 PASS |
| **跨日补跑口径含糊**（会把补跑日当窗口日，或默认 true 被误用） | 中 | **已固化（方案 A + 跨日必传）** | 跨日缺 `-CountsTowardWindow` → `exit 2`；显式 `true` → 正常推进；`counts_toward_window=false` 不计入窗口；见 `eval/D2R2L_WINDOW_PENDING.md` |

### 10.2 仍未决（不得视为已排除）

| 风险 | 等级 | 状态 | 说明 |
| --- | --- | --- | --- |
| **10:00 定时触发未验证** | 高 | **未决** | 主任务 `Next Run Time=2026/10/30 10:00:00`、`Status=Ready`（已重新注册核对），但**尚无一次自然定时触发证据**；10-30 当日核验（见 `eval/DAY2_BATTLE_PLAN.md`） |
| **`powercfg /waketimers` 未验证** | 中 | **未决** | 需管理员权限，本轮未提权；任务 `WakeToRun=false`，无唤醒定时器证据 |
| **关机/休眠仍会漏 10:00** | 中 | **仍存在** | `Interactive only` + 不唤醒 → 10:00 若关机/休眠必然漏跑；只能靠 `StartWhenAvailable`（开机后补跑）+ ONLOGON 兜底，且**两者都要求随后有人登录** |

### 10.3 本轮改造后的两任务实测（手动 `/run`，非自然触发）

| 任务 | Last Run Time | Last Result | 日志结论 |
| --- | --- | --- | --- |
| `Text2SQL_DailyGate` | 2026-10-29 21:54:54 | **0** | `同日运行…counts_toward_window=true（默认）` → `已有记录(tag=D2R2L_DAY1) → 去重 exit 0` |
| `Text2SQL_DailyGate_ONLOGON` | 2026-10-29 21:55:11 | **0** | 同上；无“缺参/中止/参数错误” |

- 两次 `/run` 后台账仍 **1 条**、sha `27D46532…0F5C`、无新增 `daily_gate_*`/`D2R2L_DAY2_*`、无残留锁。
- `schtasks /query`：主任务 `Status=Ready`、`Next Run Time=2026/10/30 10:00:00`；ONLOGON `Status=Ready`、`Schedule Type=At logon time`（`Next Run Time=N/A` 属正常）。


