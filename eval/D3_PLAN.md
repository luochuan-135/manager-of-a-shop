# D3 阶段计划（容器化收口 + 可观测性聚合 + 可选自托管 Runner）

> **D3 已启动（2026-11-02 15:2x）**。
> **云端 CI 暂缓**：Gitee Go 两次构建（#1 1m17s、#2 4s）均失败，节点详情为 `agents not available, message: 未知错误！` / `主机状态：暂无数据`——平台未分配执行主机（免费额度/主机组限制），非 YAML 或脚本问题。`.github/workflows` 与 `.workflow` 保留作为工程规范展示；轻量校验退回本地 `eval/ci_check_reports.py`（exit 0）。
> 本地 `schtasks` 两个任务继续保留（唯一真实端到端入口）。
> 状态：D3-1/D3-2 已验收；D3-3（Runner）暂缓；D3-4 文档与验收记录已补齐（`eval/D3_ACCEPTANCE.md`）。

## D3-1 可观测性聚合（第一小批）

**目标**：把已埋点的三层指标从“可查”升级为“可视化报告 + 阈值”。

- 新增 `eval/generate_obs_report.py`：
  - 输入：`eval/reports/*.json`、`logs/*.log`（结构化 JSON 行）。
  - 输出：`eval/reports/OBS_<date>.md` + `OBS_<date>.json`。
  - 三层：基础设施（P50/P95/P99、错误率、吞吐）、LLM（in/out token、每会话成本、TTFT、Provider 错误率）、Agent 行为（步数分布、工具成功率、结束原因分布、任务成功率、`forbidden_execution_attempts`、`output_guard_blocked`、`answer_empty_sql`、`default_empty_sql`）。
- 阈值文件 `eval/obs_thresholds.yaml`：P99 ≤ 5000ms、执行错误 0、违规执行 0、flaky ≤ 0.05；超阈只告警不改门禁。
- 门禁：报告可生成、字段齐全、不改变 `daily_gate` 结果、不新增外部依赖（标准库为准）。

## D3-2 容器化收口（第二小批）

**状态：已验收（2026-11-04 10:45）**

**目标**：`docker compose up -d` 一键起“应用 + 四服务”，启动自检 fail-fast。

- 新增 `deploy/docker-compose.app.yaml`（或在现有 `2_ziliao/docker` 增补）：
  - `api`（FastAPI/`app` 服务）、`web`（前端，若有）；
  - 复用现网四服务（mysql/ES/Qdrant/TEI），通过 `depends_on` + `healthcheck`；
  - 环境变量分离 `.env.example`（DB/ES/Qdrant/TEI 地址、模型路径、embedding 维度）；
  - 端口：13307/9080/6333/8081 不变，API 预留 8000。
- 启动自检：`app` 容器入口做 `check deps → fail-fast`（连不上 MySQL/ES/TEI 直接退出非 0）。
- 门禁：`docker compose config` 通过；冷启动 ≤ 5 分钟；容器健康检查全绿；`daily_gate.py` 在容器内可跑（或明确“仅宿主跑”）。

**实测记录**

| 项 | 结果 |
|---|---|
| `compose config` | exit 0 |
| 镜像 | `data-agent/api:0.1.0`，721 MB；增量构建 30.5s（基础镜像层已缓存） |
| 容器状态 | `dataagent-api` Up / **healthy**，`0.0.0.0:8000->8000` |
| 启动自检 | 日志 `startup dependency check passed (mysql_dw/mysql_meta/es/qdrant/tei)` |
| fail-fast | `docker stop elasticsearch` + 重启 api → `CRITICAL 依赖不可用: elasticsearch` → `RuntimeError: dependency not ready: elasticsearch` → `Application startup failed. Exiting.`；恢复 ES 后 10s 回到 healthy |
| 接口冒烟 | 真实 Key 复测：SSE 9 个 stage 全通；末片 `{"result": [{"销售额": 279159.5}]}`，无 `error`（1.7s） |
| 真实 Key 门禁补跑 | `D2R2L_20261103_FIX` / `D2R2L_20261104_FIX` 均 green、exit=0；smoke 12/12；probes 41/41 stable；flaky 0；窗口 `[11-02,11-03,11-04]` healthy |
| D4 基线 | `eval/stress_test.py` 8 请求/并发 4：8/8 成功；1.67 req/s；p50 2186.2ms；p95/p99 3094.5ms |
| 网络适配 | `ghcr.io` 拉取 uv 镜像约 15 分钟；`pypi.org` 超时、`tuna` 403 → Dockerfile 固定 `UV_DEFAULT_INDEX=https://mirrors.aliyun.com/pypi/simple` |
| 与计划的差异 | Compose v2.40 不允许 `depends_on` 引用未在同一项目模型内定义的服务，改用 external 网络 + `restart: unless-stopped` + 启动自检 fail-fast |
| 换机拉起 | 新增 `deploy/bootstrap.ps1`：自动定位 `2_ziliao/docker`、只拉起四服务（不含 kibana）、校验真实 Key、构建并等待 api healthy；`-InfraOnly` 可只起基础设施 |
| 调度韧性（11-04 补测） | 引擎就绪后显式 `docker start` 四服务；等待上限 600→900s；锁先判 PID 存活再判 age；`test_dedup_scheduled_date.ps1` 34/34 PASS |


## D3-3 可选：自托管 Runner（第三小批）

- 依据 `eval/CI_SELF_HOSTED_RUNNER.md`：Ubuntu Runner（推荐）或 Windows+WSL2。
- 双保险模式：CI 用 `D2R2L_CI_*` tag + `invalidated=true`，不参与本地滚动窗口。
- 端口隔离 3308/9081/6335/8082，或串行调度。
- 门禁：CI 端连续 3 天结果与本地一致（verdict、flaky），耗时可比。

## D3-4 文档与交付（收口）

- `deploy/README.md`：一键启动/停止/排障/回滚。
- `deploy/PORTABILITY.md`：换机三步曲 + 磁盘瘦身 Playbook。
- `deploy/export_portability.ps1` / `import_portability.ps1`：SQL + ES IK + 模型权重（1.21GB）+ compose/config 打包/恢复；bundle 实测 0.70GB，全量 SHA256 校验通过。
- `eval/D3_ACCEPTANCE.md`：验收项与证据路径（已生成；D3-2 通过，含真实 Key 冒烟与两日门禁）。
- `eval/stress_test.py`：D4 压测入口（标准库、SSE 解析、p50/p95/p99；默认 dev 题，不读 holdout）。
- 面试讲稿素材：自愈链路（WMI/引擎恢复）、滚动窗口、日期 tag、内存调优前后数据。

## 顺序与依赖

- D3-1 与 D3-2 可并行（互不改同一文件；D3-2 只碰 `deploy/` 与 compose）。
- D3-3 依赖 D3-2（需要稳定的容器化环境）。
- D3-4 依赖前三批。

## 明确不做

- 不重构 session/checkpointer（C6 独立排期）。
- 不跑任何 holdout。
- 不把 CI 设为 required check（先观察一周）。
