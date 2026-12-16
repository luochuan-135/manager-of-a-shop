# CI 化草案：D2R2L 每日门禁（**仅契约，未写 workflow**）

> **2026-12-16 更新**：`.github/workflows/ci.yml` 已落地（PR/push 运行 `uv sync --frozen --group dev` + ruff+pytest，在 GitHub 镜像生效；Gitee 侧推送不会触发 GitHub Actions，仅 `.github/workflows/daily_gate_light.yml` 台账校验）；T03 测试 CI 已在 GitHub 镜像验证，Gitee 如需自动测试需配置镜像/Gitee Go。下文 §1–§9 保留为端到端门禁契约草案。
> 现状：窗口 **1/3**（Day2/Day3 未跑），挂 CI **暂缓**；本文仅把“未来挂 CI 时必须满足的契约”写死，防止先行落地造成误判。

## 1. 退出码契约（唯一判定口径）

| 退出码 | 语义 | CI 判定 | 是否允许合并 |
| --- | --- | --- | --- |
| `0` | 绿或黄（含同日去重 / 锁占用 / `-DryRun` 跳过；窗口不再阻断） | 通过 | **允许** |
| `1` | 红（门禁判定失败：smoke/探针/已知失败等） | 失败 | **阻断** |
| `2` | 包装器自身异常（跨日缺 `-CountsTowardWindow`、报告未生成、JSON 解析失败、路径缺失等） | 失败（环境/配置问题，需人工介入） | **阻断** |

规则：
- CI **只认包装器 `eval/schedule/run_daily_gate.ps1` 的退出码**，不额外解析报告做二次判定（避免与本地口径漂移）。
- 摘要与证据只做 artifact 留存与排障，**不改判定**。

## 2. 触发方式

| 触发 | 说明 |
| --- | --- |
| `schedule` | 每日固定时间。**建议与本地 10:00 对齐**：cron 用 **UTC**，故写 `0 2 * * *` 对应 **Asia/Shanghai 10:00**（无夏令时）。**必须在该 workflow 里注明时区假设**，避免误判 |
| `workflow_dispatch` | 手动触发（补跑 / 排障用）；**跨日补跑必须在参数里显式传 `ScheduledDate` + `CountsTowardWindow=true|false`** |
| 其他 | 不加 `push`/`pull_request` 触发：门禁依赖本地 docker 四服务，PR 频繁触发成本高 |

## 3. Artifact 清单（失败也必须上传，`if: always()`）

| 路径 | 说明 |
| --- | --- |
| `eval/reports/schedule/*.log` | 包装器日志（`daily_gate_<yyyyMMdd>.log`），含去重/锁/计数判定过程 |
| `eval/reports/D2R2L_DAY*_*.json` | 每日门禁报告（含 `D2R2L_DAY<n>_MANUAL_*`） |
| `eval/reports/D2R2L_DAYS.json` | 台账（窗口 3 天计数依据） |
| `eval/reports/D2R2L_DAY*_摘要.md` | 可读摘要（排障第一入口） |

保留期建议 ≥ 14 天。

## 4. 上线节奏（先观察，后阻断）

1. **阶段 1（建议 ≥ 1 周）**：只跑、不阻断（branch protection 里**不勾** required）。
2. 观察期内要求：连续 ≥ 3 个自然日 `exit 0`、`flaky=0`、`red=[]`、`KNOWN_FAILS` 空。
3. **阶段 2**：观察期满且窗口 3 天全绿，再另开决策把该 check 设为 **required**。
4. 未满 3 天/出现红 → **不得**改 required；红只做只读归因。

## 5. 前置条件（runner 必须满足）

| 条件 | 检查 |
| --- | --- |
| 四服务可达 | `mysql`（`127.0.0.1:13307`）、`elasticsearch`（`http://localhost:9200`）、`qdrant`（`http://localhost:6333/collections`）、`embedding`（`http://localhost:8081/info`）均返回正常 |
| docker 启动 | `docker ps` 四容器 `Up`；compose 起服务后需等待就绪（ES/MySQL 有启动窗口） |
| ES 端口 | **9200**（A08-008 已统一；旧 9080 映射仅历史记录） |
| Python 环境 | 仓库 `.venv`（`.venv\Scripts\python.exe`）与 `uv.lock` 一致 |
| 数据/锁不变 | 三份版本锁、C5 数据集/split、holdout 文件不被 CI 修改 |

