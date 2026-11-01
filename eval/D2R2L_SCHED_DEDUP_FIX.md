# D2R2L 调度去重改造专项记录（`scheduled_date` 去重 / 锁 / 必传参数）

- 更新时点：**2026-10-29 晚间**（10-30 Day2 前夜）
- 对象：`eval/schedule/run_daily_gate.ps1`、`eval/schedule/test_dedup_scheduled_date.ps1`
- 配套：`eval/schedule/CHANGELOG.md`（sha 与改动明细）、`eval/D2R2L_WINDOW_PENDING.md`（方案 A）、`eval/DAY23_EVE_BOOT.md`（战备基线）

> 说明：本文件原不存在（改造轮只在 `eval/schedule/CHANGELOG.md` 与 `eval/D2R2L_SCHEDULE_CHECK.md` §9 留痕），
> 现按 10-29 晚间收尾要求新建并追加“锁超时与必传参数”小节。

---

## 1. 改造①（2026-10-29 17:5x）：去重键 + 并发锁 + ONLOGON

| 项 | 内容 |
| --- | --- |
| 去重键 | `days[].date` → `effective_scheduled_date`（`scheduled_date` 优先，缺失回退 `date` → `run_date`） |
| 窗口计数 | 记录条数 ≥ 3 → 不同 `effective_scheduled_date` ≥ 3 |
| 锁 | `eval/reports/schedule/.daily_gate.lock`，主任务与 ONLOGON 共用，`finally` 释放 |
| 新参数 | `-ScheduledDate`、`-TriggeredBy`、`-Reason`、`-DryRun`、`-LedgerPath`、`-LogDir` |
| 证据 | 单测 7 例 + 3 条安全校验全 PASS；真实 `-DryRun` 去重 `exit 0`；台账 sha 未变 `27D46532…0F5C` |

## 2. 锁超时与必传参数（改造②，2026-10-29 晚间）

### 2.1 锁超时 2h → **30m**

| 项 | 改造前 | 改造后 |
| --- | --- | --- |
| 实现 | `$LockTimeoutHours = 2`（硬编码） | `-LockTimeoutMinutes`（`[int]`，默认 **30**），换算 `$lockTimeoutSeconds = 分钟 * 60` |
| 占用判定 | `age < 7200s` → `exit 0` | `age < 1800s` → `exit 0`，日志写 `age=… < 30 分钟，阈值 1800s` |
| 残留清理 | `age ≥ 7200s` → 删锁继续 | `age ≥ 1800s` → `stale lock removed`，日志写 `>= 30 分钟 / 1800s` |
| 释放 | `finally` | **不变**（`finally` 释放，异常/非 0 退出同样释放） |

理由：门禁单次约 100s，30 分钟足以覆盖正常单次运行；进程被强杀后不必再等 2 小时，避免“锁挡住后续补跑”。

### 2.2 跨日必传 `-CountsTowardWindow`（防炸雷核心）

规则（`run_daily_gate.ps1` §0.2）：

1. `$runDate` = 今天；`$schedDate` = `-ScheduledDate`（缺省 = `$runDate`）；`$crossDay = ($schedDate -ne $runDate)`；
2. `$crossDay` 且 **未传** `-CountsTowardWindow` → 日志 `跨日补跑必须显式指定 -CountsTowardWindow true|false，已中止` + **`exit 2`**（唯一中止场景）；
3. `$crossDay` 且已传 → `counts = 显式值`；
4. 同日：未传 → `counts = true`（默认）；已传 → 用显式值；
5. `-DryRun` 同样执行该校验，之后不跑门禁、不写报告、不改台账。

**自动触发安全线**：两个计划任务 XML 的 `<Arguments>` 都**不带任何业务参数** → `scheduled_date = run_date` → 永不进入中止分支。
`-CountsTowardWindow` 声明为 `[object]` 并在脚本内归一化（`true/false/1/0/$true/$false`）——
PowerShell 5.1 的 `[Nullable[bool]]` 在参数绑定阶段就拒绝字面量 `true|false`（实测报 `ParameterArgumentTransformationError`）。

### 2.3 窗口计数过滤（方案 A 语义落地）

