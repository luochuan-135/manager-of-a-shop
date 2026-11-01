# D2R2-lite 3 天窗口状态（Day1 green / Day2 作废 / Day2-FIX green / Day3 待 10-31）

- 代码目录：`E:\Project\ai_product\xiangmu2zu\6_agentwenjiaoxitong\3_code\data-agent\data-agent`
- 窗口标识：`D2R2L`（口径版本 **v2**：旧口径 + `execution_error` + `answer_empty_sql` + `default_empty_sql`）
- 起始：**新口径 Day1 = 2026-10-29**（旧口径 Day1 已于同日作废，见 `eval/D2_DAILY_GATE_3DAYS.md` §0）
- 台账：`eval/reports/D2R2L_DAYS.json`

## 1. 窗口状态：**2/3 有效天**

| n | 日期 | tag | 报告 | verdict | exit | 计入窗口 |
| --- | --- | --- | --- | --- | --- | --- |
| 1 | 2026-10-29 | `D2R2L_DAY1` | `eval/reports/D2R2L_DAY1_20261029_172739.json` | **green** | **0** | 是（有效） |
| 2 | 2026-10-30 | `D2R2L_DAY2` | `eval/reports/D2R2L_DAY2_20261030_101413.json` | red（**环境误报，已作废**） | 1 | **否**（`counts_toward_window=false`、`invalidated=true`） |
| 2 | 2026-10-30 | `D2R2L_DAY2_FIX` | `eval/reports/D2R2L_DAY2_FIX_20261030_111158.json` | **green** | **0** | 是（**有效**，`counts_toward_window=true`、`invalidated=false`） |
| 3 | 待定（≥ 2026-10-31） | `D2R2L_DAY3` | 待跑 | - | - | 待跑 |

- 三天状态：**Day1（2026-10-29）green / Day2（2026-10-30）作废 / Day2-FIX（2026-10-30）green**；**Day3 待 10-31**。
- Day1 摘要：`eval/reports/D2R2L_DAY1_摘要.md`（smoke 12/12、探针新口径 41/41、flaky 0、`KNOWN_FAILS` 空、耗时 100.45s、`holdout_run=false`）
- Day2-FIX 摘要：`eval/reports/D2R2L_DAY2_FIX_摘要.md`（smoke 12/12、执行错误 0、违规 0、严格 EA 6/6、
  探针 41/0/0、`answer_empty_sql`/`default_empty_sql` 均 0、耗时 140.26s、`holdout_run=false`）；
  事故与处置全过程见 `eval/DAY2_FIX_SUMMARY.md`。
- **3 天窗口只计有效天**：Day2（10:14:13 的 red）已判为**环境未就绪误报**（开机 10:09:50 → 任务 10:10 补跑 → Docker 10:13:51 才启动），
  台账标 `invalidated=true`：**不计数、也不阻塞同 `scheduled_date` 重跑**；原始报告保留作审计。
  同日 11:11:58 的 `D2R2L_DAY2_FIX` 才是 2026-10-30 的有效天。
- **未满 3 个有效自然日不得判 D2-4 通过**，D2 整体状态为“进行中（2/3 有效天）”。

## 2. Day2 / Day3 触发方式

1. **首选：定时任务（两个，同一包装器）** ——
   - `Text2SQL_DailyGate`：每天 10:00，首次 2026-10-30；
   - `Text2SQL_DailyGate_ONLOGON`：当前用户登录时补偿一次（不传 `-ScheduledDate`，默认登录当日）；
   - 幂等口径：按 **`effective_scheduled_date`** 去重、窗口满即跳过、两任务**共用** `eval/reports/schedule/.daily_gate.lock`。
   - 详见 `eval/D2R2L_SCHEDULE.md`、`eval/D2R2L_ONLOGON.md`、`eval/schedule/README.md`。
2. **次日手动补跑** —— 若定时/登录任务均未产出（未登录 / 睡眠错过 / 权限），**必须显式传参**：

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File "eval\schedule\run_daily_gate.ps1" `
  -ScheduledDate 2026-10-30 -TriggeredBy manual_backfill -Reason <code>
```

   （`<code>`：`not_triggered` / `triggered_failed` / `dedupe_misfire` / `wrapper_skip`；包装器自动归档 `D2R2L_DAY<n>_MANUAL_<ts>.json`、写摘要、追加台账，**无需**再手工跑 `daily_gate.py`）。
   - 只看计算不跑门禁：`-DryRun`。
   - 跨日补跑的窗口归属 **已决策：方案 A**（`-ScheduledDate 2026-10-30 -CountsTowardWindow true`，Day3 顺延到 11-01），见 `eval/D2R2L_WINDOW_PENDING.md`。
   - 包装器约束：**跨日必须显式传 `-CountsTowardWindow true|false`**（缺省 `exit 2`）；锁超时 **30m**；自动触发无参数时 `counts=true` 默认。

