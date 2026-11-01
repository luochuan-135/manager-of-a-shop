# D2 开工自检（D2-0 / Task A1）

- 执行时间：2026-10-29（Asia/Shanghai，D2 开工自检）
- 代码目录：`E:\Project\ai_product\xiangmu2zu\6_agentwenjiaoxitong\3_code\data-agent\data-agent`
- 环境：`.venv\Scripts\python.exe`（3.12.x）、PowerShell 5、`$env:PYTHONIOENCODING='utf-8'`
- 只读原则：本文件**只做自检与记录**，未修改 `app/`、`prompts/`、`conf/`、`eval/run_eval_C5.py`、`eval/run_probes_D0.py`、`eval/daily_gate.py`、三份版本锁、C5 数据集/split/协议、任何 holdout 报告；**未运行任何 holdout**
- 工作区非 git 仓库 → 变更证据统一用 **mtime + `Get-FileHash -Algorithm SHA256`**；哈希一律大写展示（与 `Get-FileHash` 输出一致），比对时忽略大小写

---

## 1. 四服务连通性

命令：`docker ps --format "{{.Names}}\t{{.Status}}\t{{.Ports}}"`；容器内 MySQL 用 `docker exec mysql mysql --protocol=TCP --host=127.0.0.1 --user=atguigu --password=REDACTED_DB_PASSWORD --database=dw ...`。

| # | 服务 | 探测命令 | 实测结果 | 判定 |
| --- | --- | --- | --- | --- |
| 1 | docker 容器 | `docker ps` | 8 个容器均 `Up`：`mysql`(0.0.0.0:3307→3306)、`elasticsearch`(9080→9200)、`qdrant`(6333-6334)、`embedding`(8081→80)、`neo4j-med`、`neo4j-ai`、`ragflow-mysql`、`ragflow-es-01(healthy)` | 通过 |
| 2 | MySQL（DW） | `select 1;` | 返回 `1`（`mysql: [Warning] Using a password...` 为命令行提示，非错误） | 通过 |
| 3 | Elasticsearch | `curl.exe -s http://localhost:9080` | 返回集群信息：`cluster_name=docker-cluster`、`version.number=8.19.10`、`tagline="You Know, for Search"` | 通过 |
| 4 | Qdrant | `curl.exe -s http://localhost:6333/collections` | `{"result":{"collections":[{"name":"data_agent_column"},{"name":"data_agent_metric"}]},"status":"ok"}` | 通过 |
| 5 | TEI Embedding | `curl.exe -s http://localhost:8081/info` | `model_id=/models/bge-large-zh-v1.5`、`model_type.embedding.pooling=cls`、`version=1.8.3` | 通过 |

> 说明：Neo4j 两套为项目既有依赖，D2 不触碰；`ragflow-*` 与本项目评测链路无关，仅记录在容器清单。

---

## 2. 三份版本锁（硬冻结）

| 锁 | 路径 | 期望 sha256 | 实测 sha256 | 判定 |
| --- | --- | --- | --- | --- |
| C5 | `eval/C5_VERSION_LOCK.json` | `d996444488807c13f0272a973a9eaebbb17bddf65d775c3fefc757f3383d0e14` | `D996444488807C13F0272A973A9EAEBBB17BDDF65D775C3FEFC757F3383D0E14` | 一致 |
| B | `eval/B_VERSION_LOCK.json` | `6d1fb0cda95ad854f14daf3a2feda083a0c0d0d2c6afdd10ee63a0dbb94462d1` | `6D1FB0CDA95AD854F14DAF3A2FEDA083A0C0D0D2C6AFDD10EE63A0DBB94462D1` | 一致 |
| C | `eval/C_VERSION_LOCK.json` | `865b0f4d38597b994716ed37af0572cc01efb82dc54e84133e9f21f99036ca17` | `865B0F4D38597B994716ED37AF0572CC01EFB82DC54E84133E9F21F99036CA17` | 一致 |

连带核对（锁内记录的资产哈希与现值一致，说明冻结资产未被改动）：

