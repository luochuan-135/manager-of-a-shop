# 掌柜问数 · 数据问答（Text2SQL）

把自然语言问题变成 SQL 并执行的端到端数据问答：LangGraph 流水线（行为路由 → 维度值探测 → 抽取关键词 → 字段/指标/字段值召回 → 合并筛选 → 生成 SQL → SQL 输出守卫 → 取值绑定守卫 → 校验/纠错 → 执行）→ SSE 流式返回。

> 面试/答辩材料见 [docs/INTERVIEW_GUIDE.md](docs/INTERVIEW_GUIDE.md)：一句话定位、架构图、核心代码导览、技术决策与追问。

## 结构

```
08-data-agent/
├─ app/            主应用（FastAPI，端口 8000）
├─ conf/           配置（app_config.yaml / meta_config.yaml）
├─ prompts/        提示词
├─ eval/           评测集、探针、每日质量门禁与单测（test_*.py）
├─ deploy/         部署（Dockerfile.app、docker-compose.app.yaml、可移植性脚本）
├─ infra/docker/   基础设施编排：MySQL(13307)、Elasticsearch(9200)、Kibana(5601)、Qdrant(6333)、TEI embedding(8081)
├─ web/            前端（Vite；8099）
└─ docs/           面试手册
```

## 启动

```bash
# 1) 基础设施（首次）
cd infra/docker && docker compose up -d

# 2) 应用栈
docker compose -f deploy/docker-compose.app.yaml up -d

# 3) 构建知识库（首次或配置变更后）
python -m app.scripts.build_meta_knowledge -c conf/meta_config.yaml
```

服务地址：API <http://127.0.0.1:8000>，Web <http://localhost:8099>。

## 接口

- `POST /api/query`，请求体 `{"query": "一共有多少笔订单"}`，可选 `"thread_id"`（多轮会话 ID，≤128 字符；不传时服务端生成并通过响应头 `X-Thread-ID` 返回）；SSE 流式返回 `stage` 事件，最后 `{"result": [...]}`；非 SQL 类问题（clarify/no_data/non_sql）返回 `message`；流内异常统一返回 `{"error_code", "message", "request_id"}` 脱敏帧。
- `GET /healthz`：存活探针，只证明进程和事件循环在响应，不探测依赖。
- `GET /readyz`：就绪探针，回显 `lifespan` 启动时各依赖的状态（mysql_dw/mysql_meta/elasticsearch/qdrant/tei）；不做新的远程调用。
- `GET /docs`：离线 Swagger UI（静态资源来自 `/static/swagger_ui/`，无 CDN）。

```bash
curl -N -X POST http://127.0.0.1:8000/api/query \
  -H "Content-Type: application/json" \
  -d '{"query": "一共有多少笔订单"}'
```

## SQL 只读边界与数据库只读（A08-001 / A08-009）

- **AST 守卫**：`app/agent/nodes/sql_output_guard.py` 用 `sqlglot==30.40.0`（MySQL 方言，固定版本）解析：只允许单条 `SELECT` / `WITH … SELECT` / 集合运算，拒绝 `WITH … DELETE/UPDATE/INSERT`、`INTO OUTFILE`、`FOR UPDATE` / `LOCK IN SHARE MODE`、`PROCEDURE`、`SLEEP/BENCHMARK/LOAD_FILE/GET_LOCK`、优化器 hint、MySQL 可执行注释 `/*! ... */` 等。`execute_sql` 在调用 DB 前再用 `assert_readonly_select()` 做最后一道断言。
- **数据库只读**：容器运行态用 `dataagent_ro`（只 `SELECT ON dw.*`、`meta.*`），凭据由 `deploy/.env` 的 `DB_USER/DB_PASSWORD` 注入；`deploy/app_config.container.yaml` 的 `DB_PASSWORD` 无默认值（缺失 fail-closed）。`DWMySQLRepository.execute_sql` 每次查询前 `SET SESSION TRANSACTION READ ONLY`（MySQL 8 下即使绕过守卫写也被 1792 拒绝）。
- **资源边界**：`DW_SQL_TIMEOUT_MS` 默认 **5000ms**（设置 `MAX_EXECUTION_TIME`）；`DW_SQL_MAX_ROWS` 默认 2000（应用侧 `fetchmany(max_rows+1)` 截断并置 `last_truncated`）。
- **前端 XSS**：`deploy/frontend/index.html` 的 `message` / `error` / 表头 / 单元格全部用 `textContent` + `createElement` 渲染；`?q=` 只预填输入框，**不再自动执行**，必须用户点击「运行查询」。
- 维护/评测（宿主 `conf/app_config.yaml`）也改为 env 注入（`DB_USER` 默认 `dataagent_ro`；`DB_PASSWORD` 无默认，`deploy/.env` 由 `config_loader` 自动加载）。`build_meta_knowledge` 等写入元数据时需临时以 `DB_USER=atguigu DB_PASSWORD=<admin>` 运行；admin 密码不再写入配置文件。
- **全新 MySQL 数据卷的迁移**：现有 `infra/docker/mysql/*.sql` 只建 `atguigu`；新卷需以 root 额外执行 `CREATE USER 'dataagent_ro'@'%' IDENTIFIED BY '<DB_PASSWORD>'; GRANT SELECT ON dw.* TO 'dataagent_ro'@'%'; GRANT SELECT ON meta.* TO 'dataagent_ro'@'%';`（口令与 deploy/.env 一致）。本机现有卷已于 2026-12-15 手工建好；`eval/verify_db_readonly.py` 可复核。

