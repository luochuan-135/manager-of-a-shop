# 关机恢复：第 0 步开机自检与时点判定

- 自检时间：**2026-10-29 21:42:10（星期四）**
- 本次开机时间：**2026-10-29 21:36:04**（`LastBootUpTime`）
- 门限：**2026-10-30 10:00:00**
- 判定：`now >= 10-30 10:00` = **False** → **模式 A（改造 + 等触发）**

## 0. 对提示词前提的事实更正（重要）

提示词写“上轮调度改造未执行、ONLOGON 未注册”。**磁盘与系统状态与此不符**，以实测为准：

| 项 | 提示词前提 | 实测 | 证据 |
| --- | --- | --- | --- |
| `run_daily_gate.ps1` | 未改造 | **已改造**，sha `4da924eb…e875`；含 `scheduled_date`/`ScheduledDate`/`.daily_gate.lock` 匹配 **42** 处 | `Get-FileHash` + `Select-String` |
| 台账字段 | 未加 | 脚本读写 `scheduled_date/run_date/triggered_by/reason/counts_toward_window` | 代码 |
| ONLOGON 任务 | 未注册 | **已注册**：`Status=Ready`、`Schedule Type=At logon time`、`Last Run=2026/10/29 21:36:23`、`Last Result=0` | `schtasks /query` |
| 兼容测试 | 未做 | **已做且复跑仍 10/10 PASS**（重启后复跑） | `test_dedup_scheduled_date.ps1` |

结论：**改造已在上轮落盘并在重启后保留**，本轮不需要重做；本轮做的是“重启后完整性复核 + 补记真实登录触发证据”。未覆盖、未回滚任何文件。

## 1. 时点

| 项 | 值 |
| --- | --- |
| 当前时间 | 2026-10-29 21:42:10 |
| 距 10-30 10:00 | 约 12 小时 18 分 |
| 模式 | **A（改造 + 等触发）** |

## 2. 四服务（重启后自动拉起）

| 服务 | 状态 | 健康检查 |
| --- | --- | --- |
| mysql | `Up 5 minutes` | `select 1` → `1` |
| Elasticsearch | `Up 5 minutes` | `http://localhost:9080` → **200** |
| Qdrant | `Up 5 minutes` | `/collections` → **200** |
| TEI embedding | `Up 5 minutes` | `/info` → **200** |

- 同机其它容器（neo4j-med/kibana/ragflow 等）亦 `Up 5 minutes`；四服务无手动拉起动作，重启后自动恢复。

## 3. 三份版本锁

| 文件 | 实测 | 期望 | 结论 |
| --- | --- | --- | --- |
| `eval/C5_VERSION_LOCK.json` | `d9964444…0e14` | `d9964444…0e14` | 一致 |
| `eval/B_VERSION_LOCK.json` | `6d1fb0cd…62d1` | `6d1fb0cd…62d1` | 一致 |
| `eval/C_VERSION_LOCK.json` | `865b0f4d…ca17` | `865b0f4d…ca17` | 一致 |

## 4. 台账与 Day2 报告

- `eval/reports/D2R2L_DAYS.json`：sha `27d46532…0f5c`，**1 条**（Day1 / 2026-10-29 / green / exit 0）；旧记录仍只有 `date` 字段（无 `scheduled_date`），兼容回退按 `date` 生效。
- `eval/reports/` **不存在** `D2R2L_DAY2_*`；最新 `daily_gate_*` 报告仍为 `17:27:39`（Day1）。
- 锁文件 `.daily_gate.lock` **不存在**（无残留）。
- 结论：重启前后**没有产生任何重复运行或重复台账**。

## 5. 主任务与 ONLOGON 任务

| 字段 | 主任务 `Text2SQL_DailyGate` | ONLOGON `Text2SQL_DailyGate_ONLOGON` |
| --- | --- | --- |
| Status | Ready | Ready |
| Schedule Type | Daily | At logon time |
| Next Run Time | **2026/10/30 10:00:00** | N/A |
| Last Run Time | 2026/10/29 17:35:12（手动 `/run`） | **2026/10/29 21:36:23（真实登录触发）** |
| Last Result | 0（同日去重） | 0（同日去重） |
| Logon Mode | Interactive only | Interactive only |

## 6. 关键新证据：ONLOGON 真实登录触发一次

- 21:36:04 开机 → 21:36:23 任务自动运行 → 21:36:28 日志“开始 … `scheduled_date=2026-10-29`；`triggered_by=scheduled`；`dry_run=False`” → 21:36:29 “已有记录（tag=D2R2L_DAY1）→ 去重 exit 0”。
- 结论：**登录触发链路已真实跑通且去重生效**（台账仍 1 条、无新报告）。此前“登录触发待验证”的口径已被本次事件验证一次；**每日 10:00 定时触发仍未验证**。

## 7. holdout 与工作区

- holdout 报告仍 7 个文件（`b5_holdout_20261028_205316`、`c4_holdout_20261028_223600`、`c5_holdout_20261029_114138` + `run_c4_holdout.log`），mtime 未变 → **零 holdout 运行**。
- 工作区：本轮只做只读自检 + `D2R2L_ONLOGON.md` 追加补记 + 新增本文件与 `RECOVER_SUMMARY.md`；未改 `app/`、`prompts/`、`conf/`、`daily_gate.py`、`run_probes_D0.py`、版本锁、C5 数据/split、holdout 文件。

## 8. 结论

**开机自检结论：通过 → 模式 A（改造 + 等触发）**

- 改造已在盘、锁与去重生效、ONLOGON 已注册并获得一次真实登录触发验证。
- 本轮**不重做改造**，只补齐“重启后完整性复核”与“真实触发补记”，并等待 2026-10-30 10:00 的定时触发（或当日登录触发）产生 Day2。
- **10-30 是否漏跑：仍未验证**（时点未到）；窗口仍 **1/3**；不挂 CI。