- `Test-CountsTowardWindow`：`counts_toward_window = false`（或 `"false"`/`0`）的行**不计入窗口**；
- 窗口计数 = 不同 `effective_scheduled_date`（仅计 `counts != false`）；
- 日志形如 `台账记录 N 条，不同 effective_scheduled_date X 个（…）；…；不计入窗口 Y 个（…）`；
- **去重仍按全部记录**的日期（已记录日期不会重复跑），仅“计数”过滤。

## 3. 防炸雷实测证据（2026-10-29 21:5x）

### 3.1 主任务 `/run`（无参数，`Last Result=0`）

```
[2026-10-29 21:54:58] 开始：项目根=…；scheduled_date=2026-10-29；run_date=2026-10-29；triggered_by=scheduled；reason=；dry_run=False
[2026-10-29 21:54:59] 同日运行：scheduled_date=2026-10-29 / run_date=2026-10-29；counts_toward_window=true（默认）
[2026-10-29 21:54:59] 台账记录 1 条，不同 effective_scheduled_date 1 个（2026-10-29）；窗口上限 3 天；不计入窗口 0 个（）
[2026-10-29 21:54:59] scheduled_date=2026-10-29 已有记录(tag=D2R2L_DAY1) → 去重 exit 0（不跑门禁、不写报告、不改台账）
```

### 3.2 ONLOGON `/run`（无参数，`Last Result=0`）

```
[2026-10-29 21:55:16] 开始：…；scheduled_date=2026-10-29；run_date=2026-10-29；triggered_by=scheduled；dry_run=False
[2026-10-29 21:55:16] 同日运行：…；counts_toward_window=true（默认）
[2026-10-29 21:55:16] 台账记录 1 条，不同 effective_scheduled_date 1 个（2026-10-29）；窗口上限 3 天；不计入窗口 0 个（）
[2026-10-29 21:55:16] scheduled_date=2026-10-29 已有记录(tag=D2R2L_DAY1) → 去重 exit 0（不跑门禁、不写报告、不改台账）
```

- 两次日志**均无**“缺参/中止/参数错误”；台账仍 1 条、sha `27D46532…0F5C`；无新增报告；无残留锁。

### 3.3 跨日报错路径（临时台账，不碰真实台账）

| 命令要点 | 实测 |
| --- | --- |
| `-DryRun -ScheduledDate 2026-10-30`（不传 counts，`run_date=2026-10-29`） | `跨日补跑必须显式指定 -CountsTowardWindow true` 或 `false`，已中止 → **`exit 2`** |
| 同上 + `-CountsTowardWindow true` | `跨日补跑：…；counts_toward_window=True（显式指定）` → `-DryRun：将执行 tag=D2R2L_DAY2` → **`exit 0`** |
| 同上 + `-CountsTowardWindow false` | `counts_toward_window=False` → `exit 0`（供方案 B 作废重计用） |
| 自动路径（无 `-ScheduledDate`） | `同日运行…counts_toward_window=true（默认）` → `exit 0`（**不中止**） |

### 3.4 单测（`test_dedup_scheduled_date.ps1`，13 条）

```
[PASS] C1 … C7（含 C5 20 分钟锁 → 跳过、C6 3 小时锁 → 清理且日志含 30 分钟）
[PASS] C8 跨日缺CountsTowardWindow则exit2 :: exit=2
[PASS] C9 跨日传true则通过 :: exit=0; tag=True; counts=True=True
[PASS] C10 counts=false不计入窗口 :: exit=0; 计入2天=True; 排除1天=True; tag=DAY3=True
[PASS] S1 真实台账sha未变 / S2 未新增报告 / S3 测试锁已清理
==== 汇总：共 13 条，FAIL 0 条 ====   SUITE_EXIT=0
```

## 4. 约束与未决

| 项 | 状态 |
| --- | --- |
| XML 是否改动 | **未改**（无新参数；`-File` 路径 / `WorkingDirectory` / `ExecutionTimeLimit` 已核对） |
| 10-30 10:00 自然触发 | **仍未验证**（`Next Run=2026/10/30 10:00:00`，见 `eval/DAY2_BATTLE_PLAN.md`） |
| `powercfg /waketimers` | **未验证**（需管理员） |
| 跨日补跑窗口归属 | **已决策：方案 A**（`-ScheduledDate 2026-10-30 -CountsTowardWindow true`） |