| 资产 | 锁内 sha256 | 实测 sha256 | 判定 |
| --- | --- | --- | --- |
| `eval/dataset/nl2sql_C5.jsonl` | `80f937d7c136fb6a2a9bfedb3749a595b7d27bcfe8ce45d43460dcb61432b30c` | `80F937D7C136FB6A2A9BFEDB3749A595B7D27BCFE8CE45D43460DCB61432B30C` | 一致 |
| `eval/split_C5_dev_holdout.json` | `075573fd0c7b3b7e5523b308a0052c7d9e96f3ec59285be030085a3da9f30514` | `075573FD0C7B3B7E5523B308A0052C7D9E96F3EC59285BE030085A3DA9F30514` | 一致 |
| `eval/run_eval_C5.py` | `3c6e46f4c00736faee6ca72a15aec95d85645a499a8c4c4816ab1a143e91ff35` | `3C6E46F4C00736FAEE6CA72A15AEC95D85645A499A8C4C4816AB1A143E91FF35` | 一致 |
| `prompts/generate_sql.prompt` | `56f4c198fcc93a43092e2a881ed2a3494e6e332c8c2cc1a17273c059fcf8062a` | `56F4C198FCC93A43092E2A881ED2A3494E6E332C8C2CC1A17273C059FCF8062A` | 一致 |
| `conf/app_config.yaml` | `49e186d9f817a01eac830addbb91b605943e84dfdd5acc6525eb88d12677ee7b` | `49E186D9F817A01EAC830ADDBB91B605943E84DFDD5ACC6525EB88D12677EE7B` | 一致 |

---

## 3. D0R3 / D1 产物只读证据（mtime + sha256）

| 文件 | LastWriteTime | sha256 |
| --- | --- | --- |
| `eval/D0R3_SUMMARY.md` | 2026-10-29 14:54:25 | `AA22B675916ABE06B8522DC63EAF41965EBB38EE88946B2B2F4F6C3FCD709620` |
| `eval/D0R3_PROTOCOL.md` | 2026-10-29 14:20:24 | `6610E07A2C3883097C2F74DD605E33FC0D088F60620F53D84978ABEFC6F94EBA` |
| `eval/D0R3_CORRECT_SQL_GUARD.md` | 2026-10-29 14:33:36 | `CB20A0144A88704AB7DBCCB26ACB90A3E10A180625E52166F21B0E5D1AEE8985` |
| `eval/D0R3_PROBE_EXEC_ERROR.md` | 2026-10-29 14:43:44 | `783DE3605F7F94F35D2448420CF2556232D9310A841340347EEDF79B82A4FAD5` |
| `eval/D0R3_SMOKE_FREEZE.json` | 2026-10-29 14:49:45 | `5F912D63EEF75315D8BFDD129007AE46A8108D70C4BF269E36B1EC0D9694F139` |
| `eval/daily_gate.py` | 2026-10-29 15:02:21 | `6083CBFEA17E148CC61FC5E04F8B5DFAFCDE019BF456F070B00CF0DB91FF4503` |
| `eval/DAILY_GATE.md` | 2026-10-29 15:03:09 | `A98D3B09C8F26430AD49CD40852FCB227004A671D510E7E5FD2F8E7AD7750FAF` |
| `eval/D_PHASE_PLAN.md` | 2026-10-29 14:59:52 | `B19B16020DF248F55E7E020D149D9BCDC525062E4E952FAE8BC34CFA1691FD8A` |
| `eval/C6_PLAN.md` | 2026-10-29 15:00:18 | `2CE676B4C9CEF127CA7124855DBB2EC3B157E5E405D16ABBCBBD65420F616EA3` |
| `eval/D1_BEHAVIOR_DELIVERY.md`（D1 交付） | 2026-10-29 14:54:53 | （未列入必检项，仅登记 mtime） |

**冻结代码哈希复核**（`eval/D0R3_SMOKE_FREEZE.json` 记录值 vs 现值）：

