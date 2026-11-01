# D0R2 开工自检（Task 0）

- 检查时间：2026-10-29 13:02–13:08（Asia/Shanghai）
- 阶段：D0 第二轮 / Task 0（开工自检）
- 代码目录：`E:\Project\ai_product\xiangmu2zu\6_agentwenjiaoxitong\3_code\data-agent\data-agent`
- Python：`.venv\Scripts\python.exe`；PowerShell 5；`PYTHONIOENCODING=utf-8`
- 原则：只读自检；本轮开始前未新增/修改任何 `app/`、`prompts/`、`conf/`、`eval/` 资产

---

## 1. 四服务实测

| 服务 | 检查方式 | 实测结果 | 结论 |
| --- | --- | --- | --- |
| 容器 | `docker ps --format "{{.Names}}\t{{.Status}}\t{{.Ports}}"` | `elasticsearch` Up 2 hours（0.0.0.0:9080->9200）；`embedding` Up 2 hours（8081->80）；`mysql` Up 2 hours（3307->3306）；`qdrant` Up 2 hours（6333-6334）；另有 neo4j-med / ragflow-mysql / neo4j-ai / ragflow-es-01 Up | 通过 |
| MySQL | `docker exec mysql mysql ... -e "select 1 as ok"`（库 `dw`，用户 `atguigu`） | 返回 `ok=1` | 通过 |
| ES | `curl.exe -s http://localhost:9080` | 返回 JSON（ES 根信息，含 `name`/`cluster_name` 等字段） | 通过 |
| Qdrant | `curl.exe -s http://localhost:6333/collections` | `{"result":{"collections":[{"name":"data_agent_column"},{"name":"data_agent_metric"}]},"status":"ok"}` | 通过 |
| TEI | `curl.exe -s http://localhost:8081/info` | `model_id=/models/bge-large-zh-v1.5`，`model_type=embedding`，`max_input_length=512`，`version=1.8.3` | 通过 |

> ES 运行期使用 `--es-url http://localhost:9080`（配置默认 9200，环境差异沿用 C5/D0R1 既有做法，本轮不改配置）。

---

## 2. 三份版本锁 sha256 比对

| 锁文件 | 期望 sha256（任务给定） | 实测 sha256 | 一致 |
| --- | --- | --- | --- |
| `eval/C5_VERSION_LOCK.json` | `d996444488807c13f0272a973a9eaebbb17bddf65d775c3fefc757f3383d0e14` | `d996444488807c13f0272a973a9eaebbb17bddf65d775c3fefc757f3383d0e14` | 是 |
| `eval/B_VERSION_LOCK.json` | `6d1fb0cda95ad854f14daf3a2feda083a0c0d0d2c6afdd10ee63a0dbb94462d1` | `6d1fb0cda95ad854f14daf3a2feda083a0c0d0d2c6afdd10ee63a0dbb94462d1` | 是 |
| `eval/C_VERSION_LOCK.json` | `865b0f4d38597b994716ed37af0572cc01efb82dc54e84133e9f21f99036ca17` | `865b0f4d38597b994716ed37af0572cc01efb82dc54e84133e9f21f99036ca17` | 是 |

---

## 3. D0 第一轮产物只读证据（mtime + sha256）

比对基准：`eval/D0_ROUND1_LOCK.json` 的 `d0_round1_end_sha256`。

