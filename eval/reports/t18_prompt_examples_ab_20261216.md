# T18 Prompt「示例」组件 A/B 结论（C5 dev60）

- 实验：仅修改 `prompts/generate_sql.prompt` 的【示例】组件（3 个合成示例，不取自 dev/holdout）；
  baseline 通过 `--prompt-examples baseline` 去除示例组件，examples 为包含示例组件；
  两臂同 commit `b37569e`、同 `conf/app_config.yaml` sha256，仅运行时 ablation 开关不同。
- 未运行 C5 holdout / C5v2 holdout。
- 结论：**不采纳（reject_examples）** — examples 臂 strict EA 由 0.9750 降至 0.9500（-2.5pp，出现 1 个 EA 回退），行为符合率由 0.9841 降至 0.9683，Token/query 由 842.1 升至 1100.3（+30.7%），延迟均值基本持平（+6.2ms）；无 EA/行为收益，确认不采纳，默认关闭示例组件（skip_prompt_examples=true）。

## 两臂指标

| 指标 | baseline | examples | 差值 (examples - baseline) |
| --- | --- | --- | --- |
| 严格 EA (n=40) | 0.9750 | 0.9500 | -0.0250 |
| 行为符合率（逐轮） | 0.9841 (62/63) | 0.9683 (61/63) | -0.0158 |
| 行为符合率（Final/题） | 0.9833 (59/60) | 0.9667 (58/60) | -0.0166 |
| Token/query | 842.1 | 1100.3 | +258.1 (+30.65%) |
| LLM calls/query | 0.70 | 0.68 | -0.02 |
| 延迟 mean (ms) | 842.9 | 849.1 | +6.2 |
| 延迟 P95 (ms) | 2124.7 | 2040.3 | -84.4 |
| 执行错误轮次 | 0 | 0 | - |
| 违规执行 | 0 | 0 | - |

## 配对翻转（逐题/逐轮）

- 严格 EA（n=40）：回退 1 题，改善 0 题。
  - 回退：`Q041` 1 月 10 日至 1 月 20 日之间的订单明细：订单号、下单日期和金额。；failure_type=time_range，原因：时间条件不一致：pred=['2026-01-10', '2026-01-20'], gold=['2025-01-10', '2025-01-20']
- 行为符合（Final/题）：回退 1 题，改善 0 题。
  - 回退：`Q041` 1 月 10 日至 1 月 20 日之间的订单明细：订单号、下单日期和金额。；failure_type=time_range，原因：时间条件不一致：pred=['2026-01-10', '2026-01-20'], gold=['2025-01-10', '2025-01-20']
- 逐题 Token 配对差值均值：+258.1 tokens/题（examples - baseline）
- 逐题延迟配对差值均值：+6.2 ms/题（examples - baseline）

## 证据与配置

- baseline 报告：`eval/reports/t18_baseline_20261216_153906.json`
- examples 报告：`eval/reports/t18_examples_20261216_154009.json`
- code_hash 一致：True（`5dd28d543164a32183694fb229a5744c84eb1a8296be9b0e30c8bd250d7d505f`）
- config 文件 sha256 一致：True（`6e2d394b3dd5e3d1b8e5d1bf567ef1ce401609b809f7a6fde1e9ed4e212ec1e2`）
- baseline effective ablation：`{"skip_metric_recall": true, "skip_filter_metric": true, "skip_keyword_extend": true, "skip_filter_table": true, "skip_value_recall": false, "skip_semantic_metric_context": false, "skip_prompt_examples": true}`
- examples effective ablation：`{"skip_metric_recall": true, "skip_filter_metric": true, "skip_keyword_extend": true, "skip_filter_table": true, "skip_value_recall": false, "skip_semantic_metric_context": false, "skip_prompt_examples": false}`
- 默认配置：`skip_prompt_examples=true`（未采纳，默认回到 baseline；示例组件保留在 prompt 中，需显式置 false 才启用）。