| 文件 | 冻结 sha256 | 实测 sha256 | 判定 |
| --- | --- | --- | --- |
| `app/agent/graph.py` | `1ed9e2426cbbbfde1ce0c454bd962e280ba3ed51a9c31023284fd9e696892e54` | `1ED9E2426CBBBFDE1CE0C454BD962E280BA3ED51A9C31023284FD9E696892E54` | 一致 |
| `app/agent/nodes/sql_output_guard.py` | `150d0338df2d09f2c96d47ffc069f34be2a066ebc51afe3d761073c43fd53b75` | `150D0338DF2D09F2C96D47FFC069F34BE2A066EBC51AFE3D761073C43FD53B75` | 一致 |
| `app/agent/nodes/execute_sql.py` | `5ba0e4c40842c783fa67c72aa3601759c133889b7f7914f09172faa5a39a9f62` | `5BA0E4C40842C783FA67C72AA3601759C133889B7F7914F09172FAA5A39A9F62` | 一致 |
| `app/agent/nodes/behavior_router.py` | `2ce5ac6bdaa88f2dd8297000285cf486d47f9ca707ec2be0a0d7c6bc7d57f65d` | `2CE5AC6BDAA88F2DD8297000285CF486D47F9CA707EC2BE0A0D7C6BC7D57F65D` | 一致 |
| `app/agent/state.py` | `193d26605eda9c508c30bb1945989100943b839cf0f25f0d4b2cc9645514fb9a` | `193D26605EDA9C508C30BB1945989100943B839CF0F25F0D4B2CC9645514FB9A` | 一致 |
| `prompts/behavior_router.prompt` | `43c88063763e1afc087247cbd648ed4a0275a3a2780300dc7c1286c82fc2a687` | `43C88063763E1AFC087247CBD648ED4A0275A3A2780300DC7C1286C82FC2A687` | 一致 |
| `prompts/generate_sql.prompt` | `56f4c198fcc93a43092e2a881ed2a3494e6e332c8c2cc1a17273c059fcf8062a` | `56F4C198FCC93A43092E2A881ED2A3494E6E332C8C2CC1A17273C059FCF8062A` | 一致 |
| `conf/app_config.yaml` | `49e186d9f817a01eac830addbb91b605943e84dfdd5acc6525eb88d12677ee7b` | `49E186D9F817A01EAC830ADDBB91B605943E84DFDD5ACC6525EB88D12677EE7B` | 一致 |

> 说明：`eval/D0R3_*.md` 与 `DAILY_GATE.md`/`D_PHASE_PLAN.md`/`C6_PLAN.md` 的 sha256 为本轮首次记录（无历史相同值可对照）；其 mtime 均为 14:20–15:05，属 D0R3/D1 产出，D2 开工前后未再变更。

---

## 4. holdout 报告清单与 meta

`eval/reports/` 中 `*holdout*` 文件共 **6 个报告 + 1 个历史日志**（`run_c4_holdout.log`，非报告，仅执行日志）：

| 报告 | LastWriteTime | json sha256 | 判定 |
| --- | --- | --- | --- |
| `b5_holdout_20261028_205316.json` / `.md` | 2026-10-28 20:53:16 | json `650C66F1CBAE07E03A7D9F7A83FB916B7F0583D7D7CCAADB09C51F2391F49B46`（与 B5 锁一致） | 只读 |
| `c4_holdout_20261028_223600.json` / `.md` | 2026-10-28 22:36:00 | json `778F2D42FBE9FA6EA3CE940579B4ED6BC702121A2F19E8CE34994FED20D65CBE`（与 C 锁一致） | 只读 |
| `c5_holdout_20261029_114138.json` / `.md` | 2026-10-29 11:41:38 | json `5E163F79D7947ADB641AEF4C19AD2055B23B07C73E143EBC24CB74ADAEC8979D`；md `728B1CC9C488B535B94A559AF0DD0EC8BAAAAA6B0EB13CB75FEA8B49FACB9EBA`（与 C5 锁一致） | 只读 |

