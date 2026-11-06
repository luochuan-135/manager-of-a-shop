# 换机可移植性指南（Portability & Disaster Recovery）

本指南解决“换一台电脑后，如何从零恢复掌柜问数 Text2SQL 并继续每日门禁”。

## 一、Bundle 里有什么

由 `deploy/export_portability.ps1` 生成 `deploy/dist/portability_bundle.zip`。

| 内容 | 路径 | 体积 |
| --- | --- | --- |
| MySQL 初始化 SQL | `base/mysql/dw.sql`、`base/mysql/meta.sql` | 约 0.02 MB |
| Elasticsearch IK 插件 + Dockerfile | `base/elasticsearch/` | 约 4.41 MB |
| TEI 模型权重 `bge-large-zh-v1.5` | `base/embedding/bge-large-zh-v1.5/` | 约 **1.21 GB**（`pytorch_model.bin` 1,241.89 MB） |
| 基础服务 compose | `base/docker-compose.yaml`、`base/docker-compose.c5smoke.yaml` | KB 级 |
| 应用部署配置 | `app/deploy/`（compose、Dockerfile、bootstrap、.env.example、README、本脚本） | 小 |
| 元数据配置 | `app/conf/meta_config.yaml` | 4.8 KB |
| 清单 | `MANIFEST.json`（路径 + 字节数 + SHA256） | 小 |

**不包含**：
- `deploy/.env` / 任何真实 API Key（安全原因，必须在新机器上重新填）；
- 应用源码（从 Git 仓库 clone 即可）；
- MySQL 数据卷（由 SQL 初始化）；
- Qdrant collection 与 ES index 的实际数据（**由 `bootstrap.ps1 -RebuildIndex` 重建**）。

## 二、换机三步曲

### 第 1 步：装 Docker + clone 代码

- 安装 Docker Desktop（启用 WSL2）；
- clone 应用仓库到新机器，例如 `E:\6_agentwenjiaoxitong\3_code\data-agent\data-agent`；
- 确保目标盘剩余空间 ≥ 5 GB（模型 + 镜像 + 数据卷）。

### 第 2 步：导入资产

```powershell
cd <应用仓库根>
powershell -ExecutionPolicy Bypass -File deploy\import_portability.ps1 `
  -BundlePath D:\backup\portability_bundle.zip `
  -WorkspaceRoot E:\6_agentwenjiaoxitong
```

脚本会：
- 校验 `MANIFEST.json` 的 SHA256（`-SkipVerify` 可跳过，不推荐）；
- 把 SQL/ES 插件/模型/compose 还原到 `<WorkspaceRoot>\2_ziliao\docker\`；
- 还原 `conf/meta_config.yaml` 与 `deploy\.env.example`；
- 若 `deploy\.env` 不存在，会从 example 创建占位文件。

### 第 3 步：填 Key 并重建索引

```powershell
# 1) 编辑 deploy\.env，填入真实 DEEPSEEK_API_KEY
# 2) 启动四服务 + api，并重建 Qdrant/ES 知识库
powershell -ExecutionPolicy Bypass -File deploy\bootstrap.ps1 -RebuildIndex
```

`-RebuildIndex` 会在 api 容器内执行：

```text
python -m app.scripts.build_meta_knowledge -c conf/meta_config.yaml
```

它从 MySQL 的 `meta`/`dw` 数据重新生成：
- Qdrant 的字段/指标 collection；
- ES 的字段取值索引。

> 该步骤只在**首次换机/灾难恢复**时执行；日常启动不要加 `-RebuildIndex`，否则会重复重建索引。

### 备份状态（2026-11-04）

- 本地副本：`D:\backup\portability_bundle.zip`（0.70 GB，端口迁移后于 2026-11-04 14:15 重新生成）；
- 校验文件：`D:\backup\portability_bundle.sha256`；
- SHA256：`ADD2AE2EC7EEDCF7FE30BEE1F4ECE4F9823C8DE8834D2099A3BDD11DFD96F200`；
- **外置副本**：已用新版覆盖 U 盘（2026-11-04 校验通过，SHA256 `ADD2AE2E…96F200`）。

### 重建验证（2026-11-04 11:49）

- `bootstrap.ps1 -SkipBuild -RebuildIndex` 实际执行 **14.6s**，容器内 `build_meta_knowledge` 全流程成功。
- 重建前后计数一致（`verify_portability.ps1 -Compare` 全 PASS）：
  - MySQL：`dw=5` 张表、`meta=4` 张表；
  - Elasticsearch：16 个 index、75 条 docs；
  - Qdrant：2 个 collection（`data_agent_metric` / `data_agent_column`）、106 个 points；
  - 模型：`pytorch_model.bin` 存在，1.21 GB。
- 重建后冒烟：`{"result": [{"销售额": 279159.5}]}`，无 `error`。
- 说明：文件级恢复在临时工作区完成；索引重建在当前环境验证幂等，未起第二套 Docker 栈。

### 第 4 步：验收

```powershell
docker ps
powershell -ExecutionPolicy Bypass -File eval\schedule\check_health.ps1

