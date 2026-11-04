# data-agent 容器化部署

把 FastAPI 应用（`main.py`）容器化，与四个基础服务（MySQL/Elasticsearch/Qdrant/TEI）解耦：基础服务由 `2_ziliao/docker` 的 compose 项目（project 名 `dataagent`）管理，本目录只负责应用本身。应用侧仅新增「密钥环境变量化 + 启动自检 fail-fast」，未改评测、提示词与业务逻辑。

## 一、前置：先起四个基础服务（必须）

应用依赖以下服务（已由 `2_ziliao/docker/docker-compose.yaml` 定义，项目名 `dataagent`，网络 `dataagent_default`）。
以下命令在**总目录 `6_agentwenjiaoxitong`** 下执行（`2_ziliao` 不在应用 git 仓库内）：

```powershell
docker compose -f 2_ziliao/docker/docker-compose.yaml -f 2_ziliao/docker/docker-compose.c5smoke.yaml up -d
```

> 说明：`c5smoke.yaml` 把 ES 的宿主发布端口覆盖为 9080（9200 落在 Windows 端口排除段），容器内部仍是 9200，本编排不受影响。

端口对照（**容器内一律用内部端口**，见 `deploy/.env.example` 注释）：

| 服务 | 容器内端口 | 宿主发布端口 |
|---|---|---|
| mysql | 3306 | 13307 |
| elasticsearch | 9200 | 9080 |
| qdrant | 6333 | 未发布（仅容器网络） |
| embedding (TEI) | 80 | 8081 |

## 二、一键启动

> **推荐**：`powershell -ExecutionPolicy Bypass -File deploy\bootstrap.ps1`
> 自动定位 `2_ziliao` 基础编排、拉起四服务、校验 `.env` 真实 Key、构建并启动 api，最后等待 healthy。
> 只想起基础设施：加 `-InfraOnly`；跳过重建：加 `-SkipBuild`。
> 换机器首次恢复：先跑 `deploy\import_portability.ps1`，再 `bootstrap.ps1 -RebuildIndex`（重建 Qdrant/ES）；详见 `deploy\PORTABILITY.md`。
> 换机器时若 `2_ziliao` 不在默认位置：`-WorkspaceRoot "E:\path\to\6_agentwenjiaoxitong"`。

以下命令在**应用仓库根 `3_code/data-agent/data-agent`** 下执行（compose 文件在 `deploy/`，构建上下文由相对路径 `..` 指向本目录，与当前工作目录无关）：

```powershell
# 1. 首次：创建环境变量（必填 DEEPSEEK_API_KEY，其余可保持默认）
Copy-Item deploy\.env.example deploy\.env
#    编辑 deploy\.env，至少把 DEEPSEEK_API_KEY 换成真实 Key（该文件已被 gitignore）

# 2. 构建并启动（--build 会在镜像不存在或代码变更时重建；日志 json-file 上限 10MB×3）
docker compose -f deploy/docker-compose.app.yaml up -d --build

# 3. 确认
docker compose -f deploy/docker-compose.app.yaml ps
docker logs -f dataagent-api
# 验证（无 /health 路由，只有 FastAPI 默认 /docs）
Invoke-RestMethod http://localhost:8000/docs -Method Head
```

### 密钥配置（必读）

- 仓库内**不再存在任何明文 Key**：`conf/app_config.yaml` 与 `deploy/app_config.container.yaml` 都是 `${oc.env:DEEPSEEK_API_KEY,''}`。
- `deploy/.env` 已被 `.gitignore` 忽略，**绝不提交**；`deploy/.env.example` 只保留占位符。
- 真实 Key 必须由你在 DeepSeek 后台**新建**（旧 Key 请先禁用/删除），然后只改这一行：

```powershell
# 编辑 deploy\.env
DEEPSEEK_API_KEY=<粘贴你在 DeepSeek 后台新生成的 Key>
```

- `deploy/.env` 同时服务两条链路：容器（compose `env_file`）与宿主 `eval/daily_gate.py`（`app/agent/llm.py` 会兜底读取 `deploy/.env`）。**只需填这一处**。
- 缺失 Key 时应用**启动即失败**（`RuntimeError: DEEPSEEK_API_KEY is not set`），不会“半死不活”地对外服务。

### 启动自检（fail-fast）

`app/core/lifespan.py` 在 uvicorn 启动阶段逐项探测（单项超时 2s）：

| 依赖 | 探测方式 |
|---|---|
| MySQL（meta/dw） | `SELECT 1` |
| Elasticsearch | `GET /_cluster/health` |
| Qdrant | `GET /collections` |
| TEI | `GET /info` |

任一失败 → `logger.critical("依赖不可用: <name> (<url>) <异常类>")` → `RuntimeError("dependency not ready: ...")` → 进程退出非 0。配合 `restart: unless-stopped`，依赖恢复后容器会自动重新拉起。

### 冒烟

```powershell
# PowerShell 下不要直接 -d '{"query":...}'（会被参数解析吃掉引号），用文件体：
'{"query": "帮我看下今年第一季度整体销售额怎么样"}' | Set-Content -Encoding UTF8 "$env:TEMP\q.json"
curl.exe -N -sS --max-time 180 -X POST http://localhost:8000/api/query `
  -H "Content-Type: application/json" --data-binary "@$env:TEMP\q.json"