## 鉴权（B10：生产默认开启；登录换短期 JWT）

`main.py` 在导入时调用 `app.core.security_middleware.add_security_middleware()`。**`APP_ENV=prod` 时
默认启用安全中间件**（不用设 `SECURITY_ENABLED=1`；只有显式 `SECURITY_ENABLED=0` 才关闭）；
缺 `JWT_SECRET` 启动即 `RuntimeError`（fail-closed），不会退回开放。dev/test 默认关闭，需显式开启。

```dotenv
APP_ENV=prod
SECURITY_ENABLED=1
JWT_SECRET=<足够长的随机串>          # 缺失启动失败
APP_API_TOKEN=<共享登录令牌>         # 只留给 /api/login，不写前端
JWT_EXPIRE_MINUTES=120
RATE_LIMIT_PER_MINUTE=60             # 按 JWT sub 计数
LOGIN_RATE_LIMIT=10                  # D02: /api/login 每客户端 IP 每窗口 POST 次数
LOGIN_RATE_WINDOW_SECONDS=300
LOGIN_RATE_MAX_CLIENTS=4096          # 有界内存桶（LRU）
# TRUST_PROXY=1                     # 仅此时才取 X-Forwarded-For 首段作客户端 IP；默认 socket IP
# REDIS_URL=redis://...              # 可选；不设则用进程内滑动窗口（单副本）
```

- **登录**：`POST /api/login`，JSON `{"api_token": "<APP_API_TOKEN>"}`（也接受 `token` 字段）。
  成功返回 `{"access_token", "token_type":"bearer", "expires_in", "expires_at"}`；错令牌 401；
  `APP_API_TOKEN`/`JWT_SECRET` 未配置 503。比较使用 `hmac.compare_digest`，token 不落日志/不回显。
- **调用**：除白名单（`/healthz` `/readyz` `/api/login` `/static/*` 和 dev 环境的 docs）外都要
  `Authorization: Bearer <access_token>`；prod 下 `/docs`、`/openapi.json` 也要 token。
- **前端**：`deploy/frontend/index.html` 与 `web/src/App.vue` 均显示登录/令牌输入，登录后把短期 JWT
  存 `localStorage`（`dataagent_jwt` / `dataagent_jwt_exp`）并随 `/api/query` 发 `Authorization`；
  401 / 过期会清 token 并提示重新登录。前端永远拿不到 `JWT_SECRET`。
- **登录限流（D02）**：`/api/login` 在鉴权前公开，因此单独按客户端 IP 做有界滑动窗口：默认 **10 次 / 300 秒**（成功/失败请求都计 1 次），超限 429 + `Retry-After`，且限流判断在 token 比较之前，不泄 token、不回显 `APP_API_TOKEN`；`LOGIN_RATE_LIMIT` / `LOGIN_RATE_WINDOW_SECONDS` / `LOGIN_RATE_MAX_CLIENTS` 可调，内存桶最多 4096 个 IP（LRU 淘汰、进程内、重启清空）。客户端 IP 复用既有 `TRUST_PROXY` 配置：仅 `TRUST_PROXY=1` 时采用 `X-Forwarded-For` 首段，否则用 socket peer IP，伪造 XFF 不能换桶。
- 无 token / 过期 / 签名错 → 401；超过限流（JWT sub 60/min 或 login 10/300s）→ 429（带 `Retry-After`）。

## 测试

