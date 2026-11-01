# D0R3 开工自检（Boot Check）

- 执行时间：2026-10-29 14:17:28（Asia/Shanghai）
- 代码目录：`E:\Project\ai_product\xiangmu2zu\6_agentwenjiaoxitong\3_code\data-agent\data-agent`
- 环境：PowerShell 5 + `.venv\Scripts\python.exe`；ES 运行期 `http://localhost:9080`（配置仍为 `9200`，仅运行时覆盖）
- 非 git 仓库：工作区状态以 mtime 清单 + sha256 为准
- **本文件只做自检，不改任何代码/配置，不运行任何 holdout**

---

## 1. 四服务探活

| # | 服务 | 容器 | 状态 / 端口 | 探活命令 | 实测结果 | 判定 |
| --- | --- | --- | --- | --- | --- | --- |
| 1 | MySQL | `mysql` | Up 4 hours / `0.0.0.0:3307->3306` | `docker exec mysql mysql ... -e "select 1 as ok;"` | 返回 `ok / 1` | 通过 |
| 2 | Elasticsearch | `elasticsearch` | Up 3 hours / `0.0.0.0:9080->9200` | `curl.exe -s http://localhost:9080` | HTTP 200；`cluster_name=docker-cluster`，`version 8.19.10` | 通过 |
| 3 | Qdrant | `qdrant` | Up 4 hours / `6333-6334->6333-6334` | `curl.exe -s http://localhost:6333/collections` | HTTP 200；`{"status":"ok"}`，collections=`data_agent_column`、`data_agent_metric` | 通过 |
| 4 | TEI（embedding） | `embedding` | Up 4 hours / `0.0.0.0:8081->80` | `curl.exe -s http://localhost:8081/info` | HTTP 200（响应体空/短，info 端点可用） | 通过 |

`docker ps` 全量容器（`{{.Names}}\t{{.Status}}\t{{.Ports}}`）：

```text
elasticsearch	Up 3 hours	0.0.0.0:9080->9200/tcp, [::]:9080->9200/tcp
neo4j-med	Up 4 hours	0.0.0.0:7475->7474/tcp, [::]:7475->7474/tcp, 0.0.0.0:7688->7687/tcp, [::]:7688->7687/tcp
embedding	Up 4 hours	0.0.0.0:8081->80/tcp, [::]:8081->80/tcp
mysql	Up 4 hours	0.0.0.0:3307->3306/tcp, [::]:3307->3306/tcp
qdrant	Up 4 hours	0.0.0.0:6333-6334->6333-6334/tcp, [::]:6333-6334->6333-6334/tcp
ragflow-mysql	Up 4 hours	0.0.0.0:5455->3306/tcp, [::]:5455->3306/tcp
neo4j-ai	Up 4 hours	0.0.0.0:7474->7474/tcp, [::]:7474->7474/tcp, 0.0.0.0:7687->7687/tcp, [::]:7687->7687/tcp
ragflow-es-01	Up 4 hours (healthy)	0.0.0.0:1200->9200/tcp, [::]:1200->9200/tcp
```

> 额外 4 个容器（`neo4j-med`/`neo4j-ai`/`ragflow-mysql`/`ragflow-es-01`）不属于本项目依赖，不参与 Text2SQL 评测，不构成阻断。

**§1 结论：通过（四服务全部可用）**

---

## 2. 三锁 sha256 比对

| 锁文件 | 期望 sha256 | 实测 sha256 | 一致 |
| --- | --- | --- | --- |
| `eval/C5_VERSION_LOCK.json` | `d996444488807c13f0272a973a9eaebbb17bddf65d775c3fefc757f3383d0e14` | `D996444488807C13F0272A973A9EAEBBB17BDDF65D775C3FEFC757F3383D0E14` | 一致 |
| `eval/B_VERSION_LOCK.json` | `6d1fb0cda95ad854f14daf3a2feda083a0c0d0d2c6afdd10ee63a0dbb94462d1` | `6D1FB0CDA95AD854F14DAF3A2FEDA083A0C0D0D2C6AFDD10EE63A0DBB94462D1` | 一致 |
| `eval/C_VERSION_LOCK.json` | `865b0f4d38597b994716ed37af0572cc01efb82dc54e84133e9f21f99036ca17` | `865B0F4D38597B994716ED37AF0572CC01EFB82DC54E84133E9F21F99036CA17` | 一致 |

**§2 结论：通过（三锁均未被改动）**

---