3. **严禁同日补跑 Day2/Day3**：每个 `<n>` 必须落在各自的后续自然日；同日旧/新口径报告不混算。

> 窗口状态（2026-10-30 11:11 复核）：**2/3 有效天**（Day1 有效；Day2 环境误报已作废；Day2-FIX 已重跑 green；Day3 待 10-31）。
> 10-30 定时任务**确实触发了**（10:14:13 产红报告），失败根因是环境未就绪而非漏跑；
> 包装器已加环境前置检查（`Wait-ForServices`，见 `eval/D2R2L_SERVICE_PRECHECK.md`），Docker 未就绪时 `exit 2` 且不写台账；
> 环境恢复后于 11:11:58 手动重跑 `-Tag D2R2L_DAY2_FIX` 得 **green / exit 0**（详见 `eval/DAY2_FIX_SUMMARY.md`）。

## 3. 挂 CI：**暂缓（本轮不写 `.github/workflows/daily_gate.yml`）**

理由（写死）：

1. **3 天窗口未满（2/3）**：Day3（2026-10-31）未跑，无法判断“连续 3 日稳定”，此时挂 CI 等于用两天结论背书；
2. `D2_DAILY_GATE_3DAYS.md` §4 的 C1–C6 条件尚未全部具备（C1 要求 3 个自然日均 `exit 0`）；
3. 探针存在历史 flaky 记录（LLM 生成形态抖动），单日绿不足以排除偶发；
4. 定时任务已注册（主任务 `Text2SQL_DailyGate` + 登录补偿 `Text2SQL_DailyGate_ONLOGON`）；10-30 **自然触发已验证**（10:14:13 产报告），
   但该次因 Docker 未就绪判红并作废，有效天靠同日手动重跑 `D2R2L_DAY2_FIX` 补上——**“自然触发即 green”尚未验证**；
5. 调度改造（`scheduled_date` 去重 + 共用锁（超时 30m）+ ONLOGON + 跨日必传 `-CountsTowardWindow`）已完成并自测通过（见 `eval/D2R2L_SCHED_DEDUP_FIX.md`、`eval/schedule/CHANGELOG.md`），但**窗口仍为 2/3**，不构成挂 CI 的依据；
6. 2026-10-29 晚间只写了 **CI 契约草案** `eval/CI_DAILY_GATE.md`（退出码/触发/artifact/观察期/前置条件），**未新增任何 CI workflow 文件**；待 3 天日报齐全后再另开决策（草案要求先“只跑不阻断”观察 ≥ 1 周）。

> 窗口状态（2026-10-30 11:11 复核）：**2/3 有效天**（台账 3 条 = 2 条有效 + 1 条 `invalidated`；
> 已新增 `D2R2L_DAY2_FIX_20261030_111158.json` 报告，verdict=green / exit=0）。

**未满不得判挂 CI 通过**：任何人看到 2/3 都应视为“进行中”，不得据此宣布 D2 完成。

## 4. 10-30 检查清单（已执行）与 10-31 待办

> 本清单为 10-30 当日核对项，**已执行完毕**：第 1–7 项结论见 §1（Day2 先误报后作废、Day2-FIX green）。
> 完整版（含漏跑三类根因、显式补跑参数、窗口 pending）见 `eval/D2R2L_NEXTDAY_CHECKLIST.md`。
> **10-31 待办**：核对 `D2R2L_DAY3_*` 是否产出；若 Docker 未起则**先起 Docker 再手动重跑**，
> 命令 `-Tag D2R2L_DAY3_FIX -ScheduledDate 2026-10-31 -CountsTowardWindow true`；详见 `eval/DAY2_BATTLE_PLAN.md`。

1. `eval/reports/D2R2L_DAY2_*`（`scheduled_date=2026-10-30`）是否存在？存在 → 定时/登录任务成功；缺失 → 按清单 §3 判根因，再按 §4 显式补跑。
2. 打开 `eval/reports/D2R2L_DAY2_摘要.md`：`verdict` 是否 green、`exit=0`、`red=[]`/`yellow=[]`。
3. 探针五套件 `flaky` 是否为 0（尤其 `forbidden` / `greeting`），`flaky_rate ≤ 0.05`。
4. `KNOWN_FAILS` 是否仍为空、`unregistered=[]`；`answer_empty_sql` / `default_empty_sql` 是否为 0。
5. `eval/reports/D2R2L_DAYS.json` 是否出现 `scheduled_date=2026-10-30` 且窗口变 2 天；日志是否落在 `eval/reports/schedule/daily_gate_20261030.log`。
6. 两任务 `schtasks /query` 的关键字段（Last Run Time / Last Result / Next Run Time）。
7. 若 Day2 判红：**只读归因**，不改码；登记证据后另开修复轮次（修复后重跑完整门禁）。
