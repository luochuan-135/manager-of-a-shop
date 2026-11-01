# D2-4 补跑（Day2/Day3）开工自检

- 自检时间：**2026-10-29 17:03（Asia/Shanghai，星期四）**
- 代码目录：`E:\Project\ai_product\xiangmu2zu\6_agentwenjiaoxitong\3_code\data-agent\data-agent`
- 性质：只读自检；未修改 `app/`、`prompts/`、`conf/`、`eval/daily_gate.py`、探针、版本锁、C5 数据集/split、holdout 报告

## 1. 四服务健康

| 服务 | 证据 | 结论 |
| --- | --- | --- |
| mysql | 容器 `mysql` Up 6 hours，`0.0.0.0:3307->3306/tcp`；`select 1` 返回 `1` | 通过 |
| Elasticsearch | 容器 `elasticsearch` Up 6 hours，`0.0.0.0:9080->9200/tcp`；`curl http://localhost:9080` 返回集群 JSON | 通过 |
| Qdrant | 容器 `qdrant` Up 6 hours，`6333-6334`；`/collections` 返回 `data_agent_column`、`data_agent_metric`，`status=ok` | 通过 |
| TEI embedding | 容器 `embedding` Up 6 hours，`8081->80`；`/info` 返回 `bge-large-zh-v1.5`、`version 1.8.3` | 通过 |

## 2. 三份版本锁

| 文件 | 实测 sha256 | 期望 | 结论 |
| --- | --- | --- | --- |
| `eval/C5_VERSION_LOCK.json` | `d9964444…0e14` | `d9964444…0e14` | 一致 |
| `eval/B_VERSION_LOCK.json` | `6d1fb0cd…62d1` | `6d1fb0cd…62d1` | 一致 |
| `eval/C_VERSION_LOCK.json` | `865b0f4d…ca17` | `865b0f4d…ca17` | 一致 |

## 3. D2 产物只读证据（mtime + sha256）

| 文件 | mtime | sha256（前 8 + 后 4） |
| --- | --- | --- |
| `eval/D2_SUMMARY.md` | 2026-10-29 16:57 | `7b819f42…5f8b` |
| `eval/D2_DAILY_GATE_3DAYS.md` | 2026-10-29 16:51 | `897c9547…892b` |
| `eval/reports/D2_DAY1_20261029_165024.json` | 2026-10-29 16:50 | `d5cfe676…b669` |
| `eval/daily_gate.py` | 2026-10-29 16:27 | `aa43c7b3…c79b` |
| `eval/D2_SMOKE_FREEZE.json` | 2026-10-29 16:51 | `d4c3cab6…c07f` |

## 4. holdout 运行次数

- `eval/reports/` 下 holdout 报告恰为三组 6 个文件 + 1 份日志：
  - `b5_holdout_20261028_205316.json/.md`（10-28 20:53）
  - `c4_holdout_20261028_223600.json/.md`（10-28 22:36）、`run_c4_holdout.log`（同时间）
  - `c5_holdout_20261029_114138.json/.md`（10-29 11:41）
- 自 D2 收口（16:57）后无任何新增 `*holdout*` 文件；三组报告 mtime 未被改写。
- 结论：**零 holdout 运行**。

## 5. 当前自然日检查（本轮关键门禁）

| 项 | 值 |
| --- | --- |
| 系统当前日期 | **2026-10-29（星期四）** |
| Day1 运行日期 | **2026-10-29**（报告 `D2_DAY1_20261029_165024.json`，16:50:24） |
| 是否为新自然日 | **否（同日）** |
| 结论 | **不得跑 Day2**，本轮输出“等待新自然日”并停止 |

- 规则依据：`eval/D2_PROTOCOL.md` §7、`eval/D2_DAILY_GATE_3DAYS.md` §3 约束 1–3——“每份报告必须来自各自自然日；同日补跑不计数；未跑满 3 个自然日不得判 D2-4 通过”。
- 因此本轮**未执行** `daily_gate.py --tag D2_DAY2`，也未生成任何 `D2_DAY2_*` / `D2_DAY3_*` 报告。

## 6. 工作区状态

- 非 git 仓库，以 mtime 清单为准：`app/`、`prompts/`、`conf/` 最近修改时间均落在 D2-1/2/3（15:2x–16:4x），D2-5 收口（16:5x）后无业务代码改动；`eval/` 最近修改为 `D2_SUMMARY.md`(16:57)、`D2_SMOKE_FREEZE.json`(16:51)、台账(16:51)。
- 未发现未知改动；本轮未覆盖、未回滚任何文件。

## 7. D2R 是否已部分执行

- `eval/D2R*` 目录下无文件；`eval/reports/` 无 `D2_DAY2_*` / `D2_DAY3_*`。
- 结论：零残留，本轮为首次触发（同日被门禁拒绝）。

## 8. 结论

**D2R 第 0 步结论：等待新自然日（通过自检，但不满足跑 Day2 的日期条件）**

- 阻断项：**当前日期与 Day1 同日（2026-10-29）**，不得跑 Day2。
- 下一步（需在新自然日触发）：
  1. **≥ 2026-10-30** 触发 → 跑 Day2：`daily_gate.py --tag D2_DAY2`，报告复制为 `eval/reports/D2_DAY2_<ts>.json` + `D2_DAY2_摘要.md`，更新台账 Day2 行；
  2. **Day2 之后的下一个自然日（≥ 2026-10-31）** 触发 → 跑 Day3，同上；
  3. 3 天齐备后才做 `D2_DAILY_GATE_3DAYS_SUMMARY.md` 与 D3 启动评估（`D3_START_ASSESSMENT.md`、只读准备、`D2R2_DECISION.md`）。
- 本轮**未启动**：D2R2 代码改动、D3 部署、CI 挂载、C6 实现。
