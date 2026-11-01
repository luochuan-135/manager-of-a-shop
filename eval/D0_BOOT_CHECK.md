# D0 开工自检（D0-round1 Task 0）

- 自检时间：2026-10-29 12:07（Asia/Shanghai）
- 工作目录：`E:\Project\ai_product\xiangmu2zu\6_agentwenjiaoxitong\3_code\data-agent\data-agent`
- 性质：只读自检，不修改 `app/`、`prompts/`、`conf/app_config.yaml`、`eval/run_eval_C5.py`、C5 数据集/split/协议/版本锁

## 1. 四服务运行与健康检查

| 服务 | 检查命令 | 实测输出（截取） | 结论 |
| --- | --- | --- | --- |
| mysql | `docker ps` / `select 1` | 容器 `mysql` Up About an hour，`0.0.0.0:3307->3306/tcp`；`select 1` 返回 `1` | 通过 |
| Elasticsearch | `curl.exe -s http://localhost:9080` | `"cluster_name": "docker-cluster"`，`"number": "8.19.10"`，tagline `You Know, for Search` | 通过 |
| qdrant | `curl.exe -s http://localhost:6333/collections` | `{"collections":[{"name":"data_agent_column"},{"name":"data_agent_metric"}],"status":"ok"}` | 通过 |
| TEI embedding | `curl.exe -s http://localhost:8081/info` | `{"model_id":"/models/bge-large-zh-v1.5","max_input_length":512,"version":"1.8.3"}` | 通过 |

`docker ps` 全量容器：`elasticsearch`(9080→9200)、`neo4j-med`、`embedding`(8081→80)、`mysql`(3307→3306)、`qdrant`(6333-6334)、`ragflow-mysql`、`neo4j-ai`、`ragflow-es-01`。四服务全部 Up。

## 2. 三份版本锁存在且内部 sha 自洽

| 锁文件 | 自身 sha256（实测） |
| --- | --- |
| `eval/B_VERSION_LOCK.json` | `6d1fb0cda95ad854f14daf3a2feda083a0c0d0d2c6afdd10ee63a0dbb94462d1` |
| `eval/C_VERSION_LOCK.json` | `865b0f4d38597b994716ed37af0572cc01efb82dc54e84133e9f21f99036ca17` |
| `eval/C5_VERSION_LOCK.json` | `d996444488807c13f0272a973a9eaebbb17bddf65d775c3fefc757f3383d0e14` |

抽查关键文件（实际 sha256 vs 锁内记录）：

| 文件 | 实际 sha256 | 锁内记录 | 一致 |
| --- | --- | --- | --- |
| `eval/dataset/nl2sql_C5.jsonl` | `80f937d7c136fb6a2a9bfedb3749a595b7d27bcfe8ce45d43460dcb61432b30c` | C5 锁 `80f937d7…b30c` | 是 |
| `eval/split_C5_dev_holdout.json` | `075573fd0c7b3b7e5523b308a0052c7d9e96f3ec59285be030085a3da9f30514` | C5 锁 `075573fd…0514` | 是 |
| `eval/C5_HOLDOUT_PROTOCOL.md` | `b4579807e7e86dc1c4d02d3a73dddba4a59b524f58f953a7b98aec0ec6ed3244` | C5 锁 `b4579807…3244` | 是 |
| `prompts/behavior_router.prompt` | `43c88063763e1afc087247cbd648ed4a0275a3a2780300dc7c1286c82fc2a687` | C5 锁 `43c88063…a687` | 是 |
| `prompts/generate_sql.prompt` | `56f4c198fcc93a43092e2a881ed2a3494e6e332c8c2cc1a17273c059fcf8062a` | C5 锁 `56f4c198…062a` | 是 |
| `conf/app_config.yaml` | `49e186d9f817a01eac830addbb91b605943e84dfdd5acc6525eb88d12677ee7b` | C5 锁同值 | 是 |
| `eval/run_eval_C5.py` | `3c6e46f4c00736faee6ca72a15aec95d85645a499a8c4c4816ab1a143e91ff35` | C5 锁同值 | 是 |

交叉引用：C5 锁 `frozen_references.c_version_lock` = `865b0f4d…ca17`（与 C 锁实际一致）；`b_version_lock` = `6d1fb0cd…62d1`（与 B 锁实际一致）。

C5 锁 `behavior_code` 区块（C5-3 时点快照）6 项实际 sha 全部与锁内一致：

| 文件 | 实际 sha256 |
| --- | --- |
| `app/agent/nodes/behavior_router.py` | `41c68871fb2166b9438c397fdad4e47183ba0dbf0cc2bba387220edbe85930ca` |
| `app/agent/nodes/no_data_check.py` | `4e2213815a31b24fe136adc90afe7cb744d89d8874178c59946d712ccdd10038` |
| `app/agent/nodes/sql_output_guard.py` | `1801a8f8a6681756491696a50ade472c5fe13dc823f8bdda7a390fa400d63742` |
| `app/agent/nodes/generate_sql.py` | `a8ac0549fb7d298f9eac3ec07854ff3bc603527ad690b6ed8ff6e82816755697` |
| `app/agent/graph.py` | `2b250c7571dc072f701a5f1bdd77bc14fb7b82baf96f5f49065e8b1a689f61ea` |
| `app/agent/state.py` | `69b6561cf3ecbc232b370f6dd700432b1daae2f0b822a37fe759b0a8faf90aa0` |

## 3. C5 holdout30 只读证据

