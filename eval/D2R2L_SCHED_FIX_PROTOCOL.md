# D2R2L 调度配置改造协议（步骤 2）

- 适用范围：`eval/schedule/run_daily_gate.ps1`（包装器）、`eval/schedule/daily_gate_onlogon.xml`（新增）、`eval/schedule/test_dedup_scheduled_date.ps1`（新增）
- 生效前提：**先完成去重改造（`scheduled_date` + 锁），再做 ONLOGON**（顺序不可反）
- 本轮不改业务/门禁/数据集，只做调度层幂等与补偿

---

## 1. `scheduled_date` 定义

| 项 | 规定 |
| --- | --- |
| 语义 | **本应运行门禁的那个自然日**（窗口归属日），与“实际跑起来的日期”可以不同 |
| 定时触发 | 等于当日（`(Get-Date).ToString('yyyy-MM-dd')`） |
| 手动补跑 | **必须显式传 `-ScheduledDate`**；**不得默认取 `run_date`/今天** |
| 分隔 | `scheduled_date` 决定“窗口第几天”，`run_date` 只记“实际执行日” |
| 格式 | `yyyy-MM-dd`（本地时区，Asia/Shanghai） |

> 反例（禁止）：10-30 漏跑，10-31 直接跑脚本而不传 `-ScheduledDate` → 会把 10-31 当 10-30，造成窗口漂移且无法审计。

## 2. 去重键

- **去重键 = `effective_scheduled_date`**，取值规则：
  1. 记录有非空 `scheduled_date` → 直接使用；
  2. 无 `scheduled_date`（旧 Day1 记录）→ **回退用 `date`**（历史记录里 `date` 即当时的自然日）；
  3. 两者都缺失（异常台账）→ 视为无效记录，**不参与去重/计数**，记日志告警。
- 去重判定：若 `{所有记录 effective_scheduled_date}` 包含本次 `-ScheduledDate` → **已有该自然日记录** → `exit 0`（不跑门禁、不写报告、不改台账）。
- `-DryRun` 下同样走该判定，命中即 `exit 0`。

## 3. 旧记录兼容

- `eval/reports/D2R2L_DAYS.json` 的 Day1 记录**只有 `date=2026-10-29`**，无 `n` 的新字段（除已有的 `n/tag/report/verdict/exit`）。
- 兼容要求：
  1. **不得丢弃**旧记录；
  2. **不得重算**已计入窗口的日期（Day1 仍算 1/3）；
  3. **不得改写**旧记录的原有字段值（仅在本次新写入时追加新字段）；
  4. 读台账时，`days` 为空 / 字段缺失 / 单条对象（非数组）都必须能安全处理。

## 4. 窗口计数与记录字段

- 窗口上限 = **3 个不同日期**。
- 计数 = `{effective_scheduled_date}` 的**去重集合大小**（不是记录条数）；≥ 3 → 窗口已满 → `exit 0`。
- 排序：按 `effective_scheduled_date` **升序**展示/推导 `n`。
- 每条记录保留/新增：

| 字段 | 说明 |
| --- | --- |
| `n` | 窗口序号（1..3），由不同 `scheduled_date` 排序后确定 |
| `scheduled_date` | 应运行自然日（新写入必填） |
| `run_date` | 实际执行日 |
| `tag` | `D2R2L_DAY<n>`；手动补跑 `D2R2L_DAY<n>_MANUAL` |
| `report` | `eval/reports/D2R2L_DAY<n>_<ts>.json` 相对路径 |
| `verdict` / `exit` | 门禁判定与退出码 |
| `triggered_by` | `scheduled` / `manual_backfill` |
| `reason` | 手动补跑的根因码（如 `not_triggered` / `triggered_failed` / `dedupe_misfire`）；定时为空 |
| `counts_toward_window` | 是否计入 3 天窗口；定时与“当日补跑”默认 `true`，跨日补跑**不擅自改语义**，写清 `-Reason` 说明 |

## 5. 并发锁

