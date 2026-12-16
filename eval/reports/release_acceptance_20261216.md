# 发布前门禁对齐与下一阶段指标治理 · 最终验收记录（2026-12-16）

- 项目：`e:\Project\ai_product\projects\08-data-agent`（掌柜问数 / 08-data-agent）
- 分支：`master`；代码/证据基线提交：`5f90b16`（本验收记录为后续 docs-only 提交）
- 远端：Gitee `origin` 已 fast-forward 推送至 `5f90b16`；GitHub 镜像 `luochuan-135/manager-of-a-shop` 已同步至 `5f90b16`
- GitHub Actions CI：`ci` 成功（commit `5f90b16`）— https://github.com/luochuan-135/manager-of-a-shop/actions/runs/49748166181
- 说明：Gitee 推送不触发 GitHub Actions（仅 `.github/workflows/daily_gate_light.yml` 台账校验）；CI 的 pytest+ruff 在 GitHub 镜像执行。

## 1. 任务完成/待办总览

| 任务 | 状态 | 关键结论 | 证据 |
| --- | --- | --- | --- |
| Task 1 推送前门禁/T01/锁修正/文档对齐 | 完成 | T01 扫描 0 命中；临时 deploy key 已核查/清理；旧 holdout 锁修正为 2 次全量 + 1 次定向复测、`consumed_legacy`；L16 人工复核待办落盘 `pending_human_review`；Gitee fast-forward + GitHub CI 验证 | `eval/reports/prepush_gate_20261216.json`、`eval/C5_VERSION_LOCK.json`、`eval/crawlers/evidence/external_metric_evidence/HUMAN_REVIEW_TODO.md`、`README.md`、`docs/INTERVIEW_GUIDE.md`、`eval/CI_DAILY_GATE.md`；commit `8c393fc` |
| Task 2 T12 语义上下文默认注入 | 完成 | 默认开启、ablation 可关；C5 dev60 on/off 均 strict EA 0.975 / 行为 62/63；tokens mean 841.3 vs 800.0（+5.17%）、latency mean 919.9 vs 884.8ms；配对 EA 翻转 0；保留默认 ON | `eval/reports/t12_semantic_on_20261216_145243.{json,md}`、`t12_semantic_off_20261216_145343.{json,md}`、`t12_semantic_ablation_20261216.json`；commit `634cac0` |
| Task 3 T13 冲突种子 clarify + 台账 + dev 污染门禁 | 完成 | L16 `conflicts.json` 3 条接入 clarify；治理台账/DB/Qdrant/ES 增加 `external_evidence_status`（aligned 5/conflict 1/blocked 6）；dev 冲突集 8 题 L14 污染 0 命中、行为 8/8、clarify 6/6、over 0；C5 dev60 回归 0.975/62/63 | `conf/metric_conflicts.json`、`eval/dataset/conflict_clarify_dev.jsonl`、`eval/reports/conflict_clarify_dev_20261216.{json,md}`、`t13_regression_20261216_150032.{json,md}`；commit `f4cb0c6` |
| Task 4 T14 统计与版本元数据 | 完成 | Wilson 95% CI（n/k/rate/CI）写入 JSON/MD；去除 `other` 兜底，细分 `default_caliber/time_range/limit_scope/row_count/ordering/value_mismatch/sql_semantics`；meta 记录 `code_hash`/`config_hash`/`crawler_manifest_sha256`；单测通过 | `eval/stats_util.py`、`eval/version_meta.py`、`eval/run_eval_C5.py`、`eval/test_eval_stats.py`、`eval/reports/t14_smoke_20261216_150929.{json,md}`；commit `a81f842` |
| Task 5 T24 新 holdout 设计与一次性冻结/运行 | 完成（5.3 已一次性消费） | 目标 Wilson 全宽 ≤20pp（p=0.5,z=1.959964）→ 最小 EA 分母 93；设计 EA 分母 108（W=18.53pp）；新 v2 holdout 152 题与旧 C5/MT dev/conflict dev/dev50/C120 无重叠且 L14 0 命中；2026-12-16 15:46:37–15:50:04 仅运行一次，结果见 §2；旧 holdout 保持 `consumed_legacy` 且旧文件未改 | `eval/C5_HOLDOUT_PROTOCOL.md` §9、`eval/dataset/nl2sql_C5v2.jsonl`（sha256 `ad13c3b2…111da`）、`eval/split_C5v2_holdout.json`（sha256 `beaf10cc…94941`）、`eval/C5_V2_VERSION_LOCK.json`（`run.status=consumed, runs_total=1`）、`eval/reports/c5v2_holdout_contamination.json`、`eval/reports/c5v2_holdout_20261216_155004.{json,md}`；commits `8949e79`、`97360e6`、`5f90b16` |
| Task 6 T16–T18 可观测性/就绪/Prompt A/B | 完成 | `/metrics` 输出节点 P50/P95、LLM calls/query、tokens/query、guard_block_rate、forbidden_execution_count；结构化日志含 trace/step/duration/span/parent/llm_usage，OTel 仅可选不硬依赖；`/readyz` 实时探测（2s 超时 + 2s 短缓存，失败 503）；Prompt 仅新增 3 个合成示例组件做 dev60 A/B，未采纳（默认 `skip_prompt_examples=true` 回到 baseline） | `app/agent/metrics_registry.py`、`app/agent/observability.py`、`app/agent/otel_optional.py`、`app/core/readiness.py`、`prompts/generate_sql.prompt`、`eval/test_observability_readiness_prompt.py`、`eval/reports/t18_baseline_20261216_153906.{json,md}`、`t18_examples_20261216_154009.{json,md}`、`t18_prompt_examples_ab_20261216.{json,md}`；commits `b37569e`、`a0d1e6b` |
| Task 7 全量回归、CI 与验收 | 完成 | 全量离线测试 `370 passed, 53 subtests passed`；`ruff check app main.py` 通过；MT dev 32/32 行为与严格 EA；C5 dev60 默认 strict EA 0.9750 / 行为 62/63 / 0 执行错误 / 0 违规；L13–L16 证据门禁通过；旧 C5/DW/冻结文件未改；GitHub Actions CI 成功 | `eval/reports/t7_final_mt_dev_20261216_154409.{json,md}`、`t7_final_c5_dev_20261216_154536.{json,md}`、`eval/reports/C5_dev报告.md`；commit `aac819c`、`97360e6`、`5f90b16` |

