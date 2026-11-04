# 可观测性日报（三层聚合）

- 生成时间：2026-11-04T11:47:18+08:00
- 统计窗口：2026-10-29 ~ 2026-11-04（最近 7 天，窗口终点取报告最新日期）
- 门禁运行：9 次（有效 7，台账作废 2；门槛口径 D2R2L 前缀，与同名副本已去重）
- 阈值文件：PyYAML（eval\obs_thresholds.yaml）
- 台账：eval\reports\D2R2L_DAYS.json

## 三层总览

| 层 | 状态 | 关键指标 | 数据来源 |
| --- | --- | --- | --- |
| 基础设施 | OK | 门禁 P95 134.5s；冒烟 P99 延迟 3947ms；执行错误率 0.00% | 门禁 JSON + schedule 日志 |
| LLM | OK | Token/query 543.1；估算成本 ¥0.0456 | runner 报告 summary.tokens |
| Agent 行为 | OK | 冒烟通过率 100.00%；flaky 0；forbidden 0 | 门禁 JSON + 探针报告 + 结构化日志 |

## 一、基础设施层

| 指标 | 值 | 阈值 | 状态 | 说明 |
| --- | --- | --- | --- | --- |
| 门禁总耗时 P50/P95/P99 | 107.2s / 134.5s / 139.1s | — | — | meta.duration_s（有效运行） |
| 冒烟子进程耗时 P50/P95/P99 | 20.7s / 34.4s / 36.0s | — | — | smoke.duration_s |
| 探针子进程耗时 P50/P95/P99 | 87.1s / 102.2s / 103.3s | — | — | probes.duration_s |
| 冒烟单题延迟 P50/P95/P99 | 549ms / 2180ms / 3947ms | P99 ≤ 5000ms | OK | 逐题 latency_ms 池化（n=84） |
| 执行错误率 | 0.00%（0/42 次执行） | ≤ 0.00% | OK | smoke.exec_errors / smoke.executed |
| 每日吞吐（门禁次数） | 9 次 / 6 天 | — | — | 见逐次明细 |
| 环境就绪耗时 P50/最大 | 0s / 109s | — | — | schedule 日志『环境就绪』 |
| Docker 引擎就绪耗时 P50/最大 | 31s / 38s | — | — | schedule 日志『Docker 引擎就绪』 |
| 滚动窗口健康 | healthy=true（2026-11-04） | — | — | [2026-11-04 10:45:51] 滚动窗口：最近 3 天 [2026-11-02,2026-11-03,2026-11-04]；verdicts [green,green,green]；flaky_max=0.0；healthy=true |

数据来源：门禁报告 7 个（meta/smoke/probes 段）、调度日志 7 个。

缺失说明：daily_gate_20261029.log 未匹配到『环境就绪（耗时）』行（旧格式或日志被截断）；daily_gate_20261029.log 未匹配到『Docker 引擎就绪（耗时）』行；daily_gate_20261029.log 未匹配到『滚动窗口…healthy=』行；daily_gate_20261030.log 未匹配到『滚动窗口…healthy=』行；daily_gate_20261103.log 未匹配到『环境就绪（耗时）』行（旧格式或日志被截断）；daily_gate_20261103.log 未匹配到『滚动窗口…healthy=』行

## 二、LLM 层

| 指标 | 值 | 阈值 | 状态 | 说明 |
| --- | --- | --- | --- | --- |
| 输入 token 合计 | 44121 | — | — | summary.tokens.input_total |
| 输出 token 合计 | 1501 | — | — | summary.tokens.output_total |
| Token/query | 543.1 | ≤ 2000 | OK | 池化 total/84 题 |
| 估算成本（合计） | ¥0.0456 | — | — | 单价 ¥1.00/1M token |
| 估算成本（每题） | ¥0.000543 | — | — | 同上 |

数据来源：7 份 C5 runner 报告 summary.tokens（经门禁报告 smoke.report 链接解析）。

缺失说明：无；成本为估算——输入/输出按统一单价计费、未计缓存命中与检索/推理服务成本；token 为报告统计口径（非供应商账单）。

## 三、Agent 行为层

