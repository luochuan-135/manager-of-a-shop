# D2R2L 窗口口径：跨日补跑的处理 —— **已决策：方案 A**（2026-10-29）

- 状态：**`decided: 方案 A`**（2026-10-29 晚间决策；原文 `pending_user_decision` 至此关闭）
- 适用条件：2026-10-30 未自然触发（关机/休眠/未登录等），在 **2026-10-31 或更晚**才补跑
- 相关：`eval/D2R2L_SCHED_FIX_PROTOCOL.md` §1/§2/§4、台账 `eval/reports/D2R2L_DAYS.json`、包装器 `eval/schedule/run_daily_gate.ps1`
- 当前实际状态：台账 **1/3**（`scheduled_date=2026-10-29`、`D2R2L_DAY1`、green）；10-30 是否漏跑**未验证**

---

## 1. 决策

**选定方案 A：按 `scheduled_date` 顺延计入窗口。**

| 项 | 决策值 |
| --- | --- |
| 补跑归属日 | `scheduled_date=2026-10-30`（不改成补跑当天） |
| 执行日 | `run_date=2026-10-31`（补跑当天） |
| 是否计入窗口 | **`counts_toward_window=true`** |
| 编号 / tag | `n=2`、`tag=D2R2L_DAY2_MANUAL`（`manual_backfill` 后缀） |
| 窗口日 | `10-29 / 10-30(补) / 11-01` |
| Day3 归属 | **2026-11-01**（`tag=D2R2L_DAY3`） |
| 10-31 当天 | **只补 10-30 的 Day2，不再跑 Day3** |

理由：保住“按应跑自然日编号”的 Audit 链，不浪费已完成的 Day1；跨日只错位一天，代价小于方案 B 的整窗作废。

## 2. 包装器已固化的约束（方案 A 落地）

1. `counts_toward_window` 写台账时是**布尔值**（不再写 `"pending"`）。
2. **跨日（`scheduled_date != run_date`）必须显式传 `-CountsTowardWindow true|false`**，缺省即
   日志 `跨日补跑必须显式指定 -CountsTowardWindow true|false，已中止` + **`exit 2`**。
   - 这是唯一中止场景；**自动触发路径不会触发**（无 `-ScheduledDate` → `scheduled_date=run_date`，`counts=true` 默认）。
3. 窗口计数：按不同 `effective_scheduled_date` 计 3 天；**`counts_toward_window=false` 的行不计入窗口**。
4. 锁超时 `-LockTimeoutMinutes`（默认 **30 分钟**），`finally` 释放。

## 3. 完整补跑命令（可直接复制）

场景：10-30 漏跑，2026-10-31 补跑（**在 10-31 的 10:00 定时触发 / 登录补偿真正跑之前执行**）。

```powershell
# 0) 先只计算，确认 tag 与口径（不跑门禁、不写报告、不改台账）
powershell -NoProfile -ExecutionPolicy Bypass -File "eval\schedule\run_daily_gate.ps1" `
  -ScheduledDate 2026-10-30 -TriggeredBy manual_backfill -Reason not_triggered `
  -CountsTowardWindow true -DryRun

# 1) 确认无误后正式补跑（约 100s）
powershell -NoProfile -ExecutionPolicy Bypass -File "eval\schedule\run_daily_gate.ps1" `
  -ScheduledDate 2026-10-30 -TriggeredBy manual_backfill -Reason not_triggered `
  -CountsTowardWindow true

# 2) 跑完后核对
Get-Content "eval\reports\D2R2L_DAYS.json" -Raw
Get-ChildItem "eval\reports" -Filter "D2R2L_DAY2_*"
```

- `-Reason` 取值：`not_triggered` / `triggered_failed` / `dedupe_misfire` / `wrapper_skip`（按根因填）。
- 同日补跑（`scheduled_date = run_date`，例如 10-30 当天补 10-30）**不需要传 `-CountsTowardWindow`**，默认 `true`：

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File "eval\schedule\run_daily_gate.ps1" `
  -ScheduledDate 2026-10-30 -TriggeredBy manual_backfill -Reason not_triggered
```

## 4. 补跑后台账登记字段（预期值）

```json
{
  "n": 2,
  "scheduled_date": "2026-10-30",
  "run_date": "2026-10-31",
  "tag": "D2R2L_DAY2_MANUAL",
  "report": "eval/reports/D2R2L_DAY2_MANUAL_<ts>.json",
  "verdict": "green|yellow|red",
  "exit": 0,
  "triggered_by": "manual_backfill",
  "reason": "not_triggered",
  "counts_toward_window": true
}
```

## 5. 操作顺序红线（务必遵守）

1. **必须先补 10-30，再让 10-31 的自动/登录任务跑。** 若 10-31 的 `Text2SQL_DailyGate`（10:00）或
   `Text2SQL_DailyGate_ONLOGON` 先产出 `scheduled_date=2026-10-31` 的记录，窗口日会变成
   `10-29 / 10-31 / …`，方案 A 的“Day3 在 11-01”即失效（此时应按实际台账重新登记，不得硬按 11-01 记）。
2. **10-31 只补 10-30；同日不得再跑 Day3。**
3. 若补跑判红（exit 1）：只做只读归因，不改码；登记证据后另开修复轮次。
4. 补跑后窗口为 **2/3**（10-29、10-30）；满 3 天需等 **11-01** 的 Day3。

## 6. 方案 B（未采用，留档）

以 2026-10-31 为新 Day1 重算 10-31 / 11-01 / 11-02，并把旧 Day1 标记 `counts_toward_window=false`
（包装器已支持该语义的计数过滤）。代价：Day1 沉没 + 窗口整体后移 2 天，故**不选**。

| 维度 | A（顺延，**已选**） | B（作废重计，未选） |
| --- | --- | --- |
| 已完成 Day1 | 保留计入 | 作废（`counts=false`） |
| Day2 归属 | `scheduled=10-30`（实跑 10-31） | 不补 10-30 |
| 窗口日 | 10-29 / 10-30 / 11-01 | 10-31 / 11-01 / 11-02 |
| 实现 | 本轮已固化（跨日必传 + 计数过滤） | 需人工改台账 |

> 若 10-30 **未漏跑**（Day2 正常产出），本决策自然不触发，无需补跑。