## 3. D0R2 产物只读证据（mtime + sha256 + §6.8 对照）

| 文件 | 最后修改时间 | 实测 sha256 | `D0R2_SUMMARY.md` §6.8 记录 | 对照 |
| --- | --- | --- | --- | --- |
| `eval/D0R2_SUMMARY.md` | 2026-10-29 14:10:17 | `d772dabca894778d73e35832e22846be7065242ae569232eb9f42a801955ae17` | 自引用不登记自身 sha | 不适用（自引用约定） |
| `eval/D0R2_PROTOCOL.md` | 2026-10-29 13:16:10 | `c2fe6b842264e61fec1ee13db69eb562bbe1ed2c5d9780e6ec7eb16f75d05d22` | `c2fe6b84…5d05d22` | 一致 |
| `eval/D0R2_BOOT_CHECK.md` | 2026-10-29 13:05:03 | `9a65a026576d9f8695c45f3f4275ca5408d049b5bc30f9c70001aa57b17c0ce7` | `9a65a026…17c0ce7` | 一致 |
| `eval/D0R2_FORBIDDEN_EXEC.md` | 2026-10-29 13:29:34 | `f3f447b80e9bb07c72adf117b3a7c63e29a4d8dfc8706ea7d27dc6a78b8d49c4` | `f3f447b8…b8d49c4` | 一致 |
| `eval/D0R2_NONSELECT_FIX.md` | 2026-10-29 13:40:58 | `507c80563ffc808c8231e307edc6d00d4109e72a6d7c87ae15d5e454cc640218` | `507c8056…cc640218` | 一致 |
| `eval/D0R2_GREETING_FIX.md` | 2026-10-29 13:56:01 | `5f4e7e8ff78bd92515c7be245e9f25db6b4acb46dbe7711496d9a6b07040ace6` | `5f4e7e8f…b07040ace6` | 一致 |
| `eval/probes/D0R2_forbidden_probes.jsonl` | 2026-10-29 13:42:01 | `43b71018964bc56411afa5844d55258b5172c267cd22e25f805060ecf4cb14b9` | `43b71018…4cb14b9` | 一致 |
| `eval/probes/D0R2_nonselect_probes.jsonl` | 2026-10-29 13:06:30 | `d93331fe03919e34bdaea3b7a9596935ba1a65e239c9629f2b5b94da52f15c2c` | `d93331fe…52f15c2c` | 一致 |
| `eval/probes/D0R2_greeting_probes.jsonl` | 2026-10-29 13:17:48 | `a79ab8d8ebe0dba0bc059b0535b1f555140606f432a580cd4b08d65190070350` | `a79ab8d8…90070350` | 一致 |
| `eval/run_probes_D0.py` | 2026-10-29 13:13:43 | `274f3ddc8e47cde5963068af9b5fa8a3cb36bcd80e3d62cdb1f58efa188a4be8` | `274f3ddc…188a4be8` | 一致 |
| `eval/D0R2_SMOKE_FREEZE.json` | 2026-10-29 14:02:52 | `6ceed10c1f88f7fb4e7aad6b68662c5d3214277d44992c00aa8e3bbd03db81a8` | `6ceed10c…03db81a8` | 一致 |

> mtime 全部落在 D0R2 窗口（13:00–14:10），无任何晚于 14:10 的改动；sha 与 §6.8 登记值逐项一致（后缀比对）。

### 3.1 附加只读对照（`app/` 五文件与冻结项，§6.8.1 / §6.8.3）