| 项 | 规定 |
| --- | --- |
| 锁路径 | `eval/reports/schedule/.daily_gate.lock` |
| 内容 | `pid`、创建时间、`scheduled_date`、`triggered_by`（纯文本键值） |
| 获取时机 | **进入实际运行前**（去重/窗口判定通过之后，调用 `daily_gate.py` 之前） |
| 命中（存在且 age < **2 小时**） | 记日志“锁被占用 → exit 0”，**不跑门禁** |
| 残留（存在且 age ≥ **2 小时**） | 视为 stale → 记日志“stale lock removed” → 删除并继续 |
| 释放 | **`finally` 内删除**（成功、门禁非 0、异常都必须删） |
| 共用 | **主任务 `Text2SQL_DailyGate` 与 `Text2SQL_DailyGate_ONLOGON` 共用同一把锁**（同一包装器 → 同一路径） |

> 2 小时阈值依据：主任务 `ExecutionTimeLimit=PT2H`，单次门禁实测 ≈100s；2 小时足以覆盖正常跑批，又能在异常残留后次日恢复。

## 6. 退出码契约（本轮只写文档，不改门禁）

| 码 | 含义 | 来源 |
| --- | --- | --- |
| `0` | 绿 / 黄 / **跳过**（同日去重、窗口已满、锁占用、`-DryRun`） | 包装器 |
| `1` | 门禁判红 | `daily_gate.py` 原样透传 |
| `2` | 包装器自身异常（路径/报告未生成/JSON 解析/IO） | 包装器 `catch` |

- 门禁其他非 0 退出码**原样透传**（不压缩成 1）。
- 该契约后续可直接被 CI 复用；**本轮禁止挂 CI、禁止写 workflow**。

## 7. 允许改动的文件清单

**允许**

- `eval/schedule/run_daily_gate.ps1`（改造）
- `eval/schedule/daily_gate_onlogon.xml`（新增）
- `eval/schedule/test_dedup_scheduled_date.ps1`（新增）
- `eval/schedule/CHANGELOG.md`（新增）
- `eval/schedule/README.md`（更新）
- `eval/D2R2L_SCHED_FIX_BOOT.md` / `eval/D2R2L_SCHED_FIX_PROTOCOL.md` / `eval/D2R2L_SCHED_FIX_SUMMARY.md` / `eval/D2R2L_ONLOGON.md` / `eval/D2R2L_WINDOW_PENDING.md`（新增）
- 更新 `eval/D2R2L_SCHEDULE_CHECK.md`、`eval/D2R2L_NEXTDAY_CHECKLIST.md`、`eval/D2R2L_3DAYS_SUMMARY.md`

**禁止**

- `eval/daily_gate.py`、`eval/run_probes_D0.py`
- `app/`、`prompts/`、`conf/`
- 三份版本锁（C5/B/C）、`uv.lock`
- C5 数据集与 split、holdout 报告
- 任何 `.github/workflows/*`

## 8. ONLOGON 原则

1. **同一包装器**：登录触发任务直接调用 `run_daily_gate.ps1`，不写第二套逻辑。
2. **不传 `-ScheduledDate`**：登录当日的 `scheduled_date` = 登录当日，由默认值决定。
3. **同 `scheduled_date` 去重**：当日已有记录（无论谁写的）→ `exit 0`，**多次登录只跑一次**。
4. **共用锁**：与主任务同一锁文件，避免 10:00 触发与 10:01 登录并发重复跑。
5. 登录补偿**不改变窗口语义**：登录只补“当日该跑但没跑”的那一天。

## 9. 窗口 pending（**只登记，不决定**）

10-30 漏跑、10-31 才补跑，两种处理方式并列登记，**本轮不作决策**（详见 `eval/D2R2L_WINDOW_PENDING.md`）：

| 方案 | 规则 | 影响 |
| --- | --- | --- |
| **A（顺延）** | `scheduled_date=2026-10-30`、`run_date=2026-10-31`，仍记 Day2；Day3 顺延到 11-01 | 窗口 10-29 / 10-30(补) / 11-01，Days 实际横跨 4 个日历日 |
| **B（作废重计）** | 把 10-29 起的窗口作废，以 10-31 重新起算 3 天 | Day1 作废重跑成本 +1 次门禁，窗口标签需重排 |

- `pending_user_decision`：需用户决策后才可执行补跑或重计；**在此之前，若发生跨日补跑，只记录、不自动改 `counts_toward_window`**。