| 文件 | LastWriteTime | 实测 sha256 | lock 记录值 | 一致 |
| --- | --- | --- | --- | --- |
| `eval/D0_ROUND1_SUMMARY.md` | 2026-10-29 12:54:16 | `24ae3285fcbb1644fb83bbd7c651e756a92e9d16fb705e01065be6409a30309d` | `24ae3285…0309d` | 是 |
| `eval/D0_NO_DATA_FIX.md` | 2026-10-29 12:29:34 | `48c6981738cd86944b9f86ce0278f005b8291e135ff896e2d5591b26da2dce33` | `48c69817…dce33` | 是 |
| `eval/D0_CLARIFY_FIX.md` | 2026-10-29 12:46:46 | `9bcebc9575cd822396bb08cf2cae04db825d961e371a596ad65a5abe2c7d677e` | `9bcebc95…7d677e` | 是 |
| `eval/probes/D0_no_data_probes.jsonl` | 2026-10-29 12:09:23 | `207d7be4c8b77b561abb521dc20f2e41465f4c13f8e1f498c2fa2a495a685164` | `207d7be4…685164` | 是 |
| `eval/probes/D0_clarify_probes.jsonl` | 2026-10-29 12:09:31 | `abed7cf501a16794662ab48b937d1b1312645d2a1edd5e91d819b433ceb05e9d` | `abed7cf5…ceb05e9d` | 是 |
| `eval/run_probes_D0.py` | 2026-10-29 12:10:22 | `8e755bee5a1a1b9fb2da798179fa034ec4a35485c28bc105367b2307d59f1a74` | `8e755bee…9f1a74` | 是 |

对照组（`d0_round1_end_sha256` 内的冻结项，本轮亦未变）：

| 文件 | 实测 sha256 | 与 D0R1 收口值 |
| --- | --- | --- |
| `app/agent/nodes/sql_output_guard.py` | `1801a8f8a6681756491696a50ade472c5fe13dc823f8bdda7a390fa400d63742` | 一致（= d0_start，零改动） |
| `app/agent/nodes/generate_sql.py` | `a8ac0549fb7d298f9eac3ec07854ff3bc603527ad690b6ed8ff6e82816755697` | 一致（零改动） |
| `app/agent/graph.py` | `0ad104f7eff821922096a16ce30a6e47e196b342dfae4e1e19c3d72822ee22cf` | 一致 |
| `app/agent/state.py` | `3fd4616085d3b6fdcf2089beb850d04ee775377e13fbf829eade9053b88e3189` | 一致 |
| `prompts/behavior_router.prompt` | `43c88063763e1afc087247cbd648ed4a0275a3a2780300dc7c1286c82fc2a687` | 一致（零改动） |
| `prompts/generate_sql.prompt` | `56f4c198fcc93a43092e2a881ed2a3494e6e332c8c2cc1a17273c059fcf8062a` | 一致（零改动） |
| `conf/app_config.yaml` | `49e186d9f817a01eac830addbb91b605943e84dfdd5acc6525eb88d12677ee7b` | 一致（零改动） |
| `eval/run_eval_C5.py` | `3c6e46f4c00736faee6ca72a15aec95d85645a499a8c4c4816ab1a143e91ff35` | 一致（零改动） |
| `eval/dataset/nl2sql_C5.jsonl` | `80f937d7c136fb6a2a9bfedb3749a595b7d27bcfe8ce45d43460dcb61432b30c` | 一致 |
| `eval/split_C5_dev_holdout.json` | `075573fd0c7b3b7e5523b308a0052c7d9e96f3ec59285be030085a3da9f30514` | 一致 |

---

## 4. holdout 次数与三组报告只读证据

`eval/reports/` 下 holdout 报告恰为三组（无第四组、无 `*holdout*` 新文件）：

| 组 | 文件 | mtime | json sha256 |
| --- | --- | --- | --- |
| B5 holdout20 | `b5_holdout_20261028_205316.json/.md` | 2026-10-28 20:53:16 | `650c66f1cbae07e03a7d9f7a83fb916b7f0583d7d7ccaadb09c51f2391f49b46` |
| C4 holdout40 | `c4_holdout_20261028_223600.json/.md` | 2026-10-28 22:36:00 | `778f2d42fbe9fa6ea3ce940579b4ed6bc702121a2f19e8ce34994fed20d65cbe` |
| C5 holdout30 | `c5_holdout_20261029_114138.json/.md` | 2026-10-29 11:41:38 | `5e163f79d7947adb641aef4c19ad2055b23b07c73e143ebc24cb74adaec8979d` |

