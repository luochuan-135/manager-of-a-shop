# C5 正式基线（2026-12-15，N08-001 修复前）

- 入口：`eval/run_eval_C5.py`（官方 runner，默认 ES 经 `eval/es_config.py` → http://localhost:9200，75 docs）
- 模型：`deepseek-chat`
- 代码：git HEAD `aa73636cefc1d0c6877205cdd10b5f7da00f8dae`；工作区 dirty 83 项；状态 SHA256 `148354dc…`（2026-12-15 22:51:56 采样）
- 数据哈希：dataset `80f937d7…`，split `075573fd…`（与旧版本锁一致）
- 说明：旧 10-29 dev60 0.9750 是历史；本表为 2026-12-15 在当前代码/数据上重新实跑。holdout 按任务要求一次性验收，未据它调参、未重跑。

| split | n(完成/总) | EA 评估分母 | strict EA | 行为逐轮 | 执行错误轮次 | 违规执行 | 失败题 | 耗时 | Token(in/out/total) | LLM calls |
|---|---:|---:|---:|---:|---:|---:|---|---:|---|---:|
| dev60 | 60/60 | 40 | **39/40 = 0.9750** | 62/63 = 0.9841 | 0 | 0 | C5B014 | 60.99s | 46063/1957/48020 | 42 |
| holdout30 | 30/30 | 9 | **6/9 = 0.6667** | 28/33 = 0.8485 | 0 | 2 (C5B017#1, C5B045#1) | C5B005,C5B007,C5B010,C5B017,C5B045 | 19.98s | 12083/605/12688 | 11 |

- 合计耗时 80.97s；合计 tokens 58146 input / 2562 output / 60708 total；LLM calls 53。无 `llm.pricing`，不报货币金额。
- dev60 strict EA 39/40，语义 EA 0.9750；行为逐轮 62/63、Final 59/60。执行错误轮次 0（graph/validation/predicted exec 均 0）。
- holdout30 strict EA 6/9（单轮 3/6、多轮 answer 3/3），语义 EA 同值；行为逐轮 28/33、Final 26/30；执行错误 0，违规执行 2；failure cases 5。
- 报告：`eval/reports/c5_dev_20261215_225310.json/.md`、`eval/reports/c5_holdout_20261215_225354.json/.md`、`eval/reports/C5_dev报告.md`。
- 配置哈希：`config_sha256_match=False`（10-29 版本锁记录的是旧 config；dataset/split 哈希 match=True）。
- Post-holdout: 只修复报告模板中“holdout 未运行”的过时文案；未改阈值/gold/行为逻辑，未重跑 holdout。

## N08-001 后状态

- 本文件是 2026-12-15 N08-001 修复前的正式记录；修复后只对 C5B045/C5B017 做 2 题定向诊断，不重算正式指标。
- 诊断：`N08_001_diagnosis_20261215.md/.json`；targeted：`n08_001_targeted_retest_20261215_232755.json`（diagnostic only）。
- C5B045 已修成 no_data/无 SQL；C5B017 仍为 rule 路由质量限制（1 forbidden）；下一份未见 holdout 才能更新正式分数。