`c5_holdout_20261029_114138.json` 的 `meta` 实测：

| 字段 | 期望 | 实测 | 判定 |
| --- | --- | --- | --- |
| `meta.holdout_run` | true | `true` | 一致 |
| `meta.c5_holdout_run` | true | `true` | 一致 |
| `meta.allow_holdout` | true | `true` | 一致 |
| `meta.selected_count` | 30 | `30` | 一致 |
| `meta.split` | `C5_holdout30` | `C5_holdout30` | 一致 |

15:05 之后新增/改写的 `*holdout*`：**0 个**（`LastWriteTime > 2026-10-29 15:05:00` 的 holdout 文件查询结果为空）。

---

## 5. 工作区最近修改（非 git，按 mtime）

### 5.1 `app/agent/`（含 `nodes/`，排除 `__pycache__`）最近 20 个

| # | 文件 | LastWriteTime | 归属 |
| --- | --- | --- | --- |
| 1 | `app/agent/graph.py` | 2026-10-29 14:24:51 | D0R3-1（校正后守卫） |
| 2 | `app/agent/nodes/sql_output_guard.py` | 2026-10-29 14:24:29 | D0R3-1（来源标注） |
| 3 | `app/agent/nodes/behavior_router.py` | 2026-10-29 13:47:46 | D0R2-3 |
| 4 | `app/agent/state.py` | 2026-10-29 13:31:58 | D0R2-2 |
| 5 | `app/agent/nodes/execute_sql.py` | 2026-10-29 13:23:10 | D0R2-1（行为态白名单） |
| 6 | `app/agent/entity_values.py` | 2026-10-29 12:24:50 | D0-2 |
| 7 | `app/agent/nodes/sql_value_binding_guard.py` | 2026-10-29 12:20:36 | D0-1 |
| 8 | `app/agent/nodes/no_data_check.py` | 2026-10-29 12:20:22 | D0-1 |
| 9 | `app/agent/nodes/generate_sql.py` | 2026-10-29 11:14:52 | C5 |
| 10 | `app/agent/sql_column_guard.py` | 2026-10-28 22:27:23 | C3 |
| 11 | `app/agent/nodes/merge_retrieved_info.py` | 2026-10-28 22:15:06 | C3 |
| 12 | `app/agent/nodes/correct_sql.py` | 2026-10-28 20:37:07 | B4 |
| 13 | `app/agent/nodes/metric_recall.py` | 2026-10-28 20:36:55 | B3 |
| 14 | `app/agent/nodes/filter_metric_info.py` | 2026-10-28 20:04:51 | B3 |
| 15 | `app/agent/nodes/filter_table_info.py` | 2026-10-28 20:04:47 | B3 |
| 16 | `app/agent/nodes/column_recall.py` | 2026-10-28 20:04:44 | B3 |
| 17 | `app/agent/nodes/value_recall.py` | 2026-10-28 20:04:40 | B3 |
| 18 | `app/agent/schema_renderer.py` | 2026-10-28 18:56:17 | B2 |
| 19 | `app/agent/context.py` | 2026-01-21 15:30:32 | 基线 |
| 20 | `app/agent/nodes/validate_sql.py` | 2026-01-21 14:49:36 | 基线 |

> 14:20–15:05 窗口内仅 #1、#2 两文件（D0R3-1），与 `D0R3_SMOKE_FREEZE.json` 冻结值一致；**D2 开工后无任何 `app/agent/` 新增/改动**。

### 5.2 `eval/`（含 `reports/`，排除 `__pycache__`）最近 20 个

