# D3 验收记录（容器化 + 可观测性 + 调度韧性）

- 生成日期：2026-11-04
- 验收范围：D3-1 可观测性聚合、D3-2 容器化与启动自检、D3-4 部署文档；D3-3 云端 Runner 暂缓
- 判定口径：只记录**已实测**证据；未跑通或依赖外部凭证的项标记为 `PENDING`，不冒充通过
- **端口迁移（2026-11-04 14:10）**：Windows 动态排除段覆盖 3307-3806，MySQL 宿主端口已迁移到 **13307**；本文历史证据中的 3307 为迁移前事实。

## 一、D3-1 可观测性聚合

| 验收项 | 证据 | 结论 |
| --- | --- | --- |
| 三层日报可生成 | `eval/reports/OBSERVABILITY_DAILY.md`（2026-11-02T15:30:31+08:00） | PASS |
| 基础设施层 | 门禁 P50/P95/P99 = 118.0s / 136.4s / 139.5s；冒烟单题 P99 = 4228ms（阈值 ≤5000ms）；执行错误率 0.00% | PASS |
| LLM 层 | Token/query = 542.9（阈值 ≤2000）；估算成本 ¥0.0326 合计 / ¥0.000543 每题 | PASS |
| Agent 行为层 | 冒烟通过率 100%（60/60）；探针 stable 205 / fail 0；flaky 0；forbidden 0；`answer_empty_sql` 0；`default_empty_sql` 0 | PASS |
| 告警 | 0 条（全部受检指标在阈值内） | PASS |
| 不改变门禁 | 日报仅聚合已有报告/日志，不参与判定、不改台账 | PASS |

证据文件：
- `eval/reports/OBSERVABILITY_DAILY.md`
- `eval/obs_thresholds.yaml`
- `eval/generate_obs_report.py`

## 二、D3-2 容器化与启动自检

| 验收项 | 证据 | 结论 |
| --- | --- | --- |
| compose 配置合法 | `docker compose -f deploy/docker-compose.app.yaml config` exit 0 | PASS |
| 镜像可构建 | `data-agent/api:0.1.0`，721 MB；层缓存后增量构建 30.5s | PASS |
| 容器健康 | `dataagent-api` `running/healthy`，`0.0.0.0:8000->8000`；healthcheck 只探测 8000 TCP | PASS |
| 启动依赖自检 | 日志 `startup dependency check passed (mysql_dw/mysql_meta/es/qdrant/tei)` | PASS |
| fail-fast | 停 ES 后重启 api → `CRITICAL 依赖不可用: elasticsearch` → `RuntimeError: dependency not ready: elasticsearch` → `Application startup failed. Exiting.`；恢复 ES 后 10s 回到 healthy | PASS |
| 容器网络解析 | 五项探测全部通过，证明 `mysql/elasticsearch/qdrant/embedding` 服务名可解析 | PASS |
| 无明文密钥 | 配置为 `${oc.env:DEEPSEEK_API_KEY,''}`；`git grep -E "sk-[A-Za-z0-9]{20,}"` 在版本库中 **0 命中**（仅文档含截断前缀 `sk-73…/sk-5465…/sk-f427…`） | PASS |
| 接口冒烟 | SSE 9 个 stage 全通；末片 `{"result": [{"销售额": 279159.5}]}`，无 `error` | PASS |

### 真实 Key 复测（2026-11-04 10:41–10:45）

| 项 | 结果 |
| --- | --- |
| 重建容器 | `up -d --force-recreate` → `dataagent-api` running/healthy；启动自检五项全过 |
| 冒烟 | 1.7s 返回；`has_error=0`；末片 `{"result": [{"销售额": 279159.5}]}` |
| 11-03 门禁补跑 | `D2R2L_20261103_FIX`：verdict=green、exit=0；smoke 12/12；probes 41/41 stable；flaky 0；KNOWN_FAILS 0；holdout_run=false |
| 11-04 门禁补跑 | `D2R2L_20261104_FIX`：verdict=green、exit=0；smoke 12/12；probes 41/41 stable；flaky 0；KNOWN_FAILS 0；holdout_run=false |
| 滚动窗口 | `[2026-11-02, 2026-11-03, 2026-11-04]`，verdicts `[green,green,green]`，flaky_max=0，healthy=true |
| D4 基线压测 | `eval/stress_test.py --concurrency 4 --requests 8`：8/8 成功；1.67 req/s；p50 2186.2ms；p95/p99 3094.5ms；报告 `eval/reports/STRESS_20261104.json` |