## 6. 失败排查入口（按顺序）

1. `eval/reports/schedule/daily_gate_<yyyyMMdd>.log` 末尾 20 行 → 去重/窗口/锁/门禁退出码；
2. `eval/reports/D2R2L_DAY*_摘要.md` → `verdict`、`red`/`yellow`、`flaky_rate`、`KNOWN_FAILS`；
3. `eval/reports/D2R2L_DAYS.json` → 窗口是否有重复/未来日期、`counts_toward_window` 是否异常；
4. `exit 2` → 优先查参数（跨日是否漏传 `-CountsTowardWindow`）、报告是否生成、路径是否存在。

## 7. 红线

- **不跑 holdout**；不上传 holdout 结果。
- 不把“单日绿”当 3 天窗口结论；不用 CI 结果替代本地台账。
- 本文件**不含任何 yml**；平台/runner/时区确认后，另开一轮再落地 workflow 文件。

## 8. 落地准备状态（2026-10-31，未推送）

- **3 天窗口已满 3/3 且全 green、flaky=0、forbidden/greeting flaky=0、`KNOWN_FAILS` 空** → 数值条件满足（详见 `eval/D2R2L_3DAYS_FINAL.md`）。
- **退出码契约已对照实现**：`daily_gate.py:295` `exit_code = 1 if status=="red" else 0`；异常/环境失败由包装器 `exit 2`；实测 green×3→0、red×1→1、环境/参数失败→2。
- **待确认后才可以写 workflow**：
  1. CI 平台（GitHub Actions / GitLab / 自建）；
  2. runner 是否有 Docker + 四服务（本门禁是**端到端**，需要 MySQL/ES/Qdrant/TEI），若无则 CI 只能跑“报告校验”而不能跑真实门禁；
  3. 时区（本地 10:00 对应 UTC 02:00）。
- **落地顺序（确认后）**：先 `workflow_dispatch` 手动跑一次 → 再 `schedule` 每日 → 观察一周 → 最后才设 required。
- 本文件与 `D2R2L_3DAYS_FINAL.md` 均**只描述契约**，仓库内**没有任何 workflow 文件**，未推送任何内容。

## 9. 台账持久化（红线，2026-10-31 滚动窗口后新增）

`eval/reports/D2R2L_DAYS.json` 是**滚动 3 天窗口的状态源**：
窗口取台账中最近 3 个有效日期，`in_window` 与顶层 `rolling_window`（`all_green` / `flaky_max` / `healthy`）
都写在该文件；每次运行都是“读 → 追加一条 → 重算窗口 → 写回”。

**CI 必须在 run 之间持久化 `D2R2L_DAYS.json`（artifact / cache / 仓库提交，三选一）**，否则：
- 每次 run 拿到空台账 → 窗口退化为“当天”，3 天滚动评估名存实亡；
- `invalidated` / `counts_toward_window` / `in_window` 历史全部丢失 → 健康判定失真、可能把已作废的 red 重新计入。

| 方案 | 做法 | 代价 / 注意 |
| --- | --- | --- |
| artifact（推荐起步） | 每 run `if: always()` 上传台账+报告；下一 run 先下载再执行 | 跨 run 下载需 API/权限，保留期必须 ≥ 窗口长度 |
| cache | 固定 key + 日期后缀缓存 `eval/reports` | 缓存可能被淘汰/不保证命中，需人工兜底 |
| 仓库提交 | run 结束 bot 提交台账与报告 | 需 bot 权限；提交噪声、并发冲突，必须串行（配合原子锁） |

红线：
- **不得**让 CI 用临时空台账跑完真实门禁后写回“只有当天一条”的台账（等于每天重置窗口）；
- 台账与报告**必须成对持久化**：`rolling_window.flaky_max` 依赖报告可读，报告丢了 → `healthy=false`；
- 台账损坏 / JSON 解析失败 → 包装器 `exit 2`，**不得**“自动重建台账”掩盖历史。
- 持久化只搬运文件，**不得**由 CI 改写 `verdict` / `counts_toward_window` / `invalidated` 的语义。

## 10. 轻量 CI（已写未推送，2026-10-31）