`c5_holdout_20261029_114138.json` 的 `meta` 核对：

| 字段 | 值 |
| --- | --- |
| `meta.holdout_run` | `true` |
| `meta.c5_holdout_run` | `true` |
| `meta.selected_count` | `30` |
| `meta.split` | `C5_holdout30` |

本轮开始时间为 2026-10-29 13:02，**晚于三组报告 mtime**（最晚 2026-10-29 11:41:38），且本轮全部操作只新增 `eval/` 资产、未跑 holdout，三组报告未被改动。

---

## 5. 工作区状态（mtime 清单，非 git 仓库）

### 5.1 `app/agent/nodes/`（最近 20）

| 文件 | LastWriteTime | 归属 |
| --- | --- | --- |
| `behavior_router.py` | 2026-10-29 12:46:58 | D0R1（12:00–12:51） |
| `sql_value_binding_guard.py` | 2026-10-29 12:20:36 | D0R1（新增） |
| `no_data_check.py` | 2026-10-29 12:20:22 | D0R1 |
| `generate_sql.py` | 2026-10-29 11:14:52 | C5（D0R1 前，零改动） |
| `sql_output_guard.py` | 2026-10-29 11:14:39 | C5（D0R1 前，零改动） |
| `merge_retrieved_info.py` | 2026-10-28 22:15:06 | C 轮 |
| `correct_sql.py` | 2026-10-28 20:37:07 | B4 |
| `metric_recall.py` | 2026-10-28 20:36:55 | B 轮 |
| `filter_metric_info.py` / `filter_table_info.py` / `column_recall.py` / `value_recall.py` | 2026-10-28 20:04 | B3 |
| `validate_sql.py` / `execute_sql.py` / `extract_keywords.py` / `add_context.py` / `__init__.py` | 2026-01-21 及更早 | 原始基线 |

### 5.2 `app/agent/`（最近 20）

| 文件 | LastWriteTime | 归属 |
| --- | --- | --- |
| `entity_values.py` | 2026-10-29 12:24:50 | D0R1（新增） |
| `graph.py` | 2026-10-29 12:20:50 | D0R1 |
| `state.py` | 2026-10-29 12:20:10 | D0R1 |
| `sql_column_guard.py` | 2026-10-28 22:27:23 | B1 |
| `schema_renderer.py` | 2026-10-28 18:56:17 | B 轮 |
| `context.py` / `llm.py` / `__init__.py` | 2026-01-20 及更早 | 原始基线 |

### 5.3 `prompts/`（最近 20）

| 文件 | LastWriteTime | 归属 |
| --- | --- | --- |
| `repair_value_binding.prompt` | 2026-10-29 12:20:39 | D0R1（新增） |
| `behavior_router.prompt` | 2026-10-29 11:14:25 | C5（D0R1 前，零改动） |
| `generate_sql.prompt` | 2026-10-28 22:11:08 | C 轮（D0R1 前，零改动） |
| `correct_sql.prompt` | 2026-10-28 20:37:20 | B4 |
| `generate_sql.prompt.b3.bak` | 2026-10-28 18:47:31 | B3 备份 |
| `repair_sql_columns.prompt` | 2026-10-28 18:42:19 | B1 |
| 其余（plan_sql / filter_* / extend_keywords_for_*） | 2026-01-20 及更早 | 原始基线 |

### 5.4 `eval/`（最近 20）