关键文件：
- `deploy/Dockerfile.app`
- `deploy/docker-compose.app.yaml`
- `deploy/app_config.container.yaml`
- `app/core/lifespan.py`
- `app/agent/llm.py`
- `deploy/README.md`

## 三、D3-3 云端 CI（暂缓）

| 项 | 状态 | 说明 |
| --- | --- | --- |
| Gitee Go 流水线 | DEFERRED | 两次构建失败：`agents not available` / `主机状态：暂无数据`，平台未分配执行主机 |
| GitHub Actions | DEFERRED | 本机 `github.com` / `api.github.com` 不可达（000） |
| 本地门禁 | ACTIVE | Windows `schtasks` 两个任务为唯一真实端到端入口；`eval/ci_check_reports.py` 做轻量校验 |

结论：不把云端 CI 作为 D3 验收阻塞项，保留 `.workflow` / `.github/workflows` 作为工程规范展示。

## 四、D3-4 部署文档与回滚

| 验收项 | 证据 | 结论 |
| --- | --- | --- |
| 一键启动 | `deploy/README.md` 第二节；`deploy/bootstrap.ps1` 自动定位 `2_ziliao` 并拉起四服务 + api | PASS |
| 停止/重启/销毁 | `deploy/README.md` 第三节 | PASS |
| 排障表 | 缺 Key、依赖不通、端口写错、401、基础服务误停 | PASS |
| 回滚 | 日期 tag + `--no-build` | PASS |
| 换机可移植性 | `deploy/export_portability.ps1` + `import_portability.ps1` + `bootstrap.ps1 -RebuildIndex`；bundle 实测 0.70GB，全量 SHA256 校验通过 | PASS（模型 1.21GB 需外置包，不入 Git） |

### 可移植性实测（2026-11-04）

| 项 | 结果 |
| --- | --- |
| 导出 | `deploy/dist/portability_bundle.zip` 0.70GB（源 1.22GB），耗时 98.7s，SHA256 `ADD2AE2E…96F200`（端口迁移后重新生成） |
| 导入（临时工作区） | 全量 SHA256 校验通过；SQL/ES 插件/模型 1.21GB/compose 全部还原，耗时 7.1s |
| 索引重建 | `bootstrap.ps1 -SkipBuild -RebuildIndex` 实测 14.6s；计数全 PASS（MySQL 5/4、ES 16/75、Qdrant 2/106），重建后冒烟 `279159.5` | PASS |
| 本地备份 | `D:\backup\portability_bundle.zip` 0.70GB + `.sha256`，SHA256 与源一致 | PASS（新版已覆盖 U 盘，SHA256 一致） |
| 磁盘实测 | C 剩余 60.44GB；Docker 数据在 `D:\DockerData\DockerDesktopWSL\disk\docker_data.vhdx`（35.47GB）；Docker 可回收约 22GB |

## 五、调度韧性（2026-11-04 补测）

| 问题 | 根因 | 修复 | 验证 |
| --- | --- | --- | --- |
| 11-03 门禁等 MySQL 3307 超时 | MySQL 本身 3.5s 就绪；Docker Desktop 冷启动排队，MySQL 在引擎就绪 13 分钟后才启动 | 引擎就绪后显式 `docker start` 四服务；等待上限 600s → 900s | 真实环境 DryRun 环境就绪 0s |
| 残留锁挡住下一次触发 | 运行被 Ctrl+C/任务结束杀掉时不走 finally，锁只按 age 判 | 锁先判 PID 存活，死了立即清理 | `C6b 锁PID已死则立即清理` PASS |
| 调度脚本回归 | — | — | `eval/schedule/test_dedup_scheduled_date.ps1` 34/34 PASS |