# 冒烟
'{"query": "帮我看下今年第一季度整体销售额怎么样"}' | Set-Content -Encoding UTF8 "$env:TEMP\q.json"
curl.exe -N -sS --max-time 180 -X POST http://localhost:8000/api/query `
  -H "Content-Type: application/json" --data-binary "@$env:TEMP\q.json"
```

预期：
- 四服务健康检查全绿；
- SSE 末片含 `result`，无 `error`；
- 跑一次 `python eval\ci_check_reports.py`，确认台账/滚动窗口正常。

## 三、灾难恢复的边界（诚实披露）

> **2026-11-06 已实测**：用独立 compose 项目 `fresh_test`（端口 14307/10080/17333/18081/18000，独立网络与卷）从 bundle 恢复，MySQL `5/4`、ES `data_agent` 75 docs、Qdrant `8/98` points 与生产逐项相等，冒烟同为 `279159.5`；演练后 `down -v` 已彻底销毁。详见 `eval/D3_ACCEPTANCE.md` 第十四节。
> 演练中确认：TEI 并发参数须与生产一致（16 / 16384），内存上限建议 ≥4096m（模型预热会短时冲高）。

- **能恢复**：MySQL 表结构与数据（SQL）、TEI 模型、compose/配置、Qdrant/ES 索引（重建命令）。
- **不能恢复**：历史门禁报告、台账、日志、`.env` 中的 Key、用户本地未提交的改动。这些需要额外备份 `eval/reports/` 与 `deploy/.env`（后者不要放 Git）。
- **模型权重 1.21 GB，不适合放 Git**：请放外置硬盘/网盘/对象存储；Git 只保留 SQL 与脚本。
- **Qdrant/ES 索引不是逐字节恢复**：是“从源数据重建”，结果应与原索引语义一致，但向量 ID 会重新生成。

## 四、磁盘瘦身 Playbook（Docker VHDX）

### 4.1 当前实测（2026-11-04）

| 项 | 实测值 |
| --- | --- |
| C 盘 | 已用 88.36 GB，**剩余 60.44 GB**（当前不是红盘） |
| D 盘 | 剩余 287.1 GB |
| E 盘 | 剩余 132.1 GB |
| Docker 数据目录 | `settings-store.json` 中 `CustomWslDistroDir = D:\DockerData\DockerDesktopWSL` |
| `docker_data.vhdx` | `D:\DockerData\DockerDesktopWSL\disk\docker_data.vhdx`，**35.47 GB** |

> 你截图提到的 28.4 GB / C 盘红，可能是更早的状态；当前实测 VHDX 在 **D 盘**，C 盘仍有 60 GB。若你的屏幕仍显示 C 红，请先运行 `Get-PSDrive C` 复核。

Docker 空间构成（`docker system df`）：

| 类型 | 总量 | 可回收 |
| --- | --- | --- |
| Images | 33.6 GB | **14.17 GB** |
| Containers | 421.6 MB | 411.3 MB |
| Local Volumes | 10.34 GB | 7.724 GB |
| Build Cache | 128.5 MB | 128.5 MB |

### 4.2 安全清理顺序（逐条执行，不要跳步）

> **本轮（2026-11-04）用户明确选择不执行磁盘瘦身**；当前 C 盘 60.4GB 空闲，安全。以下步骤保留为后续备用。
> 也可以直接运行 `deploy\slim_docker.ps1`：默认 **dry-run** 只打印计划；加 `-Execute`（管理员 PowerShell）才会执行 prune + 停 Docker/WSL + 压缩 VHDX + 重启验证。

```powershell
# 0) 先看空间构成（只读）
docker system df