> （历史记录，2026-12-16 状态见文首更新：`.github/workflows/ci.yml` 已落地并被推送到 GitHub 镜像）
> 前文 §1~§9 描述的是**端到端门禁**（需四服务）的契约，仓库内**仍无端到端 yml**。
> 本节记录的是另一条**只读轻量校验**：它已落盘但**未提交、未推送、未触发**，与端到端门禁互不替代。

| 项 | 内容 |
| --- | --- |
| workflow | `.github/workflows/daily_gate_light.yml`（`name: daily-gate-light`） |
| 触发 | `schedule`：`cron '10 2 * * *'`（UTC 02:10 = **Asia/Shanghai 10:10**，无夏令时）；另有 `workflow_dispatch` |
| 运行环境 | `runs-on: ubuntu-latest`，`actions/setup-python@v5`（3.11），`permissions: contents: read` |
| 步骤 | checkout → setup-python → `python eval/ci_check_reports.py` |
| 校验器 | `eval/ci_check_reports.py`（仅标准库；`--ledger` 默认 `eval/reports/D2R2L_DAYS.json`，`--reports-dir` 默认 `eval/reports`） |
| 依赖 | **只读仓库里已提交的台账/报告**；不含 docker/compose/端口/agent 启动 |
| 不做什么 | 不跑 smoke/探针、不跑 holdout、不连四服务、不写台账 |

### 10.1 退出码（只有 0/1）

| 退出码 | 条件 |
| --- | --- |
| `1` | 台账缺失（打印 `台账缺失：<path>`）／台账 JSON 非法／台账无有效记录／最新有效记录 `verdict == "red"`／顶层 `rolling_window.healthy == false` |
| `0` | 其余（含 `rolling_window` 缺失：打印 `rolling_window 缺失（首次运行后出现）`，**不判红**） |

“有效记录”= `invalidated != true` 且 `counts_toward_window != false`，按 `scheduled_date`（缺失回退 `date`）降序取最新 1 条。
`known_fails` 只从该条记录指向的报告读取并**展示**（`known_fails：空/非空`），不参与判定。

### 10.2 与端到端门禁的差异

| 维度 | 轻量校验（本节） | 端到端门禁（§1~§9） |
| --- | --- | --- |
| 结论含义 | “提交的台账没红、窗口健康” | “今天这条链路真的跑绿了” |
| 依赖 | Python 3.11 | Docker + 四服务 + 1.3GB 模型卷 |
| 退出码 | 0/1 | 0/1/2（`2` = 包装器异常） |
| 台账持久化 | 不需要（只读） | 必须（见 §9） |
| 触发时机 | 每天 10:10 | 本地 10:00（`schtasks`） |

因此：**轻量绿 ≠ 门禁绿**；它挡的是“红台账被静默合入”，挡不住“今天没跑”。

### 10.3 依赖台账提交

轻量 CI 不产出数据，价值完全取决于 **`eval/reports/D2R2L_DAYS.json` 与对应报告是否每日提交**：

- 台账未提交 → CI 读到旧台账，结论滞后（甚至长期绿）；
- 台账缺失 → 直接 `exit 1`（这是有意的：宁可失败也不要“无状态通过”）；
- 报告未提交 → `known_fails` 显示“无法判定”，但仍按台账 verdict/窗口判定（不因此判红）。

建议：本地门禁跑完即提交台账 + 当日报告 + 摘要（与 §9 的“仓库提交”一致）。

### 10.4 如何临时禁用

1. GitHub 仓库 **Actions → daily-gate-light → “···” → “Disable workflow”**（推荐，无需改代码）；
2. 或临时把 `on.schedule` 块注释掉，只留 `workflow_dispatch`（改完需提交）；
3. 或临时加 `if: false` 到 job；
4. **不要**为了让它变绿去改台账（`verdict`/`invalidated`/`counts_toward_window` 一律不许手改来掩盖红）。

### 10.5 本轮状态

- 文件已写、**未 `git commit`、未 `git push`、未触发 CI**；
- 真实台账实测：`有效记录 3 条`、最新 `D2R2L_DAY3 / green`、`rolling_window 缺失（首次运行后出现）`、`known_fails：空` → `exit 0`；
- 负例实测：red 最新记录 / `healthy=false` / 台账缺失 / 非法 JSON 均 `exit 1`；全绿 → `exit 0`；
- 自托管 Runner 规划见 `eval/CI_SELF_HOSTED_RUNNER.md`（本轮**未安装 Runner、未写端到端 yml**）。
