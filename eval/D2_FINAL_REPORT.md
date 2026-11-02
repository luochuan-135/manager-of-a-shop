# D2 竣工报告（滚动窗口 + 日期制 tag + 环境自愈 + 每日门禁）

> 完成时间：2026-11-02 08:31。口径：`v2`（旧口径 + `execution_error` + `answer_empty_sql` + `default_empty_sql`）。零 holdout 运行。

## 1. 今日自动运行（2026-11-02 08:27）

| 项 | 实测 |
| --- | --- |
| 触发 | 开机后主任务 `StartWhenAvailable` 补跑（`triggered_by=scheduled`） |
| 引擎 | `Docker 引擎未运行 → WMI 拉起` → **16s** 就绪（`launcher=WMI`） |
| 四服务 | **107s**（第 8 次检查通过；ES 重启后加载索引） |
| 门禁总耗时 | **117.96s** |
| verdict / exit | **green / 0**（`red=[]`、`yellow=[]`） |
| 报告 | `D2R2L_20261102_20261102_083151.json`（sha `6E0FCDF0…AD2B`） |
| holdout | `false` |

**smoke（C5_dev 固定 12 条）**：通过 **12/12**、执行错误 **0**、违规 **0**、严格 EA **6/6**、18.97s。
**探针（43 条 / 计分 41，`--repeat 2`）**：stable_pass **41 / 0 / 0**，stable_pass_rate **1.0**，flaky_rate **0.0**；`answer_empty_sql=0`、`default_empty_sql=0`；98.88s。

> 说明：提示词里的“EA 1.0000、行为 1.0000、P99 2497.4ms”是 **smoke 12 条子集**的成绩；dev60 冻结基线仍是严格 EA **0.9750**、行为 **62/63（0.9841）**，两者不要混用。

## 2. 滚动窗口（首次自然滑动）

```json
{"size":3,
 "days":["2026-10-31","2026-11-01","2026-11-02"],
 "verdicts":["green","green","green"],
 "all_green":true,"flaky_max":0,"healthy":true,
 "critical_flaky_zero":true,
 "evaluated_at":"2026-11-02T08:31:52+08:00"}
```

| 记录 | verdict | in_window |
| --- | --- | --- |
| `D2R2L_DAY1` 10-29 | green | **false**（已滑出） |
| `D2R2L_DAY2` 10-30 | red（invalidated） | false |
| `D2R2L_DAY2_FIX` 10-30 | green | **false**（已滑出） |
| `TEST_SELFHEAL` | green（invalidated） | false |
| `D2R2L_DAY3` 10-31 | green | **true** |
| `D2R2L_20261101_FIX` 11-01 | green | **true** |
| `D2R2L_20261102` 11-02 | green | **true** |

日期制 tag 生效（`D2R2L_20261102`），旧 tag 原样保留。

## 3. D2 阶段主线回顾

| 批次 | 关键交付 | 结果 |
| --- | --- | --- |
| D2-1 执行链路收口 | 守卫下沉 `execute_sql` 唯一入口、混合文本位置感知、answer-空 SQL 口径、一次自愈重生成 | dev EA 0.9500→**0.9750**、执行错误 1→**0** |
| D2-2 可观测性三层 | `observability.py` 单行 JSON（`trace_id/step_id/tool_name/error_code/behavior/output_guard_blocked`）+ `d2_metrics_report.py` | dev 逐题 diff **0**，埋点开销 0.072ms/条 |
| D2-3 schema 幻觉 | `add_context` 星型核心补齐 | `KNOWN_FAILS` 3→**0**、探针 38→**41** |
| D2-4 每日门禁 | `daily_gate.py` + 五套探针 + 3 天窗口 | 10-31 green / 11-01 green（补跑）/ 11-02 green（自动+自愈） |
| 调度加固 | 日期 tag、滚动窗口、原子锁 30m、跨日必传、`invalidated` 语义、WMI 脱离、引擎异常恢复、`finally` 终态日志 | 单测 **33/33** |
| 环境调优 | ES 堆 2GB、WSL 20GB + `autoMemoryReclaim`、停 6 个非必需容器 | ES 7.25→2.51GB、vmmem 14.95→8.41GB、宿主 6.79→13.75GB |

## 4. 已知问题（非阻断）

1. 摘要渲染瑕疵：`窗口进度：5/3 天`（应为“有效日期 5 个，窗口 3 天”）、`KNOWN_FAILS 登记条数：1`（门禁 JSON 实为 0）。属**文案 bug**，不改判定。
2. 轻量 CI 已入库但**无远端**，云端 Actions 不会触发；本地 `ci_check_reports.py` 可跑（exit 0）。
3. 11-01 是同日补跑（`manual_backfill`）；11-02 才是“开机自愈 + 自动触发”的完整实战。
4. `ragflow-es-01` 若被手动启动可能抢 9080；预检脚本与故障树已覆盖。

## 5. 结论

D2 四小批全部完成，滚动窗口连续 3 天全绿且 `healthy=true`，日期制 tag 与自愈链路在真实场景跑通。**可以进入 D3**（容器化部署 + 可观测性收口），计划见 `eval/D3_PLAN.md`。