```

预期：9 个 `data: {"stage": ...}` 分片后返回 SQL 与结果。若末片是 `401 Authentication Fails`，说明 `deploy/.env` 还是占位 Key，替换后重试即可。

## 三、停止 / 重启 / 销毁

```powershell
docker compose -f deploy/docker-compose.app.yaml stop        # 停 api（基础服务不受影响）
docker compose -f deploy/docker-compose.app.yaml restart api # 重启
docker compose -f deploy/docker-compose.app.yaml down        # 删容器（保留 api_logs 卷与镜像）
docker compose -f deploy/docker-compose.app.yaml down -v     # 连同 api_logs 卷一起删（日志丢失）
```

## 四、排障

| 现象 | 处理 |
|---|---|
| 容器反复重启（Restarting） | `docker logs dataagent-api` 看启动报错；最常见是 `.env` 缺 `DEEPSEEK_API_KEY`（报 `RuntimeError: DEEPSEEK_API_KEY is not set`）；其次是配置路径问题：`docker exec dataagent-api ls conf` 应显示 `app_config.yaml` |
| 连不上 MySQL/ES/Qdrant/TEI | 先确认基础服务活着：`docker ps`（mysql/elasticsearch/embedding/qdrant）；再确认 `docker exec dataagent-api cat conf/app_config.yaml` 里 host 是 `mysql/elasticsearch/embedding/qdrant`（容器网络服务名），且端口是内部端口（3306/9200/6333/80） |
| 宿主机直连测试通、容器内不通 | 检查 `.env` 是否把端口误写成宿主发布端口（13307/9080/8081） |
| 冒烟返回 `401 Authentication Fails` | `deploy/.env` 的 `DEEPSEEK_API_KEY` 仍是占位符或已失效；换成后台新生成的 Key 后 `docker compose -f deploy/docker-compose.app.yaml up -d` 重建容器 |
| 回滚 | 见下节 |
| 基础服务被误停 | 用第一节的命令重新 up（`up -d` 幂等，不会破坏数据卷） |

## 五、回滚

代码改动先 `git commit` 后再构建，回滚时用旧镜像 tag 直接拉起：

```powershell
# 1. 新代码部署前先打 tag（每次发布都打）
docker tag data-agent/api:0.1.0 data-agent/api:0.1.0-YYYYMMDD

# 2. 回滚：把 .env 里 API_IMAGE 改成旧 tag，免构建重启
#    （.env 中 API_IMAGE=data-agent/api:0.1.0-YYYYMMDD）
docker compose -f deploy/docker-compose.app.yaml up -d --no-build
```

> `image` 与 `build` 同时存在时，compose 默认以当前代码重建镜像再启动；`--no-build` 强制使用 `.env` 指定的旧 tag。

## 六、设计要点与已知取舍

- **网络**：`networks.dataagent` 声明为 `external: true`、`name: dataagent_default`，只接入不管理，基础服务的生命周期仍由 `2_ziliao/docker` 项目控制。
- **无 depends_on**：Compose v2.40 不允许 `depends_on` 引用未在同一项目模型内定义的服务（实测长语法 `required: false` 也报 `undefined service`）。因此不声明，靠 `restart: unless-stopped` + 基础服务常驻保证启动顺序；如基础服务未起，api 会进入 Restarting，按上表排查。
- **配置覆盖**：`app_config.container.yaml` 以只读卷覆盖镜像内 `/app/conf/app_config.yaml`（仓库 `conf/` 未改动），地址指向容器网络服务名；`OmegaConf` 结构化 merge 要求全字段齐全，故该文件包含与 `AppConfig` 完全一致的字段，取值经 `${oc.env:VAR,默认}` 注入，默认值即容器内合理取值。
- **healthcheck**：`main.py` 没有 `/health` 路由（只有 `/api/query` 与 FastAPI 默认 `/docs`），所以只探测 8000 端口 TCP，不编造健康路径。
- **日志**：容器内关文件落盘（非 root 不写宿主卷），走 stdout 由 `docker logs` 收集；镜像内 `/app/logs` 挂命名卷（`api_logs`）防冲突。
- **镜像**：多阶段（uv sync 构建 + slim 运行），非 root（uid 10001），依赖按 `uv.lock` 精确安装（`--frozen`，保证与本地 `.venv` 一致），`.venv`/`eval`/日志不进镜像。
- **构建上下文瘦身**：`deploy/Dockerfile.app.dockerignore` 会排除 `.venv/`、`eval/`、`logs/` 等；该文件只在 BuildKit 下生效（Docker Desktop 默认即是）。若用旧版 builder，请在仓库根另加 `.dockerignore`。
- **qdrant 端口未发布**：基础 compose 未给 qdrant 发布宿主端口，容器间经 `dataagent_default` 网络直连，无需发布。
- **构建网络适配**：实测 `pypi.org` 超时、清华 `tuna` 403，`Dockerfile.app` 固定 `UV_DEFAULT_INDEX=https://mirrors.aliyun.com/pypi/simple`；首次构建还需从 `docker.io` / `ghcr.io` 拉基础镜像，国内网络可能耗时较长（本次 uv 镜像约 15 分钟），层缓存后增量构建约 30s。
- **密钥来源**：`conf/app_config.yaml` → `${oc.env:DEEPSEEK_API_KEY,''}`；容器由 compose `env_file: deploy/.env` 注入，宿主由 `app/agent/llm.py` 兜底读取仓库根 `.env` 或 `deploy/.env`，两条链路共用同一处配置。