## 六、已知项（如实保留）

1. **旧 Key 禁用未独立验证**：用户已生成新 Key（`sk-73…`）并完成冒烟/门禁；但 DeepSeek 后台是否已禁用 `sk-5465…` / `sk-f427…` 无法从代码侧确认，必须由用户在控制台确认。
2. 历史提交 `1bdb045` 仍含两枚旧 Key；按约定不改写历史，只能靠后台禁用兜底。
3. 云端 CI 仍未落地（见第三节）。
4. 换机可移植性已提供 bundle + import + `-RebuildIndex`；重建在当前环境验证幂等（14.6s，计数全 PASS），但尚未起第二套独立 Docker 栈模拟“全新机器”；模型权重 1.21GB 需外置存储，不能进 Git。
5. D4 只跑了 8 请求基线（5 秒内完成），尚未做持续压测、容量拐点与长稳测试。
6. **磁盘瘦身：用户明确选择不执行**（2026-11-04）；当前 C 盘 60.4GB 空闲，非紧急；VHDX 保持 35.47GB；`deploy/slim_docker.ps1` 已备好，后续需要时再执行。

## 七、安全审计（工作区）

| 检查项 | 证据 | 结论 |
| --- | --- | --- |
| 工作区明文 Key | `git grep -E "sk-[A-Za-z0-9]{20,}"` → **0 命中**；普通 `sk-` 仅命中 `.env.example` 占位符与文档中的截断前缀 | PASS |
| `.env` 是否入库 | `git check-ignore -v deploy/.env` → `.gitignore:16`；`git status` 不出现 `.env` | PASS |
| 运行日志是否泄露 Key | 扫描 `logs/` 与 `eval/reports/schedule/*.log` 的 `sk-[A-Za-z0-9]{20,}` → 0 命中 | PASS |
| 容器环境 | `docker exec dataagent-api printenv DEEPSEEK_API_KEY` 已注入真实 Key（len=35，`sk-73…`），未打印明文 | PASS |
| Git 历史 | `git log -S` 显示旧 Key 由 `1bdb045` 引入、由 `c0c8a6a` 移除；历史对象仍可检出 | **KNOWN**：按约定不改写历史，必须在 DeepSeek 后台禁用两枚旧 Key |

> 结论：工作区与日志无明文残留；**Git 历史仍含旧值**，只能靠后台禁用兜底，不能宣称“历史已清除”。

## 九、架构速览

```text
                         ┌──────────────────────────────┐
  Client / curl  ──────► │ FastAPI  POST /api/query      │  SSE: stage / result / message / error
                         │ app/api/routers/chat_router   │
                         └──────────────┬───────────────┘
                                        │
                         ┌──────────────▼───────────────┐
                         │ LangGraph 多节点编排          │
                         │ behavior → recall → filter → │
                         │ generate → guard → execute   │
                         └───┬───────┬───────┬───────┬──┘
                             │       │       │       │
                          MySQL    ES(9080) Qdrant  TEI(8081)
                         (meta/dw)  取值召回 向量召回  bge-large-zh
                             │
                         DeepSeek LLM（Key 仅环境变量）

  调度：schtasks(10:00 / ONLOGON) → run_daily_gate.ps1
        → Ensure-DockerEngine → Start-BaseServices → Wait-ForServices(900s)
        → daily_gate.py（smoke 12 + probes 41×2）→ 报告 → 台账 → 滚动窗口
  部署：docker compose app（dataagent-api）+ external 网络 dataagent_default（四基础服务）
```

## 十、面试素材（1 分钟 STAR）