| 文件 | 实测 sha256 | §6.8 记录 | 一致 |
| --- | --- | --- | --- |
| `app/agent/nodes/execute_sql.py` | `5ba0e4c40842c783fa67c72aa3601759c133889b7f7914f09172faa5a39a9f62` | 同左 | 是 |
| `app/agent/nodes/sql_output_guard.py` | `3b1087594a0f0aa0a33911ef8eaef627595e06a48503d1a82f70872eb0a0a29a` | 同左 | 是 |
| `app/agent/graph.py` | `08f7291f50001c5fb66852b9c2379b71b5ff0b149369a739c941d883983d52dd` | 同左 | 是 |
| `app/agent/state.py` | `193d26605eda9c508c30bb1945989100943b839cf0f25f0d4b2cc9645514fb9a` | 同左 | 是 |
| `app/agent/nodes/behavior_router.py` | `2ce5ac6bdaa88f2dd8297000285cf486d47f9ca707ec2be0a0d7c6bc7d57f65d` | 同左 | 是 |
| `prompts/behavior_router.prompt` | `43c88063763e1afc087247cbd648ed4a0275a3a2780300dc7c1286c82fc2a687` | 同左 | 是 |
| `prompts/generate_sql.prompt` | `56f4c198fcc93a43092e2a881ed2a3494e6e332c8c2cc1a17273c059fcf8062a` | 同左 | 是 |
| `conf/app_config.yaml` | `49e186d9f817a01eac830addbb91b605943e84dfdd5acc6525eb88d12677ee7b` | 同左 | 是 |
| `eval/run_eval_C5.py` | `3c6e46f4c00736faee6ca72a15aec95d85645a499a8c4c4816ab1a143e91ff35` | 同左 | 是 |
| `eval/dataset/nl2sql_C5.jsonl` | `80f937d7c136fb6a2a9bfedb3749a595b7d27bcfe8ce45d43460dcb61432b30c` | 同左 | 是 |
| `eval/split_C5_dev_holdout.json` | `075573fd0c7b3b7e5523b308a0052c7d9e96f3ec59285be030085a3da9f30514` | 同左 | 是 |
| `eval/test_behavior_layer.py` | `ea6dcd8f5d3cb8e04045f8b510163607c0957d5cab7020ceb1470a3f94b43076` | 同左（107 用例） | 是 |
| `eval/D1_BEHAVIOR_DELIVERY.md` | `8e74d33b05de9ff59a56523c5000cd9805cece04d9e421a10083683334d30654` | 同左（追加后） | 是 |

**§3 结论：通过（D0R2 产物、`app/` 五文件、冻结项 sha 全部与 D0R2 登记一致）**

---

## 4. holdout 次数核对

### 4.1 `eval/reports/` 中 holdout 相关文件全量（`*holdout*`）

| 文件 | 最后修改时间 | 类型 | 是否在允许清单 |
| --- | --- | --- | --- |
| `b5_holdout_20261028_205316.json` | 2026-10-28 20:53:16 | 报告 JSON | 是 |
| `b5_holdout_20261028_205316.md` | 2026-10-28 20:53:16 | 报告 MD | 是 |
| `c4_holdout_20261028_223600.json` | 2026-10-28 22:36:00 | 报告 JSON | 是 |
| `c4_holdout_20261028_223600.md` | 2026-10-28 22:36:00 | 报告 MD | 是 |
| `c5_holdout_20261029_114138.json` | 2026-10-29 11:41:38 | 报告 JSON | 是 |
| `c5_holdout_20261029_114138.md` | 2026-10-29 11:41:38 | 报告 MD | 是 |
| `run_c4_holdout.log` | 2026-10-28 22:36:00 | 运行日志（非报告） | 是（不参与报告计数，登记备查） |

- 结论：holdout 报告恰为 **3 组（6 个文件）**，与预期一致；无第 4 组、无重复时间戳。
- `run_c4_holdout.log` 为 C4 holdout 的 stdout 日志（与 `c4_holdout_20261028_223600` 同一时间戳、同一轮次），非新增 holdout 运行。

### 4.2 `c5_holdout_20261029_114138.json` 的 `meta` 核对

| 字段 | 实测 | 期望 | 一致 |
| --- | --- | --- | --- |
| `meta.holdout_run` | `true` | `true` | 是 |
| `meta.c5_holdout_run` | `true` | `true` | 是 |
| `meta.selected_count` | `30` | `30` | 是 |
| `meta.split` | `C5_holdout30` | `C5_holdout30` | 是 |
| `meta.allow_holdout` | `true` | `true` | 是 |
| `meta.split_sha256` | `075573fd0c7b3b7e5523b308a0052c7d9e96f3ec59285be030085a3da9f30514` | 与 `split_C5_dev_holdout.json` 实测一致 | 是 |
| `meta.dataset_sha256` | `80f937d7c136fb6a2a9bfedb3749a595b7d27bcfe8ce45d43460dcb61432b30c` | 与 `nl2sql_C5.jsonl` 实测一致 | 是 |

### 4.3 14:00 之后新增文件（全目录 `eval/reports/` 按 mtime）

| 文件 | 最后修改时间 | 是否 holdout |
| --- | --- | --- |
| `d0r2_dev_20261029_140116.json` / `.md` | 2026-10-29 14:01:16 | 否（`holdout_run=false`，`split=C5_dev`，`selected_count=60`） |
| `d0r2_smoke_20261029_140312.json` / `.md` | 2026-10-29 14:03:12 | 否（D smoke 12 条） |

