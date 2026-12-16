# data-agent 容器化部署

> **C 波更新（2026-12-15）**：基础编排现位于 `infra/docker/docker-compose.yaml`（旧 `2_ziliao/docker` 路径已过期）。首次需 `Copy-Item infra/docker/.env.example infra/docker/.env` 并填 `MYSQL_ROOT_PASSWORD/MYSQL_USER/MYSQL_PASSWORD`——compose 不再有明文或默认口令，缺 env 会直接报错。`deploy/.env` 的 `DB_USER/DB_PASSWORD` 由 `app/config/config_loader.py` 自动读取（宿主 `conf/app_config.yaml` 也走 env 占位）。`infra/docker/docker-compose.yaml` 的 ES 宿主端口统一为 9200。

把应用侧容器化，与四个基础服务（MySQL/Elasticsearch/Qdrant/TEI）解耦：基础服务仍由 `2_ziliao/docker` 的 compose 项目（project 名 `dataagent`）管理，本目录只负责应用本身的两个服务——`api`（FastAPI）与 `web`（Nginx 静态前端）。应用侧改动为「密钥环境变量化 + 启动自检 fail-fast + 前端容器化」，未改评测、提示词与业务逻辑。

## 一、前置：先起四个基础服务（必须）

应用依赖以下服务（已由 `2_ziliao/docker/docker-compose.yaml` 定义，项目名 `dataagent`，网络 `dataagent_default`）。
以下命令在**总目录 `6_agentwenjiaoxitong`** 下执行（`2_ziliao` 不在应用 git 仓库内）：

```powershell
docker compose -f 2_ziliao/docker/docker-compose.yaml -f 2_ziliao/docker/docker-compose.c5smoke.yaml up -d
```

> 说明：当前 `infra/docker/docker-compose.yaml` 直接把 ES 宿主发布端口设为 9200（容器内 9200），不再使用 c5smoke 的 9080 覆盖；评测默认也从 conf/env 读取 9200。

端口对照（**容器内一律用内部端口**，见 `deploy/.env.example` 注释）：

| 服务 | 容器内端口 | 宿主发布端口 |
|---|---|---|
| mysql | 3306 | 13307 |
| elasticsearch | 9200 | 9200 |
| qdrant | 6333 | 未发布（仅容器网络） |
| embedding (TEI) | 80 | 8081 |

## 二、一键启动

> **推荐**：`powershell -ExecutionPolicy Bypass -File deploy\bootstrap.ps1`
> 自动定位 `2_ziliao` 基础编排、拉起四服务、校验 `.env` 真实 Key、构建并启动 api 与 web，最后等待两者均 healthy。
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
docker logs -f dataagent-web
# 验证（无 /health 路由；/docs 为离线 Swagger）
Invoke-RestMethod http://localhost:8000/docs -Method Head
# 浏览器打开前端：http://localhost:8099/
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

预期：15 个 `data: {"stage": ...}`（行为路由 → 执行SQL语句）后返回 `{"result":[...]}`。若末片是 `401 Authentication Fails`，说明 `deploy/.env` 还是占位 Key，替换后重试即可。

### 前端界面演示

- 浏览器直接访问 `http://localhost:8099/`（宿主端口可用 `.env` 的 `WEB_PORT` 覆盖）。
- 页面内置 5 个预设问题，点击「运行查询」后按 SSE 依次点亮 15 个节点，并展示最终结果表格。
- 支持 `http://localhost:8099/?q=<问题>` 自动执行，便于演示时直接跳到指定问题。
- 浏览器只与 8099 通信，`/api/query` 由 Nginx **同源**反转到 `http://api:8000`，不存在跨域。
- `/healthz` 是 Nginx 自身提供的健康检查端点，供容器 healthcheck 使用，不经过 api。

### 本地 API 文档（离线 Swagger）

- 访问 `http://localhost:8000/docs`，可见 `POST /api/query`。
- `swagger-ui-dist@5.34.1`（来源 `registry.npmmirror.com`，Apache-2.0，含 `LICENSE`）已 vendor 到 `app/static/swagger_ui/`，共 6 个文件，`/docs` 只引用同源 `/static/swagger_ui/*`，**不再依赖 `cdn.jsdelivr.net`**。
- `/redoc` 已关闭（同样依赖 CDN）。
- 离线自检（PowerShell）：

```powershell
$html = (Invoke-WebRequest http://localhost:8000/docs -UseBasicParsing).Content
if ($html -match 'cdn\.jsdelivr\.net') { 'FAIL: CDN 引用仍在' } else { 'OK: 无 CDN 引用' }
'swagger-ui-bundle.js','swagger-ui.css','favicon-32x32.png' | ForEach-Object {
  (Invoke-WebRequest "http://localhost:8000/static/swagger_ui/$_" -UseBasicParsing).StatusCode
}
```

> 期望：输出 `OK: 无 CDN 引用`，且三个静态资源均返回 200。

## 三、停止 / 重启 / 销毁

```powershell
docker compose -f deploy/docker-compose.app.yaml stop          # 停 api 与 web（基础服务不受影响）
docker compose -f deploy/docker-compose.app.yaml restart api   # 重启 api
docker compose -f deploy/docker-compose.app.yaml restart web   # 重启 web
docker compose -f deploy/docker-compose.app.yaml down          # 删 api 与 web 容器（保留 api_logs 卷与镜像；基础服务不受影响）
docker compose -f deploy/docker-compose.app.yaml down -v       # 连同 api_logs 卷一起删（日志丢失）
```

## 四、排障

