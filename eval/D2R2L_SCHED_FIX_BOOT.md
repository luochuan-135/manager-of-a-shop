# D2R2L 调度配置改造：开工自检（步骤 1）

- 自检时刻：**2026-10-29 17:51–17:53（星期四，Asia/Shanghai）**
- 门限时刻：**2026-10-30 10:00:00**
- 代码目录：`E:\Project\ai_product\xiangmu2zu\6_agentwenjiaoxitong\3_code\data-agent\data-agent`
- 解释器：`.venv\Scripts\python.exe`
- Shell：PowerShell 5.1（**不使用 `??`**）
- **当前会话非管理员**：`LAPTOP-C92D47CN\luochuan`，`IsInRole(Administrator) = False`

---

## 1. 时点判定（精确到分钟）

| 项 | 值 |
| --- | --- |
| 当前系统时间 | **2026-10-29 17:53**（首次取证 17:51:10） |
| 定时任务应触发时间 | `2026-10-30 10:00:00` |
| `now < 2026-10-30 10:00` | **True** |
| 距触发 | 约 **16 小时 07 分** |

**结论：未到 10-30 10:00。本轮禁止判定“10-30 是否漏跑”；本轮所有 `/run`、`-DryRun` 结果均只能记为“手动触发/同口径自检”，不得当作自然触发证据。**

## 2. 四服务健康

| 服务 | 实测证据 | 结论 |
| --- | --- | --- |
| Docker 容器 | `docker ps`：mysql / elasticsearch / qdrant / embedding 均 `Up 7 hours`，端口 `3307` / `9080` / `6333-6334` / `8081` 已映射 | 通过 |
| MySQL | 容器内 `mysqladmin` 可通；**宿主 TCP 用 `asyncmy` 连 `127.0.0.1:3307`（atguigu/配置密码）执行 `select 1` → `(1,)`** | 通过 |
| Elasticsearch | `GET http://localhost:9080` → **HTTP 200**；`/_cluster/health` → `status=yellow`、`cluster_name=docker-cluster`（单节点 yellow 属正常） | 通过 |
| Qdrant | `GET http://localhost:6333/healthz` → `healthz check passed`；`/collections` → `data_agent_column, data_agent_metric` | 通过 |
| TEI embedding | `GET http://localhost:8081/health` → 200；`/info` → `model_id=/models/bge-large-zh-v1.5` | 通过 |

> 备注（口径澄清）：容器内 `mysql -uroot` 与 `-uatguigu` 直连被拒（`1045`），是**容器内账号 host 授权范围**问题；**宿主 `127.0.0.1:3307` 用应用配置凭据可正常 `select 1`**，与 Day1 门禁实际跑通一致。本轮**不动容器配置**。

## 3. 三份版本锁 sha256

| 文件 | 实测 sha256 | 期望 | 结论 |
| --- | --- | --- | --- |
| `eval/C5_VERSION_LOCK.json` | `D996444488807C13F0272A973A9EAEBBB17BDDF65D775C3FEFC757F3383D0E14` | `d9964444…0e14` | **一致** |
| `eval/B_VERSION_LOCK.json` | `6D1FB0CDA95AD854F14DAF3A2FEDA083A0C0D0D2C6AFDD10EE63A0DBB94462D1` | `6d1fb0cd…62d1` | **一致** |
| `eval/C_VERSION_LOCK.json` | `865B0F4D38597B994716ED37AF0572CC01EFB82DC54E84133E9F21F99036CA17` | `865b0f4d…ca17` | **一致** |

## 4. 调度资产 mtime + sha256（改造前基线）

| 文件 | mtime | sha256 |
| --- | --- | --- |
| `eval/schedule/run_daily_gate.ps1` | 2026-10-29 17:34:29 | `9827A24BDD242E11C2898D3594464D84CDDA85FA8B6EB2112B343AC8C88A2EAA` |
| `eval/schedule/daily_gate_task.xml` | 2026-10-29 17:31:59 | `2A9250328575AFF5649E4714C1B085251A8EFC1D366749AE9272AC3C7937B962` |
| `eval/schedule/daily_gate.cron` | 2026-10-29 17:31:02 | `4C4BF3C3D23289230AD941F3E16394105E0AE640DC3FBB6235E8A7C3BA088959` |
| `eval/schedule/README.md` | 2026-10-29 17:31:48 | `6A47325E1D688224B39F1971365DDF0F17FF6C3DA9228045BC08D283A3F0A9F4` |
| `eval/D2R2L_SCHEDULE.md` | 2026-10-29 17:35:52 | `316AEC590CA07F80A67376A98AC97B1D79C2849335D7DFCEB8A3C7801046BC99` |
| `eval/D2R2L_SCHEDULE_CHECK.md` | 2026-10-29 17:42:19 | `B8D4FC6D98C97B097E45B59240DF54A9BE3690E81C34D7B21F44BF9CCC2BC6C2` |
| `eval/D2R2L_NEXTDAY_CHECKLIST.md` | 2026-10-29 17:42:42 | `7D44257FD070DE8A8F4C3E0643DC30643B58BCC90130BCF4B2F953A626F50484` |
| `eval/reports/D2R2L_DAYS.json` | 2026-10-29 17:28:43 | `27D46532E0D3A3F3B4203034D6EDACE66C87B3B2ACCB0CD8CCFAA7DE92420F5C` |