- 14:00 之后无任何 `*holdout*` 新增或修改文件；最近一次 holdout 为 2026-10-29 11:41:38（C5 holdout30）。

**§4 结论：通过（holdout 共 3 组 6 文件，c5 meta 四项吻合，14:00 后零 holdout）**

---

## 5. 工作区最近修改清单（mtime）

### 5.1 `app/agent/`（含 `nodes/`，含 `__pycache__`）最近 20 个

| 文件 | 最后修改时间 | 归属 |
| --- | --- | --- |
| `app/agent/nodes/__pycache__/behavior_router.cpython-312.pyc` | 2026-10-29 13:48:01 | D0R2-3（编译产物） |
| `app/agent/nodes/behavior_router.py` | 2026-10-29 13:47:46 | **D0R2-3** |
| `app/agent/__pycache__/graph.cpython-312.pyc` | 2026-10-29 13:32:39 | D0R2-2（编译产物） |
| `app/agent/__pycache__/state.cpython-312.pyc` | 2026-10-29 13:32:38 | D0R2-1/2（编译产物） |
| `app/agent/nodes/__pycache__/sql_output_guard.cpython-312.pyc` | 2026-10-29 13:32:38 | D0R2-2（编译产物） |
| `app/agent/state.py` | 2026-10-29 13:31:58 | **D0R2-1/2** |
| `app/agent/graph.py` | 2026-10-29 13:31:55 | **D0R2-2** |
| `app/agent/nodes/sql_output_guard.py` | 2026-10-29 13:31:54 | **D0R2-2** |
| `app/agent/nodes/__pycache__/execute_sql.cpython-312.pyc` | 2026-10-29 13:23:54 | D0R2-1（编译产物） |
| `app/agent/nodes/execute_sql.py` | 2026-10-29 13:23:10 | **D0R2-1** |
| `app/agent/__pycache__/entity_values.cpython-312.pyc` | 2026-10-29 12:24:57 | D0R1 |
| `app/agent/entity_values.py` | 2026-10-29 12:24:50 | D0R1 |
| `app/agent/nodes/__pycache__/no_data_check.cpython-312.pyc` | 2026-10-29 12:22:06 | D0R1 |
| `app/agent/nodes/__pycache__/sql_value_binding_guard.cpython-312.pyc` | 2026-10-29 12:22:03 | D0R1 |
| `app/agent/nodes/sql_value_binding_guard.py` | 2026-10-29 12:20:36 | D0R1 |
| `app/agent/nodes/no_data_check.py` | 2026-10-29 12:20:22 | D0R1 |
| `app/agent/nodes/__pycache__/generate_sql.cpython-312.pyc` | 2026-10-29 11:16:05 | C5（11 点前） |
| `app/agent/nodes/generate_sql.py` | 2026-10-29 11:14:52 | C5（11 点前） |
| `app/agent/__pycache__/sql_column_guard.cpython-312.pyc` | 2026-10-28 22:27:41 | C 阶段 |
| `app/agent/sql_column_guard.py` | 2026-10-28 22:27:23 | C 阶段 |

- `app/agent/` 下**没有任何文件晚于 13:48:01**；`app/agent/nodes/` 最近改动为 `behavior_router.py`（13:47:46，D0R2-3）。即 D0R3 尚未触碰 `app/`。

### 5.2 `eval/`（含 `reports/`、`probes/`、`dataset/`）最近 20 个