| 现象 | 处理 |
|---|---|
| 容器反复重启（Restarting） | `docker logs dataagent-api` 看启动报错；最常见是 `.env` 缺 `DEEPSEEK_API_KEY`（报 `RuntimeError: DEEPSEEK_API_KEY is not set`）；其次是配置路径问题：`docker exec dataagent-api ls conf` 应显示 `app_config.yaml` |
| 连不上 MySQL/ES/Qdrant/TEI | 先确认基础服务活着：`docker ps`（mysql/elasticsearch/embedding/qdrant）；再确认 `docker exec dataagent-api cat conf/app_config.yaml` 里 host 是 `mysql/elasticsearch/embedding/qdrant`（容器网络服务名），且端口是内部端口（3306/9200/6333/80） |
| 宿主机直连测试通、容器内不通 | 检查 `.env` 是否把端口误写成宿主发布端口（13307/9200/8081） |
| 冒烟返回 `401 Authentication Fails` | `deploy/.env` 的 `DEEPSEEK_API_KEY` 仍是占位符或已失效；换成后台新生成的 Key 后 `docker compose -f deploy/docker-compose.app.yaml up -d` 重建容器 |
| 访问 8099 返回 502 / 连接被拒 | `docker ps` 看 `dataagent-web` 是否 healthy；`docker logs dataagent-web`。api 未 healthy 时 Nginx 启动会因解析不到 `api` 主机名直接退出，等 api 恢复后执行 `docker compose -f deploy/docker-compose.app.yaml up -d web` |
| 页面能打开但结果一次性出现 / 长时间空白 | 确认 `deploy/frontend/nginx.conf` 的 `/api/` 段包含 `proxy_buffering off;`，且 web 镜像是用当前代码重建的（`docker compose -f deploy/docker-compose.app.yaml up -d --build web`） |
| `8000/docs` 白屏 | 确认 `GET /static/swagger_ui/swagger-ui-bundle.js` 返回 200；若 404 说明镜像未包含静态资源，重建 api；HTML 中不应再出现任何 `https://` 外链 |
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
- **无 depends_on（api ↔ 基础服务）**：Compose v2.40 不允许 `depends_on` 引用未在同一项目模型内定义的服务（实测长语法 `required: false` 也报 `undefined service`）。因此 api 不声明对基础服务的依赖，靠 `restart: unless-stopped` + 基础服务常驻保证启动顺序；如基础服务未起，api 会进入 Restarting，按上表排查。同项目内的 `web → api` 依赖不受此限制（见下）。
- **同源代理**：浏览器只与 8099 通信，Nginx 把 `/api/` 转发到 `api:8000`；避免跨域、避免把 8000 直接暴露给演示者。SSE 必须 `proxy_buffering off`，否则 15 个节点会被攒包。
- **离线 Swagger**：`swagger-ui-dist@5.34.1` 全量 vendor 到 `app/static/swagger_ui/`（含 LICENSE），`/docs` 只引用同源静态资源；`/redoc` 关闭。镜像通过 `COPY app ./app` 自动带入，无需额外挂载。
- **web 启动顺序**：`web.depends_on.api.condition: service_healthy`；Nginx 启动时静态解析 `api` 主机名，api 未 healthy 会直接退出，因此不能去掉该依赖。
- **配置覆盖**：`app_config.container.yaml` 以只读卷覆盖镜像内 `/app/conf/app_config.yaml`（仓库 `conf/` 未改动），地址指向容器网络服务名；`OmegaConf` 结构化 merge 要求全字段齐全，故该文件包含与 `AppConfig` 完全一致的字段，取值经 `${oc.env:VAR,默认}` 注入，默认值即容器内合理取值。
- **healthcheck**：api 的 `main.py` 没有 `/health` 路由（只有 `/api/query` 与 `/docs`），所以只探测 8000 端口 TCP，不编造健康路径；web 探测 Nginx 自带的 `GET /healthz`（不经过 api）。
- **日志**：容器内关文件落盘（非 root 不写宿主卷），走 stdout 由 `docker logs` 收集；镜像内 `/app/logs` 挂命名卷（`api_logs`）防冲突。
- **镜像**：多阶段（uv sync 构建 + slim 运行），非 root（uid 10001），依赖按 `uv.lock` 精确安装（`--frozen`，保证与本地 `.venv` 一致），`.venv`/`eval`/日志不进镜像。web 镜像 73.6MB（`nginx:1.27-alpine`），api 镜像 723MB（新增静态资源后 +2MB）。
- **构建上下文瘦身**：`deploy/Dockerfile.app.dockerignore` 会排除 `.venv/`、`eval/`、`logs/` 等；该文件只在 BuildKit 下生效（Docker Desktop 默认即是）。若用旧版 builder，请在仓库根另加 `.dockerignore`。
- **qdrant 端口未发布**：基础 compose 未给 qdrant 发布宿主端口，容器间经 `dataagent_default` 网络直连，无需发布。
- **构建网络适配**：实测 `pypi.org` 超时、清华 `tuna` 403，`Dockerfile.app` 固定 `UV_DEFAULT_INDEX=https://mirrors.aliyun.com/pypi/simple`；首次构建还需从 `docker.io` / `ghcr.io` 拉基础镜像，国内网络可能耗时较长（本次 uv 镜像约 15 分钟），层缓存后增量构建约 30s。
- **密钥来源**：`conf/app_config.yaml` → `${oc.env:DEEPSEEK_API_KEY,''}`；容器由 compose `env_file: deploy/.env` 注入，宿主由 `app/agent/llm.py` 兜底读取仓库根 `.env` 或 `deploy/.env`，两条链路共用同一处配置。