# 1) 清理未使用的镜像/停止容器/构建缓存（不要加 --volumes！）
docker system prune -a

# 2) 停 Docker 与 WSL，VHDX 才能离线压缩
docker desktop stop
wsl --shutdown

# 3) 压缩 VHDX（管理员 PowerShell；路径按实际 settings 修改）
Optimize-VHD -Path "D:\DockerData\DockerDesktopWSL\disk\docker_data.vhdx" -Mode Full

# 4) 重新启动 Docker，确认容器/镜像
docker desktop start
docker ps
docker system df
```

如果 `Optimize-VHD` 不存在（未装 Hyper-V PowerShell 模块），用管理员 `diskpart`：

```text
diskpart
select vdisk file="D:\DockerData\DockerDesktopWSL\disk\docker_data.vhdx"
attach vdisk readonly
compact vdisk
detach vdisk
exit
```

### 4.3 红线

- **不要直接删除 `docker_data.vhdx`**：会丢失所有容器、镜像与数据卷。
- **不要随手 `docker system prune --volumes`**：会删除 MySQL/ES/Qdrant 数据卷；除非你已备份并确认可重建。
- `docker system prune -a` 会删除“未使用镜像”；本项目运行中的 `data-agent/api:0.1.0` 不会被删，但其他停止项目的镜像需要重新拉取/构建。
- 建议 C 盘保持 **≥ 20 GB** 空闲；当前 60.4 GB 安全。D 盘建议 ≥ 30 GB；当前 287 GB 安全。
- 若 C 盘真的爆红，优先把 Docker 数据目录迁到 D（Docker Desktop → Settings → Resources → Advanced → Disk image location），而不是手工删文件。

## 五、脚本清单

| 脚本 | 作用 |
| --- | --- |
| `deploy/export_portability.ps1` | 生成带 SHA256 清单的可移植 bundle |
| `deploy/import_portability.ps1` | 在新机器还原 SQL/模型/compose/配置 |
| `deploy/bootstrap.ps1` | 拉起四服务 + api；`-RebuildIndex` 重建 Qdrant/ES |
| `deploy/verify_portability.ps1` | 只读对比 MySQL/ES/Qdrant/模型计数；`-Save` 存基线、`-Compare` 比对 |
| `deploy/slim_docker.ps1` | 磁盘瘦身：默认 dry-run；`-Execute` 执行 prune + 停 Docker/WSL + 压缩 VHDX |
| `eval/stress_test.py` | D4 压测入口（不读 holdout） |

## 六、灾备 STAR（1 分钟）

- **S**：项目已有每日门禁与容器化，但换机可移植性是 PARTIAL：`2_ziliao` 的 SQL/模型/编排不在 Git，Docker VHDX 膨胀导致启动慢，灾难恢复没有闭环。
- **T**：把“换电脑/硬盘坏了”变成可执行的三步恢复，并给出安全的磁盘瘦身路径。
- **A**：
  1. 扫盘定位 SQL（`dw.sql`/`meta.sql`）、ES IK 插件、TEI 模型（1.21GB）与 compose；
  2. 写 `export_portability.ps1` 生成带 SHA256 清单的 bundle，`import_portability.ps1` 在新机器还原；
  3. `bootstrap.ps1 -RebuildIndex` 从 MySQL + `meta_config.yaml` 重建 Qdrant/ES，而不是搬运几十 GB 向量库；
  4. 用 `verify_portability.ps1` 对比表数/索引数/集合数/points，证明恢复一致；
  5. 磁盘侧给出 `docker system df → prune -a（不含 --volumes）→ wsl --shutdown → Optimize-VHD` 的安全顺序。
- **R**：bundle 0.70GB，全量 SHA256 校验通过；临时目录导入 7.1s；重建 14.6s；计数全 PASS；重建后冒烟仍返回 `279159.5`。
- **一句话**：可移植性不是“把文件拷走”，而是“新机器上能重建出同样的知识库，并且能用计数证明它一致”。