## 2. C5 v2 新未见 holdout 一次性结果（只读，未用于调参）

- 一次性运行命令（与协议 §9.4 一致）：
  `.venv\Scripts\python.exe eval\run_eval_C5.py --split C5_v2_holdout --dataset eval/dataset/nl2sql_C5v2.jsonl --split-file eval/split_C5v2_holdout.json --version-lock eval/C5_V2_VERSION_LOCK.json --allow-holdout --tag c5v2_holdout --es-url http://localhost:9200`
- 报告：`eval/reports/c5v2_holdout_20261216_155004.json` / `.md`（sha256 按 LF 规范化记录于 `eval/C5_V2_VERSION_LOCK.json`）；运行期 `c5_lock` 三项哈希匹配均为 `true`。
- 总体：152 题全部完成；EA 分母 n=108；strict EA **88/108 = 0.8148**（Wilson 95% CI [0.7312, 0.8768]，全宽 14.56pp）；语义 EA 同值；行为逐轮 **141/164 = 0.8598**（95% CI [0.7983, 0.9047]）；Final/题 132/152 = 0.8684。
- 分项：default 8/16 = 0.5000（行为 16/16、假设非空 16/16）；clarify 18/18；no_data 18/18；non_sql 16/16（误拦截 0）；多轮 Turn1 9/12、Final 11/12、全轮 8/12。
- 失败分类（按题）：success 129；ordering 8；default_caliber 8；time_range 3；row_count 3；output_column 1。执行错误 0；违规执行 0；graph/validation/exec 错误均为 0。
- 成本/延迟：Token/query 1138.1；延迟 mean 1340.3ms / P50 1454.8ms / P95 3279.7ms / P99 5498.2ms。
- 约束：仅运行 1 次；未据结果修改 prompt/阈值/召回/路由/守卫/代码；未复跑；未再用旧 holdout30 出新分；旧 holdout30 保持 `consumed_legacy`；旧数据集/split/holdout 文件未修改。

