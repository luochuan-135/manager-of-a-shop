# D2R2-lite `daily_gate` 3 天窗口（D2R2L）台账视图

- 代码目录：`E:\Project\ai_product\xiangmu2zu\6_agentwenjiaoxitong\3_code\data-agent\data-agent`
- 台账文件：`eval/reports/D2R2L_DAYS.json`
- 口径版本：**v2（旧口径 + `execution_error` + `answer_empty_sql` + `default_empty_sql`）**
- 说明：本文件是 `D2_DAILY_GATE_3DAYS.md`（旧口径 Day1 作废记录）的 **D2R2L 口径对照视图**，
  窗口计数一律以 `eval/reports/D2R2L_DAYS.json` 为准。

## 1. 窗口状态：**2/3 有效天**

| n | 日期 | tag | 报告 | verdict | exit | 是否计入窗口 |
| --- | --- | --- | --- | --- | --- | --- |
| 1 | 2026-10-29 | `D2R2L_DAY1` | `eval/reports/D2R2L_DAY1_20261029_172739.json` | green | 0 | **计入（有效）** |
| 2 | 2026-10-30 | `D2R2L_DAY2` | `eval/reports/D2R2L_DAY2_20261030_101413.json` | red | 1 | **不计入**：**环境未就绪误报（已作废，`invalidated=true`、`counts_toward_window=false`）** |
| 2 | 2026-10-30 | `D2R2L_DAY2_FIX` | `eval/reports/D2R2L_DAY2_FIX_20261030_111158.json` | **green** | **0** | **计入（有效）**：smoke 12/12、探针 41-0-0、`KNOWN_FAILS` 空、窗口 **2/3 天** |
| 3 | 待定（≥ 2026-10-31） | `D2R2L_DAY3` | 待跑 | - | - | 待跑 |

- Day2（10:14:13）判红**不是业务缺陷**：10:09:50 开机 → 10:10 任务因 `StartWhenAvailable=true`
  立即补跑 → **Docker Desktop 10:13:51 才启动**，容器未就绪，smoke/探针大面积
  `execution_error`（`WinError 1225` / `ClientConnectorError`）。
- 处置：报告文件**保留不删**（`D2R2L_DAY2_20261030_101413.json`、smoke/探针报告），
  台账该条只追加 `counts_toward_window=false` / `reason` / `invalidated` 等字段，
  `report`/`tag`/`verdict`/`exit` 保持原值。
- Day2-FIX（11:11:58）是在环境恢复后同日重跑的有效记录：`invalidated=false`、
  `counts_toward_window=true`、`triggered_by=manual_backfill`、`reason=same_day_retry_after_env_fix`。

## 2. 计数规则（写死）

1. 按**不同 `effective_scheduled_date`** 计 3 天（`scheduled_date` 优先，缺失回退 `date`/`run_date`）。
2. `counts_toward_window=false` 且**未标** `invalidated` → 不计入窗口，**但仍参与同日去重**。
3. `invalidated=true` → **既不计数、也不参与去重**（作废记录不影响后续重跑）。
4. 跨日补跑必须显式传 `-CountsTowardWindow true|false`，缺省 `exit 2`。
5. 环境前置检查（`Wait-ForServices`）未通过 → `exit 2`，**不跑门禁、不写报告、不写台账**。

## 3. Day2-FIX 重跑（已执行，green）

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File "eval\schedule\run_daily_gate.ps1" `
  -ScheduledDate 2026-10-30 -CountsTowardWindow true -Tag D2R2L_DAY2_FIX
```

- 执行时间 **2026-10-30 11:11:58**（启动 11:09:38，耗时 140.26s，`holdout_run=false`）。
- 结果：`verdict=green`、`exit=0`、`red=[]`/`yellow=[]`；smoke **12/12**（执行错误 0、违规 0、严格 EA 6/6）；
  探针（43 条 / 计分 41，repeat=2）**41/0/0**、`flaky_rate=0.0`；`answer_empty_sql`/`default_empty_sql` 均 0；
  `KNOWN_FAILS` 登记表为空（`known_fails={}`、`registered_hit=[]`、`unregistered=[]`）。
- 归档：`eval/reports/D2R2L_DAY2_FIX_20261030_111158.json`（sha256 `2192099A…951F16`）、摘要
  `eval/reports/D2R2L_DAY2_FIX_摘要.md`。
- 台账追加新记录（`invalidated=false`、`counts_toward_window=true`），窗口 **2/3 有效天**。
- 事故记录、环境恢复步骤与复盘结论见 `eval/DAY2_FIX_SUMMARY.md`。

## 4. 同日触发记录（2026-10-30，两次）

| 时间 | 来源 | tag | 结果 | 台账处理 |
| --- | --- | --- | --- | --- |
| 10:10（门禁启动 10:10:19） | 主任务 `Text2SQL_DailyGate`（`StartWhenAvailable=true` 开机补跑） | `D2R2L_DAY2` | 10:14:13 落盘 **red / exit 1**（环境未就绪，smoke/探针大面积 `execution_error`） | **作废**：`invalidated=true`、`counts_toward_window=false`、`reason=environment_not_ready_invalid`（`invalidated_at=10:37:31`），报告保留不删 |
| 11:11（门禁启动 11:09:38） | 手动重跑（环境恢复后） | `D2R2L_DAY2_FIX` | 11:11:58 落盘 **green / exit 0** | **有效**：`invalidated=false`、`counts_toward_window=true`、`triggered_by=manual_backfill`、`reason=same_day_retry_after_env_fix` |

- 同日两次事件只有一条计入窗口：作废记录**不计数、也不参与去重**，因此 11:11 的重跑未被 10:10 的记录挡住。
- 10:16:30 曾有一次同 `scheduled_date` 触发被去重（`已有记录(tag=D2R2L_DAY2) → exit 0`），不产报告、不改台账。