- **Situation**：Text2SQL Agent 已有评测体系，但仍是“本机脚本 + 明文 Key”，无法容器化交付，且每日门禁偶发因环境未就绪而中断。
- **Task**：在不改业务逻辑的前提下完成密钥环境变量化、容器化启动自检、以及每日门禁的环境韧性。
- **Action**：
  1. 把 `api_key` 改为 `${oc.env:DEEPSEEK_API_KEY,''}`，删除含明文的备份配置，`.env` 加入 gitignore；缺失 Key 启动即 `RuntimeError`。
  2. 新增 FastAPI `lifespan` 五项依赖探测（MySQL×2/ES/Qdrant/TEI），失败 `CRITICAL + RuntimeError`，容器直接退出，避免半死不活。
  3. compose 只接管 `api`，四服务通过 external 网络复用；新增 `bootstrap.ps1` 解决换机拉起。
  4. 门禁排障：MySQL 日志证明它 3.5s 就绪，真正的延迟来自 Docker Desktop 冷启动排队（13 分钟）→ 引擎就绪后显式 `docker start` 四服务，并加 PID 存活锁清理。
- **Result**：镜像 721MB、api healthy、停依赖秒退/恢复自愈；调度测试 34/34；`docker stop mysql` 后门禁 `环境就绪 0s`；真实 Key 冒烟末片 `{"销售额": 279159.5}`、无 error；11-03/11-04 补跑 green，窗口 `[11-02,11-03,11-04]` healthy；D4 基线 8/8 成功、p95 3094.5ms。
- **一句话**：这次不是“把服务跑起来”，而是把“跑不起来时能否自己恢复、能否说清原因”做成了工程能力。

## 十二、密钥就绪后的复测记录（2026-11-04 已执行）

> 以下命令已按顺序执行并全部达成；保留作为可复现记录，只有 `deploy/.env` 填入**真实 Key**后才可重跑。

**执行结果：冒烟 result 无 error；11-03/11-04 两次门禁 green；滚动窗口 `[11-02,11-03,11-04]` healthy=true；D4 基线 8/8 成功。**

```powershell
# 1. 重建 api，使新 Key 注入容器
docker compose -f deploy/docker-compose.app.yaml up -d --force-recreate

# 2. 冒烟：末片应含 result/message，而不是 error/401
'{"query": "帮我看下今年第一季度整体销售额怎么样"}' | Set-Content -Encoding UTF8 "$env:TEMP\q.json"
curl.exe -N -sS --max-time 180 -X POST http://localhost:8000/api/query `
  -H "Content-Type: application/json" --data-binary "@$env:TEMP\q.json"

# 3. 补 11-03（缺失日）
.\eval\schedule\run_daily_gate.ps1 -ScheduledDate 2026-11-03 `
  -TriggeredBy manual_backfill -Reason missing_placeholder_key `
  -Tag D2R2L_20261103_FIX -CountsTowardWindow true

# 4. 补 11-04（当天未产出）
.\eval\schedule\run_daily_gate.ps1 -ScheduledDate 2026-11-04 `
  -TriggeredBy manual_backfill -Reason missing_placeholder_key `
  -Tag D2R2L_20261104_FIX -CountsTowardWindow true