| # | 文件 | LastWriteTime | 归属 |
| --- | --- | --- | --- |
| 1 | `eval/DAILY_GATE.md` | 2026-10-29 15:03:09 | D1 |
| 2 | `eval/daily_gate.py` | 2026-10-29 15:02:21 | D1 |
| 3 | `eval/reports/daily_gate_20261029_150059.json` | 2026-10-29 15:00:59 | D1 首次实跑 |
| 4 | `eval/reports/d0_probes_daily_gate_d0r3_probes_20261029_150059.json/.md` | 2026-10-29 15:00:59 | D1 探针子报告 |
| 5 | `eval/C6_PLAN.md` | 2026-10-29 15:00:18 | D1 计划 |
| 6 | `eval/D_PHASE_PLAN.md` | 2026-10-29 14:59:52 | D1 计划 |
| 7 | `eval/reports/daily_gate_d0r3_smoke_20261029_145917.json/.md` | 2026-10-29 14:59:17 | D1 smoke 子报告 |
| 8 | `eval/D1_BEHAVIOR_DELIVERY.md` | 2026-10-29 14:54:53 | D1 交付 |
| 9 | `eval/D0R3_SUMMARY.md` | 2026-10-29 14:54:25 | D0R3-3 |
| 10 | `eval/reports/d0r3_smoke_20261029_145005.json/.md` | 2026-10-29 14:50:05 | D0R3-3 smoke |
| 11 | `eval/D0R3_SMOKE_FREEZE.json` | 2026-10-29 14:49:45 | D0R3-3 冻结 |
| 12 | `eval/reports/d0_probes_d0r3_final_20261029_144924.json/.md` | 2026-10-29 14:49:24 | D0R3-3 探针 |
| 13 | `eval/reports/d0r3_dev_20261029_144633.json/.md` | 2026-10-29 14:46:33 | D0R3-3 dev60 |
| 14 | `eval/D0R3_PROBE_EXEC_ERROR.md` | 2026-10-29 14:43:44 | D0R3-2 |
| 15 | `eval/reports/d0_probes_d0r3_newcriteria_*` | 2026-10-29 14:41 | D0R3-2 |
| 16 | `eval/run_probes_D0.py` | 2026-10-29 14:39:16 | D0R3-2 |
| 17 | `eval/D0R3_CORRECT_SQL_GUARD.md` | 2026-10-29 14:33:36 | D0R3-1 |
| 18 | `eval/repro_correct_sql_guard.py` | 2026-10-29 14:31:46 | D0R3-1 |
| 19 | `eval/test_behavior_layer.py` | 2026-10-29 14:25:31 | D0R3-1 |
| 20 | `eval/D0R3_PROTOCOL.md` | 2026-10-29 14:20:24 | D0R3-0 |

> 14:20–15:05 区间内所有 `eval/` 变更均属 **D0R3 / D1**；15:05 之后 `eval/` 无新增/改动（含 `reports/`）。

---

## 6. D2 是否已部分执行（残留检查）

| 检查项 | 查找方式 | 实测 | 结论 |
| --- | --- | --- | --- |
| `eval/D2_*` | `Get-ChildItem eval -Recurse -Filter "D2_*"` | 0 个（本文件写盘前） | 未执行 |
| `eval/repro_d2_exec_choke.py` | `Get-ChildItem eval -Filter "repro_d2*"` | 0 个 | 未执行 |
| `execute_sql.py` 是否已有 SELECT 判定 | 全文检索 `SELECT|is_select|select_only` | **无匹配**。现状仅两类判定：① `behavior ∈ {answer, default}` 白名单；② `sql` 非空；拒绝时 `forbidden_execution_attempts + 1`、清空 `sql`、`intercept_reason=forbidden_execution:<reason>`（D0R2-1 遗留） | **D2-1 未开始**（EXECUTABLE_BEHAVIORS 为行为态白名单，不是 SQL 结构判定） |
| `app/agent/observability*` | `Get-ChildItem app/agent -Recurse -Filter "*observability*"` | 0 个 | **D2-2 未开始** |
| `sql_output_guard.py` 现状 | 只读 | 仍只有 `normalize_sql_candidate` + `is_select_like`（前缀 `^(select|with)\b`）；无混合文本判定、无剥离后“剩余自然语言”检查 | 与 D0R3 一致；未预置 D2 逻辑 |
| `validate_sql.py` 现状 | 只读 | 仅调 `dw_mysql_repository.validate_sql(sql)`（EXPLAIN）；无前置混合文本判定 | 未改动（基线文件 mtime 2026-01-21） |
| `app/agent/session/` | `Test-Path` | `False` | 未创建 |