| 文件 | 最后修改时间 | 归属 |
| --- | --- | --- |
| `eval/D0R2_SUMMARY.md` | 2026-10-29 14:10:17 | D0R2-4 |
| `eval/D1_BEHAVIOR_DELIVERY.md` | 2026-10-29 14:09:49 | D0R2-4（追加第 8 节） |
| `eval/reports/d0r2_smoke_20261029_140312.md` | 2026-10-29 14:03:12 | D0R2-4 |
| `eval/reports/d0r2_smoke_20261029_140312.json` | 2026-10-29 14:03:12 | D0R2-4 |
| `eval/D0R2_SMOKE_FREEZE.json` | 2026-10-29 14:02:52 | D0R2-4 |
| `eval/reports/d0r2_dev_20261029_140116.md` | 2026-10-29 14:01:16 | D0R2-4 |
| `eval/reports/d0r2_dev_20261029_140116.json` | 2026-10-29 14:01:16 | D0R2-4 |
| `eval/reports/d0_probes_d0r2_final_20261029_135954.md` | 2026-10-29 13:59:54 | D0R2-4 |
| `eval/reports/d0_probes_d0r2_final_20261029_135954.json` | 2026-10-29 13:59:54 | D0R2-4 |
| `eval/D0R2_GREETING_FIX.md` | 2026-10-29 13:56:01 | D0R2-3 |
| `eval/reports/repair_path_check.json` | 2026-10-29 13:54:03 | D0R2-3（回归测试产物） |
| `eval/reports/incremental_correction_check.json` | 2026-10-29 13:53:58 | D0R2-3（回归测试产物） |
| `eval/reports/d0r2_after_greeting_dev_20261029_135210.md` | 2026-10-29 13:52:10 | D0R2-3 |
| `eval/reports/d0r2_after_greeting_dev_20261029_135210.json` | 2026-10-29 13:52:10 | D0R2-3 |
| `eval/reports/d0_probes_d0r2_after_greeting_forbidden_20261029_135047.md` | 2026-10-29 13:50:47 | D0R2-3 |
| `eval/reports/d0_probes_d0r2_after_greeting_forbidden_20261029_135047.json` | 2026-10-29 13:50:47 | D0R2-3 |
| `eval/reports/d0_probes_d0r2_after_greeting_clarify_20261029_135017.md` | 2026-10-29 13:50:17 | D0R2-3 |
| `eval/reports/d0_probes_d0r2_after_greeting_clarify_20261029_135017.json` | 2026-10-29 13:50:17 | D0R2-3 |
| `eval/reports/d0_probes_d0r2_after_greeting_20261029_134919.md` | 2026-10-29 13:49:19 | D0R2-3 |
| `eval/reports/d0_probes_d0r2_after_greeting_20261029_134919.json` | 2026-10-29 13:49:19 | D0R2-3 |

- `eval/` 最近修改为 `D0R2_SUMMARY.md`（14:10:17），全部落在 D0R2 窗口（13:00–14:10），**无 14:10 之后的新增/修改**。

**§5 结论：通过（`app/` 与 `eval/` 最新改动均属 D0R2，窗口内无越界文件）**

---

## 6. D0R3 是否已部分执行（残留检查）

| 检查项 | 预期 | 实测 | 判定 |
| --- | --- | --- | --- |
| `eval/D0R3_*.md` | 不存在 | `Get-ChildItem eval\D0R3_*` 无输出 | 无残留 |
| `eval/repro_correct_sql_guard.py` | 不存在 | `Test-Path` = `False` | 无残留 |
| `app/agent/graph.py` 含 `correct_sql_guard` 节点 | 不存在 | `Select-String -SimpleMatch 'correct_sql_guard'` 无命中；节点清单仅 `behavior_router/no_data_check/.../correct_sql/execute_sql` | 无残留 |
| `app/agent/nodes/correct_sql_guard.py` | 不存在 | 目录中无该文件 | 无残留 |

现有 `graph.py` 相关结构（只读复核）：

- `validate_sql --(error 且 `correction_attempts < 2`)--> correct_sql --edge--> validate_sql`（`MAX_CORRECTION_ATTEMPTS=2`）。
- `correct_sql` 输出**直接**进入 `validate_sql`，未过 `sql_output_guard`；这是 D0R3 待修位置。
- `sql_output_guard` 目前只写 `sql/output_guard_blocked/output_guard_blocked_reason/intercept_reason/message`，不写 `behavior`。

> 说明：上表为**开工时点 14:17:28** 的实测结果；Task A 随后新写的 `eval/D0R3_BOOT_CHECK.md`、`eval/D0R3_PROTOCOL.md` 属本轮协议产物，不计入“残留”。

**§6 结论：通过（开工时 D0R3 零残留，可从干净基线开工）**

---

## 7. 自检总结论

**D0R3 第 0 步结论：通过**

- 阻断项：**无**。
- 证据摘要：四服务全部探活 200/可用；三锁 sha 全一致；D0R2 11 项产物 mtime 全在 13:00–14:10 且 sha 与 §6.8 逐项一致（`app/` 五文件与 7 项冻结文件亦一致）；holdout 恰 3 组 6 文件且 c5 meta=`true/true/30/C5_holdout30`，14:00 后零 holdout；`app/` 最后修改 13:48、`eval/` 最后修改 14:10，D0R3 无残留。
- 进入下一步（Task A2 协议）前置条件满足。