当前机器 `kg` conda 环境有 pytest 但缺 `omegaconf`/`elasticsearch`（F-155 的 5 个收集错误）；
项目自带 `.venv` 有这两个运行时依赖但没有 pytest。不改全局环境，用 `eval/run_tests.py`
在缺包时临时把 `.venv` 的 site-packages 补到 `sys.path` 前面，再调用 pytest：

```powershell
# 项目根下执行；默认等价于 `pytest eval -q`，全部离线（不调用真实 LLM）
D:\develop\Anaconda\Anaconda\envs\kg\python.exe eval\run_tests.py
# 单文件
D:\develop\Anaconda\Anaconda\envs\kg\python.exe eval\run_tests.py eval\test_value_binding_scope.py -q

# 或者显式组合（等价）
$env:PYTHONPATH = ".;.venv\Lib\site-packages"
D:\develop\Anaconda\Anaconda\envs\kg\python.exe -m pytest eval -q
```

2026-12-16 实测：`uv run --frozen pytest eval -q` → `370 passed, 53 subtests passed`；依赖用 `uv sync --frozen --group dev` 安装（dev 组含 pytest/ruff），`sqlglot==30.40.0` 已锁定在 pyproject 与 uv.lock。多轮状态/时间继承/爬虫证据管线（manifest/离线回放/污染检测/契约门禁）/外部指标口径证据/指标语义层/Wilson CI/新 holdout 冻结/可观测性与就绪探针/Prompt A/B 等新增覆盖见 `eval/test_time_inheritance.py`、`eval/test_region_reference.py`、`eval/test_crawler_replay.py`、`eval/test_crawler_contamination.py`、`eval/test_crawler_contract.py`、`eval/test_external_metric_evidence.py`、`eval/test_metric_semantic.py`、`eval/test_eval_stats.py`、`eval/test_c5_v2_holdout.py`、`eval/test_observability_readiness_prompt.py`。

**当前状态（2026-12-16）**：T01 复扫（`sk-…`/旧口令/`.env` 跟踪）0 命中，证据见 `eval/reports/prepush_gate_20261216.json`；T03 测试 CI 为 `.github/workflows/ci.yml`（GitHub 镜像生效，Gitee 推送只触发台账 CI）；T05–T07 多轮状态、T11 指标语义表、L13–L16 证据管线已落地；T12 默认语义指标上下文注入（C5 dev60 on/off 均 0.975，默认 ON）、T13 口径冲突 clarify（`conf/metric_conflicts.json`）+ `external_evidence_status` 治理台账 + dev 冲突集 8/8、T14 Wilson 95% CI/细分 failure_type/`code_hash`/`config_hash`/`crawler_manifest_sha256`、T16–T18 `/metrics`+span/parent 日志+`/readyz` 实时探测+Prompt 示例 A/B（未采纳，默认 baseline）、T24 新未见 holdout v2（EA n=108，冻结后仅运行一次：strict EA 88/108=0.8148 [95% CI 0.7312, 0.8768]，行为 141/164=0.8598，执行错误 0/违规 0；见 `eval/reports/c5v2_holdout_20261216_155004.json` 与 `eval/C5_V2_VERSION_LOCK.json`）已完成；L16 人工复核仍为 `pending_human_review`（见 `eval/crawlers/evidence/external_metric_evidence/HUMAN_REVIEW_TODO.md`）；旧 C5 holdout30 保持 `consumed_legacy`（2 次全量 + 1 次定向复测，见 `eval/C5_VERSION_LOCK.json`）；v2 holdout 已一次性消费，不再复跑或用结果调参。
`eval/` 下另有依赖真实 MySQL/ES/Qdrant/TEI/LLM 的评测脚本（`run_eval*.py`、`run_probes_D0.py`、
`daily_gate.py`），不在本离线单测范围，勿在无依赖时贸然全跑。

## 配置

`conf/app_config.yaml`：`db_meta` / `db_dw`（本机 MySQL 127.0.0.1:13307；user/password 用 `${oc.env:DB_USER,dataagent_ro}` / `${oc.env:DB_PASSWORD,''}` 占位，`load_config` 自动补读 `deploy/.env`；不再有明文口令）、`qdrant`、`embedding`、`elasticsearch`（port 9200）、`llm`（`deepseek-chat`，API key 从环境变量注入）。

## C 波收尾（A08-007 / A08-008 / A08-010 / A08-011）