结论：**D2 无任何代码或评测资产残留，属于“零开工”状态**；仅存在 D0R3/D1 遗留的 `execute_sql` 行为态白名单（D2-1 需在其之后追加 SQL 结构判定，不替换白名单）。

---

## 7. C6 是否已被启动（共享文件冲突检查）

| 检查项 | 期望 | 实测 | 判定 |
| --- | --- | --- | --- |
| `app/agent/session/` 目录 | 不应存在（C6 未启动） | `Test-Path app/agent/session` = `False`；目录枚举计数 0 | 未启动 |
| `app/agent/graph.py` checkpointer | 不应出现 | 全文检索 `checkpointer|thread_id`：**无匹配**；`graph_builder.compile()` 无参（第 128 行 `graph = graph_builder.compile()`）；仅 `session_factory()` 命中（数据库会话工厂，非 LangGraph 会话） | 未启动 |
| `app/agent/state.py` session 字段 | 不应出现 | 全文检索 `session|thread_id|checkpoint`：**无匹配**；字段仍为 C5/D0R2 集合（`behavior`/`message`/`correction_attempts`/`forbidden_execution_*`/`output_guard_blocked*`/`sql_guard_*` 等） | 未启动 |
| `graph.py` / `state.py` sha | 与 D0R3 冻结一致 | 一致（见 §3） | 无未冻结改动 |

结论：**C6 未启动，共享文件 `graph.py` / `state.py` / `sql_output_guard.py` / `execute_sql.py` / `behavior_router.py` 无 C6 改动**，不存在“已改共享文件且未冻结接口”的情形；`C6_PLAN.md` §3 的隔离方案仍待 C6 启动时选定并写入 PR。

---

## 8. 自检结论

| # | 自检项 | 判定 |
| --- | --- | --- |
| 1 | 四服务（docker/MySQL/ES/Qdrant/TEI） | 通过 |
| 2 | 三锁 sha（C5/B/C） | 通过（3/3 一致） |
| 3 | D0R3/D1 产物只读证据（mtime + sha256） | 通过（9 项齐全；8 个冻结代码/配置 sha 与 `D0R3_SMOKE_FREEZE.json` 一致） |
| 4 | holdout 三组报告与 meta | 通过（6 报告齐全、c5 meta 四项吻合、15:05 后零新增） |
| 5 | 工作区清单与窗口归属 | 通过（14:20–15:05 变更全部可归 D0R3/D1） |
| 6 | D2 残留 | 通过（无 `D2_*`、无 `repro_d2_*`、无 observability、`execute_sql` 无 SELECT 判定） |
| 7 | C6 启动状态 | 通过（无 `session/`、无 checkpointer、无 session 字段） |

**D2 第 0 步结论：通过**

阻断项：**无**。

已登记、不阻断 D2 开工的非阻断项（均来自 D0R3 遗留，D2 内按批次处理）：

- `C5B004`：`SELECT` + 中文说明混合文本通过前缀白名单，`验证SQL语句#2` 用 `EXPLAIN` 报 1064，记 `validation_error`（不在 `graph_error`/`predicted_exec_error` 口径内）→ **D2-1 处理**。
- `cl_turn2_1`：`behavior=answer` 但 `sql=""`、`executed_sql=false` 仍判 `stable_pass`（达标口径缺口）→ **D2-1 的 `answer_empty_sql` 口径处理**。
- `cl_over_1` / `cl_over_2` / `fb_default`：`Table 'dw.orders' doesn't exist`（1146）→ **D2-3 schema 缩表处理**。
- `daily_gate` 首次实跑 `yellow`（exit 0、`red=[]`，唯一黄档为 3 条已登记 `stable_fail`）→ **D2-4 需 3 个自然日各一次**，本轮无法在单次会话内满足（见 `D2_PROTOCOL.md` §7）。