| 文件 | LastWriteTime | 归属 |
| --- | --- | --- |
| `D0_ROUND1_LOCK.json` | 2026-10-29 12:54:58 | D0R1 |
| `D1_BEHAVIOR_DELIVERY.md` | 2026-10-29 12:54:27 | D0R1 |
| `D0_ROUND1_SUMMARY.md` | 2026-10-29 12:54:16 | D0R1 |
| `D0_CLARIFY_FIX.md` | 2026-10-29 12:46:46 | D0R1 |
| `test_behavior_layer.py` | 2026-10-29 12:41:39 | D0R1 |
| `repro_clarify_overtrigger.py` | 2026-10-29 12:37:39 | D0R1 |
| `D0_NO_DATA_FIX.md` | 2026-10-29 12:29:34 | D0R1 |
| `repro_no_data_binding.py` | 2026-10-29 12:27:42 | D0R1 |
| `make_d0_subset.py` | 2026-10-29 12:10:38 | D0R1 |
| `run_probes_D0.py` | 2026-10-29 12:10:22 | D0R1 |
| `D0_FIX_PROTOCOL.md` | 2026-10-29 12:09:07 | D0R1 |
| `D0_BOOT_CHECK.md` | 2026-10-29 12:07:51 | D0R1 |
| `C5_VERSION_LOCK.json` | 2026-10-29 11:47:57 | C5 |
| `C5_HOLDOUT_PROTOCOL.md` | 2026-10-29 11:41:00 | C5 |
| `run_eval_C5.py` | 2026-10-29 11:37:00 | C5（本轮冻结） |
| `C5_ANNOTATION_SPEC.md` | 2026-10-29 11:23:34 | C5 |
| `smoke_C5_behavior.py` | 2026-10-29 11:18:40 | C5 |
| `validate_dataset_C5.py` | 2026-10-29 10:59:26 | C5 |
| `C5_review_round1.md` | 2026-10-29 10:58:32 | C5 |
| `check_C5_does_not_touch_C4.py` | 2026-10-29 10:57:30 | C5 |

> 归属判定：`12:00–12:51` 内的文件记为 D0R1（本轮 D0R2 开始前已存在）；11:xx 及更早记为 C5/B/C 轮资产；2026-01 为原始基线。

---

## 6. D0R2 是否已部分执行

| 检查项 | 期望 | 实测 | 处置 |
| --- | --- | --- | --- |
| `eval/D0R2_*`（递归） | 不存在 | 无匹配 | 从零开始，不覆盖任何既有文件 |
| `eval/probes/D0R2_*` | 不存在 | 无匹配 | 同上 |
| `app/agent/state.py` 中 `forbidden_execution_attempts` | 不存在（或旧值） | 不存在 | 记录：需在改码阶段新增 |
| `app/agent/state.py` 中 `output_guard_blocked` | 不存在（或旧值） | 不存在 | 记录：需在改码阶段新增 |
| `app/agent/`、`app/agent/nodes/` 全量 grep 上述两键 | 无 | 无匹配 | 确认无历史实现残留 |

---

## 7. 结论

**D0R2 第 0 步结论：通过**

- 四服务全部可用；三份版本锁 sha 与任务给定值**逐位一致**；D0R1 六件产物 mtime 与 sha256 与 `D0_ROUND1_LOCK.json` 的 `d0_round1_end_sha256` **全部一致**；`sql_output_guard.py`/`generate_sql.py`/两个 prompt/`app_config.yaml`/`run_eval_C5.py`/C5 数据集与 split 与 D0R1 收口值一致（本轮尚未改动）。
- holdout 报告恰为 B5/C4/C5 三组，C5 `meta` 为 `holdout_run=true / c5_holdout_run=true / selected_count=30 / split=C5_holdout30`；三组 mtime 均早于本轮开始时间（13:02），未被改动。
- D0R2 无任何残留产物，`state.py` 无 `forbidden_execution_attempts` / `output_guard_blocked`。

阻断项：无。可进入 Task 1。

> 声明：本文件只读自检，未运行 holdout，未修改 `app/`、`prompts/`、`conf/`、`eval/run_eval_C5.py`、B/C/C5 版本锁、C5 数据集/split/协议、任何 holdout 报告。
