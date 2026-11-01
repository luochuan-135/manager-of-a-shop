# D2R2L 3 天窗口收口（最终）

- 结论时间：**2026-10-31 10:03**（Day3 已于 09:30:32 落地）
- 窗口：`D2R2L`，**有效 3/3 天**，全部 **green**
- 口径：v2（D2R2-lite：旧口径 + `execution_error` + `answer_empty_sql` + `default_empty_sql`）
- 零 holdout（`holdout_run=false`，三组 holdout 报告 mtime 未变）

## 1. 三天结果

| 日期 | tag | verdict | exit | smoke | 探针（41 计分，repeat=2） | flaky | KNOWN_FAILS | 耗时 | 备注 |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| 2026-10-29 | `D2R2L_DAY1` | **green** | 0 | 12/12 | 41/0/0 | 0.0 | 空 | 100.45s | 旧字段（`counts` 缺失→按有效） |
| 2026-10-30 | `D2R2L_DAY2`（作废） | red | 1 | — | — | — | — | — | **环境未就绪**（Docker 未起），`invalidated=true` |
| 2026-10-30 | `D2R2L_DAY2_FIX` | **green** | 0 | 12/12 | 41/0/0 | 0.0 | 空 | 140.26s | 同日重试（`manual_backfill`） |
| 2026-10-31 | `D2R2L_DAY3` | **green** | 0 | 12/12 | 41/0/0 | 0.0 | 空 | 121.17s | ONLOGON 触发 + Docker 自愈 |

> 有效天口径：`invalidated=true` 与 `counts_toward_window=false` 均不计入窗口；Day2 的 red 被作废后由同日 `_FIX` 补记为有效天，因此**有效 3 天全 green**。

## 2. 今日（10-31）时间线（自愈首次生产验证）

```text
09:25:53  ONLOGON 触发（登录）
09:26:02  包装器开始；台账 4 条（2 条 invalidated 不计数/不去重）；原子锁获取成功
09:26:06  Docker 引擎未运行 → 尝试启动 Docker Desktop（WMI）
09:26:08  WMI 启动成功（PID=19120，已脱离任务进程树）
09:26:40  引擎就绪（38s，launcher=WMI）
09:28:30  四服务就绪（109s，第 8 次检查通过；8081 预热最慢）
09:30:31  门禁 green（121.17s，smoke 12/12，探针 41/41）
09:30:32  台账 → 3/3，`D2R2L_DAY3_20261031_093031.json` 归档
10:00:02  主任务触发 → 10:00:06 `已有记录(tag=D2R2L_DAY3) → 去重 exit 0`（未双跑、无新报告）
```

- **双跑**：未发生。主任务 10:00 走同日去重 `exit 0`；ONLOGON 09:25 唯一一次真实运行。
- **锁**：原子创建，日志 `锁已获取（原子创建）pid=13924`，结束 `锁已释放`，无残留。
- **9080 抢占**：今日未复现（`es=200`，`ragflow-server` 未运行）；四服务全程健康。

## 3. 挂 CI 条件判定（逐条）

| 条件 | 阈值 | 实测 | 结论 |
| --- | --- | --- | --- |
| 3 天全 green | 3/3 | Day1/Day2-FIX/Day3 均 green | ✅ |
| flaky 率 | ≤0.05 | 0.0（三天均为 0） | ✅ |
| forbidden flaky | =0 | 0 | ✅ |
| greeting flaky | =0 | 0 | ✅ |
| `KNOWN_FAILS` | 不扩 | 空（自 D2-3 缩到 0 后未新增） | ✅ |
| 每日单次 | 1 次/自然日 | Day1 1 次、Day2 1 次（作废）+ 补 1 次、Day3 1 次 | ✅ |
| 零 holdout | 0 | 三天 `holdout_run=false` | ✅ |

**结论：满足挂 CI 的数值条件。** 但按约定**本轮不建 workflow、不推送**，等平台确认后另开一轮落地。

## 4. 退出码契约对照（已验证）