# 5. 校验滚动窗口应变为 [11-02,11-03,11-04] 且 healthy=true
.\.venv\Scripts\python.exe eval\ci_check_reports.py
```

验收标准：
- 冒烟 SSE 无 `error`，至少一片含 `result` 或 `message`；
- 两次门禁 `verdict=green`、`exit=0`，台账新增两条有效记录；
- `rolling_window.days = ["2026-11-02","2026-11-03","2026-11-04"]`、`healthy=true`；
- 最终提交 `feat: fully dockerized, env secure, D3 accepted` 并推送。

## 十四、全新机器独立栈灾备演练（2026-11-06）

**目的**：证明“U 盘 bundle + Git 代码 + 新机器 Docker”能恢复出与生产完全一致的数据，而不是只做文件级拷贝。

**隔离措施**

| 项 | 生产 | 演练栈 |
| --- | --- | --- |
| compose 项目 | `dataagent` / `dataagent-app` | `fresh_test` |
| 网络 | `dataagent_default` | `fresh_test_net`（独立） |
| MySQL | 13307 | **14307** |
| Elasticsearch | 9080 | **10080** |
| Qdrant | 6333 | **17333** |
| TEI | 8081 | **18081** |
| API | 8000 | **18000** |
| 卷 | `dataagent_*` | `fresh_test_*`（演练后 `down -v` 删除） |

**执行链路**

1. `import_portability.ps1` 把 bundle 还原到独立工作区 → `SHA256 verification passed`；
2. `docker compose -f docker-compose.fresh.yaml up -d` 起五服务（各服务 `mem_limit` 硬上限）；
3. MySQL 由还原出的 `dw.sql` / `meta.sql` 自动初始化 → `dw=5`、`meta=4`；
4. 在 `fresh_api` 容器内执行 `python -m app.scripts.build_meta_knowledge -c conf/meta_config.yaml` → **10.7s** 完成；
5. 计数比对（见下表）；
6. `POST http://localhost:18000/api/query` → `{"result": [{"销售额": 279159.5}]}`，2s，无 error。

**计数比对（严格相等）**

| 维度 | 生产 | 演练栈 | 结论 |
| --- | --- | --- | --- |
| MySQL `dw` 表数 | 5 | 5 | PASS |
| MySQL `meta` 表数 | 4 | 4 | PASS |
| ES `data_agent` 文档数 | 75 | 75 | PASS |
| Qdrant `data_agent_metric` points | 8 | 8 | PASS |
| Qdrant `data_agent_column` points | 98 | 98 | PASS |
| 冒烟结果 | 279159.5 | 279159.5 | PASS |

> ES 另有 15 个 `.internal.alerts*` 系统索引（0 文档，ES 自身创建），不计入业务数据比对。

**演练中暴露并修正的问题（真实排障）**

| 问题 | 现象 | 处理 |
| --- | --- | --- |
| compose 相对路径多一层 `../` | MySQL 容器挂到空目录，初始化 SQL 未执行（dw/meta 为 0） | 改为相对 compose 文件所在目录的 `./workspace/...`，重建卷后恢复 5/4 |
| TEI 并发参数过小 | `MAX_CONCURRENT_REQUESTS=4` + `MAX_BATCH_TOKENS=4096` → 队列 panic，exit 139 | 对齐生产参数 16 / 16384 |
| TEI 内存上限过紧 | `mem_limit=2400m` 在模型预热阶段被 OOM kill（`oom=true exit=137`） | 放宽到 `4096m`，预热通过，稳态 1.238GiB |

**销毁结果**

- `docker compose ... down -v` → 3 个卷、1 个网络、5 个容器全部删除；
- 残留容器 0 / 残留卷 0 / 残留网络 0；沙箱目录已删除；
- 生产复核：`dataagent-api` **running/healthy**；四服务 `check_health.ps1` 全 OK（exit 0）；生产冒烟仍返回 `279159.5`；宿主机空闲内存回到 10.52GB。

**结论**：独立栈从 bundle 恢复后，数据库结构、ES 取值索引、Qdrant 向量集合与生产**逐项相等**，且能对同一问题给出相同答案；演练全程未触碰生产网络、卷与端口。

## 十五、验收结论

- D3-1：**通过**
- D3-2：**通过**（基础设施、fail-fast、真实 Key 冒烟、两日门禁补跑全部达成）
- D3-3：**暂缓（不阻塞）**
- D3-4：**文档/回滚通过；可移植性通过，且已用独立栈灾备演练逐项验证（见第十四节）**

D3 整体结论：**通过（PASS）**。已知项见第六节：旧 Key 后台禁用需用户确认、云端 CI 未落地、换机仍需提供 `2_ziliao` 数据/模型。

> 灾备能力结论：**已证明**“U 盘 bundle（含 SQL + ES 插件 + 1.21GB 模型）+ Git 代码 + 新机器 Docker”可恢复出与生产逐项相等的 MySQL/ES/Qdrant，并对同一问题返回相同答案（279159.5）。