- 台账内容：`window=D2R2L`，`days` **仅 1 条**（`n=1, date=2026-10-29, tag=D2R2L_DAY1, verdict=green, exit=0`），**无 `scheduled_date` / `triggered_by` / `counts_toward_window` 字段**（旧 Day1 记录，确认需按 `date` 回退）。
- `eval/reports/` 无 `D2R2L_DAY2_*` / `D2R2L_DAY3_*`。
- 日志目录 `eval/reports/schedule/` 仅 `daily_gate_20261029.log`（mtime 17:35:17）；**`eval/schedule/logs/` 不存在**（日志口径统一为前者）。

## 5. holdout 三组 mtime / 新增检查

| 文件 | mtime | 大小 |
| --- | --- | --- |
| `eval/split_dev30_holdout20.json` | 2026-10-28 17:56:39 | 2049 |
| `eval/split_C_dev80_holdout40.json` | 2026-10-28 21:37:43 | 5797 |
| `eval/split_C5_dev_holdout.json` | 2026-10-29 10:56:30 | 5477 |
| 对应三个 `.sha256` | 与 `.json` 同 mtime | 92–95 |

- `eval/reports/` holdout 报告仍为三组 6 文件 + `run_c4_holdout.log`：`b5_holdout_20261028_205316`、`c4_holdout_20261028_223600`、`c5_holdout_20261029_114138`；**17:07 之后无任何新增 `*holdout*`**。
- 结论：**holdout 零运行，本轮也不得运行。**

## 6. 工作区状态

- **非 git 仓库**（无 `.git`），以 mtime 为唯一基线。
- `eval/schedule/` 最近 mtime：`run_daily_gate.ps1` 17:34、`daily_gate_task.xml` 17:31、`README.md` 17:31、`daily_gate.cron` 17:31 —— 与上一轮交付记录一致，**本轮改造前无他人改动**。
- `eval/` 最近 mtime：`D2R2L_NEXTDAY_CHECKLIST.md` 17:42:42、`D2R2L_SCHEDULE_CHECK.md` 17:42:19、`D2R2L_SCHEDULE_CHECK_BOOT.md` 17:41:43、`D2R2L_3DAYS_SUMMARY.md` 17:36:05、`D2R2L_SCHEDULE.md` 17:35:52。
- 本轮预计只触碰：`eval/schedule/`（脚本/XML/测试/README/CHANGELOG）与 `eval/` 下 D2R2L 文档。

## 7. 权限确认与 ONLOGON XML 导入可行性

- **当前非管理员**（实测 `IsAdmin=False`），本轮**不提权、不改系统策略**。
- 已知实测证据：主任务 `Text2SQL_DailyGate` 于 2026-10-29 17:31 **以 XML 导入方式在非管理员会话注册成功**（`SUCCESS: ... successfully been created`，见 `eval/D2R2L_SCHEDULE.md` §1），其 `<Principal>` 为 `InteractiveToken` + `LeastPrivilege` + 当前用户。
- **ONLOGON（`<LogonTrigger>`）用 XML 导入是否可行：未测试**。技术上与主任务同属“当前用户 + InteractiveToken + LeastPrivilege”的按需/登录触发，预期权限路径一致；**若注册失败，如实记录错误码并停止，不绕过**（见步骤 6）。
- 本轮所有 `schtasks /create` 均记录原始输出与 `$LASTEXITCODE`。

## 8. 常数与契约基线（改造动工前）

| 项 | 现状 |
| --- | --- |
| 去重键 | `days[].date == 今天`（**无 `scheduled_date`**） |
| 窗口计数 | `days.Count >= 3`（**按记录条数，不按不同日期**） |
| 编号 | `n = days.Count + 1` |
| 并发锁 | **无** |
| 台账字段 | `n / date / tag / report / verdict / exit` |
| 退出码 | 0 跳过或绿、门禁非 0 透传（1 红）、2 脚本异常 |
| 登录补偿 | **无 ONLOGON 任务** |

## 9. 结论

**开工自检结论：通过（风险检查模式）**

- 四服务全部可达；三锁 sha 与期望一致；调度资产 mtime/sha 与本轮基线对齐；holdout 零运行；台账仍 1 条且为旧格式（需兼容回退）。
- 时点 **2026-10-29 17:53 < 2026-10-30 10:00** → 本轮不判定漏跑，`Last Result=0` 一律注明“手动 `/run`”。
- 允许进入步骤 2（协议）→ 步骤 3（先改去重）→ 步骤 6（后做 ONLOGON）。