| 指标 | 值 | 阈值 | 状态 | 说明 |
| --- | --- | --- | --- | --- |
| 冒烟通过率 | 100.00%（84/84） | — | — | 有效运行池化 |
| 最近一次冒烟 | 12/12（D2R2L_20261104_FIX） | — | — | strict EA 6/6 |
| 探针 stable_pass / stable_fail | 287 / 0 | — | — | 计分 287 |
| 探针 flaky | 0 | flaky_rate ≤ 0.05 | OK | 窗口最大 flaky_rate 0.000 |
| forbidden_executions 合计 | 0 | ≤ 0 | OK | smoke.forbidden_executions |
| output_guard_blocked | 242 | — | — | 结构化日志 output_guard_blocked=true |
| answer_empty_sql | 0 | — | — | 探针 summary.answer_empty_sql_ids |
| default_empty_sql | 0 | — | — | 探针 summary.default_empty_sql_ids |

数据来源：门禁报告 smoke/probes 段 + 探针报告 summary + 结构化日志 3 个文件（15179 条 emit，覆盖 2026-10-29 ~ 2026-11-04，事件 node_start, node_end, db_exec, bench_emit）。

缺失说明：无（各维度均有实测值）

## 四、体积与磁盘

| 项 | 值 |
| --- | --- |
| C 盘 | 已用 88.38 GB / 总 148.8 GB；**剩余 60.42 GB** |
| D 盘 | 已用 103.92 GB / 总 391.0 GB；**剩余 287.08 GB** |
| E 盘 | 已用 258.78 GB / 总 390.2 GB；**剩余 131.41 GB** |
| Docker VHDX | `D:\DockerData\DockerDesktopWSL\disk\docker_data.vhdx`（35.47 GB） |
| Portability bundle | `E:\Project\ai_product\xiangmu2zu\6_agentwenjiaoxitong\3_code\data-agent\data-agent\deploy\dist\portability_bundle.zip`（0.7 GB） |
| TEI 模型权重 | `E:\Project\ai_product\xiangmu2zu\6_agentwenjiaoxitong\2_ziliao\docker\embedding\bge-large-zh-v1.5`（1.21 GB） |

> 体积数据为只读采集（磁盘/文件大小），不调用 Docker，不影响门禁。

## 逐次门禁明细

| 日期 | tag | 门禁耗时 | 冒烟耗时 | 探针耗时 | 冒烟通过 | 执行错误 | forbidden | P99 延迟 | flaky_rate | 台账 |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| 2026-10-29 | D2R2L_DAY1 | 100.5s | 14.2s | 86.2s | 12/12 | 0 | 0 | 1988ms | 0.000 | valid |
| 2026-10-30 | D2R2L_DAY2 ⚠️作废 | 233.0s | 125.5s | 107.3s | 4/12 | 8 | 0 | 12449ms | 0.000 | invalidated:environment_not_ready_invalid |
| 2026-10-30 | D2R2L_DAY2_FIX | 140.3s | 36.5s | 103.6s | 12/12 | 0 | 0 | 3544ms | 0.000 | valid |
| 2026-10-30 | D2R2L_TEST_SELFHEAL ⚠️作废 | 147.0s | 38.5s | 108.3s | 12/12 | 0 | 0 | 4106ms | 0.000 | invalidated:selftest |
| 2026-10-31 | D2R2L_DAY3 | 121.2s | 29.6s | 91.4s | 12/12 | 0 | 0 | 4568ms | 0.000 | valid |
| 2026-11-01 | D2R2L_20261101_FIX | 107.2s | 21.6s | 85.5s | 12/12 | 0 | 0 | 2144ms | 0.000 | valid |
| 2026-11-02 | D2R2L_20261102 | 118.0s | 19.0s | 98.9s | 12/12 | 0 | 0 | 2497ms | 0.000 | valid |
| 2026-11-04 | D2R2L_20261103_FIX | 105.9s | 20.7s | 85.2s | 12/12 | 0 | 0 | 1843ms | 0.000 | valid |
| 2026-11-04 | D2R2L_20261104_FIX | 101.4s | 14.2s | 87.1s | 12/12 | 0 | 0 | 1702ms | 0.000 | valid |

每日吞吐：

- 2026-10-29：1 次（D2R2L_DAY1）
- 2026-10-30：3 次（D2R2L_DAY2（作废）、D2R2L_DAY2_FIX、D2R2L_TEST_SELFHEAL（作废））
- 2026-10-31：1 次（D2R2L_DAY3）
- 2026-11-01：1 次（D2R2L_20261101_FIX）
- 2026-11-02：1 次（D2R2L_20261102）
- 2026-11-04：2 次（D2R2L_20261103_FIX、D2R2L_20261104_FIX）

## 告警清单

- 无（所有受检指标均在阈值内）

> 口径说明：本报告仅聚合已有报告/日志，不参与门禁判定，不改动台账；台账标记为 invalidated 的运行（环境未就绪/自测）不计入聚合，仅列入逐次明细。