| 文件 | mtime | sha256（前 8 + 后 4） | 锁内比对 |
| --- | --- | --- | --- |
| `eval/dataset/nl2sql_C5.jsonl` | 2026-10-29 10:54:42 | `80f937d7…b30c` | = 锁 `80f937d7…b30c` |
| `eval/split_C5_dev_holdout.json` | 2026-10-29 10:56:30 | `075573fd…0514` | = 锁 `075573fd…0514` |
| `eval/C5_HOLDOUT_PROTOCOL.md` | 2026-10-29 11:41:00 | `b4579807…3244` | = 锁 `b4579807…3244` |
| `eval/reports/c5_holdout_20261029_114138.json` | 2026-10-29 11:41:38 | `5e163f79…979d` | = 锁同值 |
| `eval/reports/c5_holdout_20261029_114138.md` | 2026-10-29 11:41:38 | `728b1cc9…9eba` | = 锁同值 |
| `4_eval/C5_Holdout验收报告.md` | 2026-10-29 11:46:24 | `50871a8b…38af` | 锁内仅记录路径 |

`eval/split_C5_dev_holdout.sha256` 内容为 `075573fd0c7b3b7e5523b308a0052c7d9e96f3ec59285be030085a3da9f30514  split_C5_dev_holdout.json`，与 split 实测 sha 一致。

## 4. holdout 运行次数

- `eval/reports/` 下 `c5_holdout*` 文件总数 = **2**（json 1 份 + md 1 份），仅一组 `c5_holdout_20261029_114138`。
- `c5_holdout_20261029_114138.json` 的 `meta` 实测值：
  - `meta.holdout_run` = `true`
  - `meta.c5_holdout_run` = `true`
  - `meta.selected_count` = `30`
  - `meta.split` = `C5_holdout30`
  - `meta.dataset_sha256` = `80f937d7…b30c`；`meta.split_sha256` = `075573fd…0514`
- `C5_VERSION_LOCK.json` 记录 `c5_holdout_runs_total = 1`、`c5_holdout_run = true`。
- 结论：无第二组 holdout 运行。

## 5. 工作区状态（非 git 仓库，以 mtime 清单为准）

**非 git 仓库，无法用 git diff；以 mtime 清单为准。** 最近修改（Top 20，反向时间序）：

| 目录 | 文件 | LastWriteTime |
| --- | --- | --- |
| `app/agent/nodes` | `behavior_router.py` | 2026-10-29 11:17:25 |
| `app/agent/nodes` | `generate_sql.py` | 2026-10-29 11:14:52 |
| `app/agent/nodes` | `sql_output_guard.py` | 2026-10-29 11:14:39 |
| `app/agent/nodes` | `no_data_check.py` | 2026-10-29 11:14:34 |
| `app/agent` | `graph.py` | 2026-10-29 11:15:11 |
| `app/agent` | `state.py` | 2026-10-29 11:12:56 |
| `app/agent` | `sql_column_guard.py` | 2026-10-28 22:27:23 |
| `app/agent/nodes` | `merge_retrieved_info.py` | 2026-10-28 22:15:06 |
| `app/agent/nodes` | `correct_sql.py` | 2026-10-28 20:37:07 |
| `app/agent/nodes` | `metric_recall.py` | 2026-10-28 20:36:55 |
| `app/agent/nodes` | `filter_metric_info.py` | 2026-10-28 20:04:51 |
| `app/agent/nodes` | `filter_table_info.py` | 2026-10-28 20:04:47 |
| `prompts` | `behavior_router.prompt` | 2026-10-29 11:14:25 |
| `prompts` | `generate_sql.prompt` | 2026-10-28 22:11:08 |
| `prompts` | `correct_sql.prompt` | 2026-10-28 20:37:20 |
| `eval` | `C5_VERSION_LOCK.json` | 2026-10-29 11:47:57 |
| `eval` | `D1_BEHAVIOR_DELIVERY.md` | 2026-10-29 11:45:29 |
| `eval` | `reports/c5_holdout_20261029_114138.json` | 2026-10-29 11:41:38 |
| `eval` | `reports/c5_holdout_20261029_114138.md` | 2026-10-29 11:41:38 |
| `eval` | `C5_HOLDOUT_PROTOCOL.md` | 2026-10-29 11:41:00 |

判断：以上改动时间均落在 C5-1…C5-4 阶段（10-28 22:27 ~ 10-29 11:47），内容与 C5 锁 `behavior_code` / `eval_code` / `holdout` 区块一致；**未发现 D0 阶段的未知改动**（11:48 之后 eval/ 无新增业务文件；`4_eval/C5_行为层总结.md` 11:48:35 为 C5 收口报告）。

## 6. D0 是否已部分执行

| 资产 | 预期 | 实测 | 说明 |
| --- | --- | --- | --- |
| `eval/D0_BOOT_CHECK.md` | 不存在 | 不存在（本次创建） | — |
| `eval/D0_FIX_PROTOCOL.md` | 不存在 | 不存在 | — |
| `eval/D0_NO_DATA_FIX.md` | 不存在 | 不存在 | — |
| `eval/D0_CLARIFY_FIX.md` | 不存在 | 不存在 | — |
| `eval/D0_ROUND1_LOCK.json` | 不存在 | 不存在（本次创建） | — |
| `eval/probes/` | 不存在 | **存在** | 内含 `column_guard_probe.jsonl`（mtime 2026-10-28 18:17 前后，属 B1 阶段资产），**非 D0 产物**；如实登记，不覆盖 |
| `app/agent/entity_values.py` | 不存在 | 不存在 | — |
| `app/agent/nodes/sql_value_binding_guard.py` | 不存在 | 不存在 | — |

## 7. 结论

**第 0 步结论：通过**

- 阻断项：无。
- 需注意项：`eval/probes/` 目录已存在（B1 遗留 `column_guard_probe.jsonl`），D0 探针文件新增时不得覆盖/删除该文件；C5 锁 `behavior_code` 为 C5-3 时点快照，D0 改码后该区块不更新，属预期。
