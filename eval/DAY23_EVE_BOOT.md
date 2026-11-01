# 10-29 晚间战备自检（DAY2 前夜 BOOT）

- 检查时点：**2026-10-29 21:48:41（Asia/Shanghai）**
- 代码目录：`E:\Project\ai_product\xiangmu2zu\6_agentwenjiaoxitong\3_code\data-agent\data-agent`
- 结论：**通过**（四服务 Up、三锁一致、台账 1 条且 sha 未变、两任务 Ready 且主任务 Next Run=2026/10/30 10:00）

> 本次检查发生在 10-30 10:00 之前，**10-30 是否自然触发：仍未验证**；本文只记录战备状态。

## 1. 系统时间

| 项 | 实测 |
| --- | --- |
| 当前时间 | `2026-10-29 21:48`（“晚间”，未到 10-30 10:00） |
| 时区 | Asia/Shanghai |

## 2. 四服务

| 服务 | 检查 | 实测 | 判读 |
| --- | --- | --- | --- |
| mysql | `docker ps` | `mysql` **Up 11 minutes**（`0.0.0.0:3307->3306`） | Up |
| elasticsearch | `docker ps` | `elasticsearch` **Up 11 minutes**（`0.0.0.0:9080->9200`） | Up |
| qdrant | `docker ps` | `qdrant` **Up 11 minutes**（`6333-6334`） | Up |
| embedding | `docker ps` | `embedding` **Up 11 minutes**（`8081->80`） | Up |
| 其他 | `docker ps` | `neo4j-med` / `kibana` / `ragflow-mysql` / `neo4j-ai` / `ragflow-minio` / `ragflow-es-01(healthy)` / `ragflow-redis` 均 Up | 正常 |

| 连通性检查 | 命令 | 实测 |
| --- | --- | --- |
| MySQL DW | `docker exec mysql mysql --protocol=TCP --host=127.0.0.1 --user=atguigu --password=*** --database=dw -e "select 1 as ok;"` | 返回 `ok / 1` |
| ES | `curl.exe -s -o NUL -w "%{http_code}" http://localhost:9080` | `200` |
| Qdrant | `curl.exe -s -o NUL -w "%{http_code}" http://localhost:6333/collections` | `200` |
| Embedding | `curl.exe -s -o NUL -w "%{http_code}" http://localhost:8081/info` | `200` |

> 备注：容器内 `-uroot` 直连 1045 拒登属于容器账号 host 授权范围问题；宿主 `127.0.0.1:3307` 用应用凭据可正常 `select 1`（与 Day1 门禁实际跑通一致），本轮**未动容器配置**。

## 3. 三份版本锁 sha256

| 文件 | 实测 sha256 | 期望 | 判读 |
| --- | --- | --- | --- |
| `eval/C5_VERSION_LOCK.json` | `D996444488807C13F0272A973A9EAEBBB17BDDF65D775C3FEFC757F3383D0E14` | `d9964444…0e14` | **一致** |
| `eval/B_VERSION_LOCK.json` | `6D1FB0CDA95AD854F14DAF3A2FEDA083A0C0D0D2C6AFDD10EE63A0DBB94462D1` | `6d1fb0cd…62d1` | **一致** |
| `eval/C_VERSION_LOCK.json` | `865B0F4D38597B994716ED37AF0572CC01EFB82DC54E84133E9F21F99036CA17` | `865b0f4d…ca17` | **一致** |

## 4. 台账 `eval/reports/D2R2L_DAYS.json`

| 项 | 实测 |
| --- | --- |
| 记录条数 | **1 条**（`n=1`、`date=2026-10-29`、`tag=D2R2L_DAY1`、`verdict=green`、`exit=0`） |
| sha256 | `27D46532E0D3A3F3B4203034D6EDACE66C87B3B2ACCB0CD8CCFAA7DE92420F5C`（与 `27d46532…0f5c` 一致） |
| 窗口 | **1/3** |

## 5. 两任务基线（改造前，`schtasks /query /V /FO LIST`）

| 字段 | `Text2SQL_DailyGate`（主） | `Text2SQL_DailyGate_ONLOGON`（补偿） |
| --- | --- | --- |
| Status | `Ready` | `Ready` |
| Next Run Time | `2026/10/30 10:00:00` | `N/A`（登录触发） |
| Last Run Time | `2026/10/29 17:35:12` | `2026/10/29 21:36:23` |
| Last Result | `0` | `0` |
| Logon Mode | `Interactive only` | `Interactive only` |
| Schedule Type | `Daily`（10:00:00 / 起始 2026/10/30） | `At logon time` |
| Task To Run | `powershell.exe -NoProfile -ExecutionPolicy Bypass -WindowStyle Hidden -File "…\eval\schedule\run_daily_gate.ps1"`（**无参数**） | 同上（**无参数**） |
| Start In | `…\3_code\data-agent\data-agent` | 同左 |

> 两处 `Last Result=0` 均来自**手动 `/run` 的同日去重**，不是自然触发证据。

## 6. 工作区 mtime 现状

- **非 git 仓库**（`Test-Path .git` = `False`），无版本控制兜底，改动全部以文档 + sha 记录。
- 顶层目录 mtime：`.venv 2026/10/27 12:38`、`app 2026/10/26 21:56`、`conf 2026/10/27 19:35`、`docker 2026/1/22 01:56`、`eval 2026/10/29 21:44`、`logs 2026/10/29 16:58`、`prompts 2026/10/29 12:20`、`uv.lock 2026/10/27 12:38`。
- 报告目录最新文件仍是 17:28 的 Day1 产物；`eval/reports/schedule/daily_gate_20261029.log` 最后写入 `21:36:29`（ONLOGON `/run` 去重）。
- 判读：`app/`、`prompts/`、`conf/`、`uv.lock` mtime 均早于今日改造轮，**业务代码与配置未被本轮触碰**。

## 7. 结论

**通过** —— 四服务可达、三锁一致、台账 1 条且 sha 未变、两任务 Ready 且主任务 Next Run 正确。本文件只是 10-30 前的基线快照；10-30 自然触发结果见 `eval/DAY2_BATTLE_PLAN.md`。