- **ES 默认统一 9200**：`eval/es_config.py` 为唯一解析器，优先级 `--es-url` > `ES_URL` > `ES_HOST/ES_PORT` > `conf/app_config.yaml`；`run_eval_C5.py`、`run_probes_D0.py`、`daily_gate.py`（及 repro/smoke、schedule 包装器）不再写死 9080。当前 `http://localhost:9200/data_agent/_count` = 75 docs。
- **明文 DB 口令移除**：`conf/app_config.yaml`、`deploy/app_config.container.yaml` 用 `${oc.env:...}` 占位且无口令默认；`infra/docker/docker-compose.yaml` 的 `MYSQL_ROOT_PASSWORD/MYSQL_USER/MYSQL_PASSWORD` 改为强制 env 注入，本地值放 gitignored `infra/docker/.env`（`.env.example` 有占位）；`deploy/verify_portability.ps1` 不再硬编码口令。实际口令轮换/历史清理仍归 owner。
- **计划任务**：`eval/schedule/daily_gate_task.xml` / `daily_gate_onlogon.xml` 与 `eval/schedule/README.md` 已改为当前项目根 `E:\Project\ai_product\projects\08-data-agent`，并已重新注册 `Text2SQL_DailyGate`、`Text2SQL_DailyGate_ONLOGON`；wrapper `-DryRun` 通过（端口 13307,9200,6333,8081 就绪）。
- **每日门禁基线（2026-12-15）**：`daily_gate_20261215_222342.json` green / exit 0 / 124.28s，smoke 12/12，probes 41 stable_pass / 0 flaky。见 `eval/reports/` 下 `daily_gate_*.json`、`D2R2L_20261215_*` 与 `C07_baseline_20261215_stdout.log`。
- **完整 C5 基线（2026-12-15，N08-001 修复前的正式记录）**：用官方 `eval/run_eval_C5.py`（默认 ES 9200）新跑，不再把 2026-10-29 旧报告当作当前值。**N08-001 修复后的正式分数待下一份未见 holdout；下面的 holdout 数字仍是修复前记录，不能当新分。**
  - **C5_dev**：n=60 completed=60 failed=0；EA 参与 40，strict EA **39/40 = 0.9750**（语义同值），行为逐轮 62/63=0.9841，执行错误轮次 **0**，违规执行 0，失败题 C5B014；60.99s。
  - **C5_holdout30**（要求的一次性冻结验收，未据它调参、未重跑）：n=30 completed=30 failed=0；EA 参与 9，strict EA **6/9 = 0.6667**，行为逐轮 28/33=0.8485（Final 26/30），执行错误轮次 **0**，**违规执行 2**（C5B017#1、C5B045#1），失败题 C5B005/C5B007/C5B010/C5B017/C5B045；19.98s。
  - 合计 60,708 tokens（in 58,146 / out 2,562，LLM calls 53），无 `llm.pricing` 配置，不报货币金额。代码状态 HEAD `aa73636` + dirty 83 项（状态 hash `148354dc…`）；数据/split 哈希与旧锁一致，config hash 已因后续修复变化。
  - 报告：`eval/reports/c5_dev_20261215_225310.json`、`eval/reports/c5_holdout_20261215_225354.json`、`eval/reports/C5_dev报告.md`；汇总记录 `eval/reports/C5_baseline_20261215_summary.json/.md`。
- **N08-001 诊断修复（2026-12-15 晚，之后）**：
  - **C5B045**：报告里的 `no_data_reason` 是数据集金标（`eval/run_eval_C5.py` 从 `turn.get('no_data_reason')` 读），不是 runtime state；真正的缺口是 `behavior_router` 未把「小米 14 这款商品」抽成 `value_probe`（`no_data_check candidates=0` → answer → SQL）。已加通用「<名称> 这款/这个 商品|产品」候选规则；并加 `DataAgentState.no_data_reason` 硬 invariant：`no_data_check`/`sql_value_binding_guard` 写原因，graph 直接 END，`execute_sql` 只有 non-empty evidence 就拒绝执行、返回 `behavior=no_data`+message/reason。96 个 dev+holdout 轮次 pre_route 前后对比仅 C5B045 从 answer 变 needs_value_check。
  - **C5B017**：`behavior_source=rule`，不是 LLM miss；`怎么样`+客户维度规则命中 default。按「不加过拟合规则」未改，登记为已知质量限制（Turn2 补全后 answer 正常）。
  - **定向复测（诊断，不是新正式分）**：`eval/reports/n08_001_targeted_retest_20261215_232755.json`：C5B045→`no_data`/无 SQL/无 forbidden；C5B017 仍 default→1 forbidden。证据 `eval/reports/N08_001_diagnosis_20261215.md/.json`。