| 契约 | 实现 | 证据 |
| --- | --- | --- |
| `0` = 绿/黄 | `daily_gate.py:295` `exit_code = 1 if status=="red" else 0` | 三次 green 均 `exit 0` |
| `1` = 红 | 同上 | 10-30 环境型 red `exit 1` |
| `2` = 脚本异常/环境失败 | 包装器 `exit 2`（环境未就绪/拉起失败/跨日缺参） | 单测 S5/C8/C13 实测 |

## 5. 仍需注意

1. **窗口已满（3/3）→ 已改为滚动窗口（2026-10-31）**：11-01 起定时任务**不再跳过**，而是继续每日运行并滚动评估最近 3 天；详见 §6。
2. Docker 自愈耗时约 **2–3 分钟**（引擎 38s + 服务 109s + 门禁 121s）；10:00 触发时若机器刚开机，结果可能 10:03 后才落地，属正常。
3. `ragflow-server` 仍是 9080 潜在抢占者（当前 Exited，不会自启）；若未来其重启策略变化，需在预检里加“停 ragflow-server”。
4. 托盘图标仍在溢出区（不影响功能）；可按 `DAY3_BATTLE_PLAN.md §6` 处理。
5. 泛化仍未验证：holdout 已消耗，3 天窗口只证明**门禁与调度稳定**，不等于模型泛化通过。

## 6. 后续：滚动窗口（2026-10-31 改造⑥）

3/3 已达成后，原逻辑“不同有效 `scheduled_date` ≥ 3 → 直接 `exit 0`”会让 **11-01 起永久静默跳过**，
门禁失去每日守护作用。改造后：

| 项 | 旧行为 | 滚动窗口（现状） |
| --- | --- | --- |
| 窗口满 3 天 | 11-01 起不再运行（`exit 0`，无报告） | **每天照跑**（同日去重仍生效），11-01 即 `tag=D2R2L_DAY4` |
| 窗口定义 | 累计不同日期数 ≥ 3 即“满” | 取**最近 3 个有效日期**（`invalidated != true` 且 `counts_toward_window != false`）为窗口 |
| 旧记录 | — | **保留不删**，仅标 `in_window=false`（第 4 条及更早） |
| 窗口评估 | 无 | 台账顶层 `rolling_window`：`days` / `verdicts` / `all_green` / `flaky_max` / `healthy` / `evaluated_at` / `rules` |
| 不健康 | 无 | 日志追加 `滚动窗口不健康（原因=…）`，**不改变当日退出码** |

- 今日真实 `-DryRun -ScheduledDate 2026-11-01 -CountsTowardWindow true` 实测：
  `-DryRun：将执行 tag=D2R2L_DAY4`；`滚动窗口：最近 3 天 [2026-10-29,2026-10-30,2026-10-31]；verdicts [green,green,green]；flaky_max=0.0；healthy=true`；`exit 0`。
- 今日 `-DryRun`（默认 10-31）仍走同日去重 `exit 0`（回归通过）。
- 真实台账 sha 两次运行前后一致（`803F8377…1703`），未生成 `DAY4` 报告。
- 缺口审计（tag 持续增长、漏跑顺延、`flaky_max` 兜底、不健康不阻断）见 `eval/schedule/CHANGELOG.md` 改造⑥末尾。

## 7. 日期制 tag（2026-10-31 晚改造）

- 上一节的 `tag=D2R2L_DAY4` 是**改造前**的 DryRun 记录；改造后默认 tag 为 **`D2R2L_<yyyyMMdd>`**（如 `D2R2L_20261101`），`-Tag` 覆盖保留，`n` 仅写台账追溯。
- 旧记录（`D2R2L_DAY1` / `DAY2` / `DAY2_FIX` / `DAY3` / `TEST_SELFHEAL`）**tag 原样保留不改**，仅新记录使用日期制。
- 11-01 首次运行后，`rolling_window` 才会写入台账（DryRun 不写）。
- 战备与检查项见 `eval/DAY4_BATTLE_PLAN.md`。