## 3. Prompt 示例组件 A/B（Task 6.3 结论：不采纳）

- 同 commit `b37569e`、同 `conf/app_config.yaml` sha256（`6e2d394b…`），仅运行时 ablation `skip_prompt_examples` 开关不同；仅 C5 dev60，未跑 holdout。
- baseline（无示例）：strict EA 0.9750，行为逐轮 62/63=0.9841，Token/query 842.1，延迟 mean 842.9ms / P95 2124.7ms。
- examples（3 个合成示例）：strict EA 0.9500，行为逐轮 61/63=0.9683，Token/query 1100.3（+30.65%），延迟 mean 849.1ms / P95 2040.3ms。
- 配对翻转：EA 回退 1 题（`Q041`：时间条件由 2025 改为 2026 → `time_range`），改善 0 题；逐题 Token 配对均值 +258.1。
- 结论：**不采纳**；`app/config/app_config.py` / `conf/app_config.yaml` / `deploy/app_config.container.yaml` 默认 `skip_prompt_examples=true`（回到 baseline），prompt 中示例组件保留供显式开启复现。

## 4. 全量校验与冻结资产确认

- 离线测试：`uv run --frozen pytest eval -q` → `370 passed, 53 subtests passed`；`uv run --frozen ruff check app main.py` → `All checks passed!`
- MT dev：16 题 / 32 轮，行为 32/32、strict EA 32/32（`t7_final_mt_dev_20261216_154409`）。
- C5 dev60 默认：strict EA 40 轮 0.9750，行为 62/63=0.9841，default 7/8，clarify/no_data/non_sql 全通过，执行错误 0 / 违规 0（`t7_final_c5_dev_20261216_154536`）。
- L13–L16 证据门禁：`validate_evidence.py` → `ok=True contract_ok=True contamination_hits=0 manifest_errors=0`，baseline_diff 全 0；`replay_region_reference.py --compare-file` → `replay_ok=true` 且 `file_sha256_match=True`（367 条）。
- 冻结资产对比（相对起始 `3c95e5a`）：`eval/dataset/nl2sql_C5.jsonl`、`eval/split_C5_dev_holdout.json`、`infra/docker/mysql/dw.sql`、两次旧 holdout 报告均无 diff；旧锁 `c5_holdout_runs_total=2` / `targeted=1` / `consumed_legacy` 保持；T11 既有 6 语义字段与 12 指标定义仅按任务显式新增 `external_evidence_status` 字段。
- 临时 GitHub deploy key 已在每次同步后删除；未输出任何私钥/token。

## 5. 未关闭项与责任人

| 项 | 状态 | 责任人 | 说明/证据 |
| --- | --- | --- | --- |
| L16 外部指标证据人工复核 | `pending_human_review`（未伪造签字） | 数据产品组 / 财务口径负责人 | `eval/crawlers/evidence/external_metric_evidence/HUMAN_REVIEW_TODO.md`：12 项（aligned 5 / conflict 1 / blocked 6）、3 条冲突（CONFLICT-001 high / 002 medium / 003 low），复核动作与签收栏待人工完成 |
| 旧 C5 holdout30 | `consumed_legacy`，不再出正式新分 | 数据产品组 | `eval/C5_VERSION_LOCK.json`；旧文件保持只读 |
| C5 v2 holdout | `consumed`（一次性已运行，禁止复跑/调参） | 数据产品组 | `eval/C5_V2_VERSION_LOCK.json`；结果只读归因 |
| 后续模型/口径优化 | 非本 Spec 范围 | 数据产品组 / 算法 | 如需新分数，须另行冻结新版本未见 holdout，不得复用本次结果调参 |

**结论**：本 Spec `reconcile-release-gates-and-next-phase` 的 Task 1–7 均已完成并落盘证据；唯一保留项为 L16 人工复核（`pending_human_review`，已明确责任人，不属于代码/评测门禁未完成）。
