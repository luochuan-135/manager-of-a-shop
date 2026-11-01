# Day2 翻车救援（2026-10-30）：环境未就绪误报 → 作废 + 前置检查 + 重跑 green

> 状态：**已完成闭环**。Day2 的 10:14:13 red 已作废（`invalidated=true`），
> Day2-FIX 于 2026-10-30 11:11:58 重跑 **green / exit 0**，窗口推进到 **2/3 有效天**。
> 报告与台账只增不改，原始红报告保留作审计证据。

## 1. 事故时间线

| 时间（Asia/Shanghai） | 事件 |
| --- | --- |
| 2026-10-30 10:09:50 | 机器开机 |
| 2026-10-30 10:10 | 主任务 `Text2SQL_DailyGate` 因 XML `StartWhenAvailable=true` **立即补跑**（错过 10:00 的场次），门禁实际启动 10:10:19 |
| 2026-10-30 10:13:51 | **Docker Desktop 才启动**，MySQL/ES/Qdrant/TEI 容器均未就绪 |
| 2026-10-30 10:14:13 | 门禁落盘 `eval/reports/D2R2L_DAY2_20261030_101413.json`：`verdict=red`、`exit=1`；台账随即写入该条（`counts_toward_window=true`、`verdict=red`） |
| 2026-10-30 10:16:30 | 同 `scheduled_date` 再次触发被去重：`已有记录(tag=D2R2L_DAY2) → 去重 exit 0`（不跑门禁） |
| 2026-10-30 10:37:31 | **作废该条**：`invalidated=true`、`reason=environment_not_ready_invalid`、`counts_toward_window=false` |
| 2026-10-30 10:41:35 | 改造后包装器首次实跑前置检查：`6333(HTTP /collections)；8081(HTTP /info)；9080(HTTP /) → exit 2`（未写台账），证明“TCP 通 ≠ 服务就绪” |
| 2026-10-30 ~10:42–11:09 | 环境恢复：Docker Desktop 曾退出 → `wsl --shutdown` → 重启 Docker Desktop 并等待引擎/容器就绪 |
| 2026-10-30 11:09:37 | Day2-FIX 正式重跑启动：`环境就绪（耗时 0s，第 1 次检查通过）` |
| 2026-10-30 11:11:58 | 门禁完成：`verdict=green`、`exit=0`，台账追加 `D2R2L_DAY2_FIX`（`counts_toward_window=true`、`invalidated=false`） |

## 2. 根因

- **直接原因**：任务在容器未就绪时执行，smoke/探针大面积 `execution_error`
  （`WinError 1225`（连接被拒绝）/ `ClientConnectorError`）。
- **判红证据**（报告原文）：`smoke 失败 8/12：C5B003, C5B009, C5B033, C5B038, Q007, Q020, Q002, Q017`，
  `canary 探针执行错误` 等——全部指向“连不上服务”，**不是 SQL 业务缺陷**。
- **触发原因**：`StartWhenAvailable=true` 让“错过的 10:00 场次”在开机后立即补跑，
  而开机后 Docker Desktop 启动更慢（10:09:50 开机 → 10:13:51 Docker 才启动），
  于是“补跑”必然撞上“服务未就绪”。
- **机制原因**：包装器只在“去重/窗口/锁”层面做了保护，**没有任何服务就绪检查**，
  于是离线环境照样跑门禁、照样写台账，把“环境红”写成了“Day2 红”。

## 3. 处置

### 3.1 作废记录（不改报告文件）

台账 `eval/reports/D2R2L_DAYS.json` 对该条**只追加字段、不改已有值**：

```json
{
    "n":  2,
    "scheduled_date":  "2026-10-30",
    "run_date":  "2026-10-30",
    "tag":  "D2R2L_DAY2",
    "report":  "eval/reports/D2R2L_DAY2_20261030_101413.json",
    "verdict":  "red",
    "exit":  1,
    "triggered_by":  "scheduled",
    "reason":  "environment_not_ready_invalid",
    "counts_toward_window":  false,
    "invalidated":  true,
    "invalidated_reason":  "environment_not_ready_invalid",
    "invalidated_at":  "2026-10-30T10:37:31+08:00"
}
```

- `report` / `tag` / `verdict` / `exit` **保持原样**；`D2R2L_DAY2_20261030_101413.json`
  及其 smoke/探针报告**保留不删**（审计追溯用）。
- 语义：`invalidated=true` ⇒ **不计数、也不参与去重** ⇒ `-ScheduledDate 2026-10-30` 重跑不会被它挡住。
- 对照：`counts_toward_window=false` 但**未标** `invalidated` 的记录**仍参与去重**（方案 A / C10 语义不变）。

### 3.2 环境恢复步骤（实测顺序）

1. 确认故障形态：`3307/9080/6333/8081` **TCP 全通但 9080/6333/8081 的 HTTP 超时**
   （10:41:35 日志即为该形态，包装器按设计 `exit 2`、不写台账）。
2. 发现 **Docker Desktop 曾退出**（进程不在/引擎停止）。
3. `wsl --shutdown` 清理 WSL 发行版残留 → 重新启动 Docker Desktop → 等待引擎与四个容器进入就绪。
4. 逐项实测（全部通过后才重跑）：

   | 服务 | 实测 |
   | --- | --- |
   | MySQL（宿主 **3307**） | TCP 通 + `select 1` → `1` |
   | Elasticsearch（9080） | HTTP **200** |
   | Qdrant（6333） | HTTP **200** |
   | TEI（8081） | HTTP **200** |

5. 11:09:37 包装器前置检查 `环境就绪（耗时 0s，第 1 次检查通过）`，随后正常进入门禁。

### 3.3 包装器改造（`eval/schedule/run_daily_gate.ps1`）

| 改动 | 内容 |
| --- | --- |
| 新增参数 | `-ServicePorts`（默认 `3307,9080,6333,8081`）、`-ServiceWaitSeconds`（默认 `300`）、`-Tag`（覆盖自动 tag） |
| 新增函数 | `Wait-ForServices`（TCP 2s；9080/6333/8081 追加 HTTP 200；15s 重试；超时 → `exit 2`） |
| 调用位置 | 正式运行：**拿锁之后、`daily_gate.py` 之前**；`-DryRun` 也同样执行 |
| 失败行为 | 日志 `环境未就绪：…，等待 Xs 后放弃 → exit 2`，**不跑门禁、不写报告、不写台账** |
| 台账 | 新记录显式写 `invalidated=false` |
| 不变 | 同日缺省 `counts=true`、跨日缺参 `exit 2`、锁 30m、退出码 `0/1/2` |

- 改造前 sha256：`7C463E53DF5C6162C44E9F73421D7F94C6A4105E945EDAF9F785E6108757DCF8`
- 改造后 sha256：`0C0BC56D422970CA7CAEBCD901BBFED89A1192EBDC8C21A8527F00F2A4825ADC`
- 检查项细节见 `eval/D2R2L_SERVICE_PRECHECK.md`；变更记录见 `eval/schedule/CHANGELOG.md`。

### 3.4 重跑

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File "eval\schedule\run_daily_gate.ps1" `
  -ScheduledDate 2026-10-30 -CountsTowardWindow true -Tag D2R2L_DAY2_FIX
```

- 结果见 §4；报告 `eval/reports/D2R2L_DAY2_FIX_20261030_111158.json` + 摘要
  `eval/reports/D2R2L_DAY2_FIX_摘要.md`；台账追加一条 `invalidated=false`、`counts_toward_window=true`、
  `triggered_by=manual_backfill`、`reason=same_day_retry_after_env_fix`。

## 4. 重跑指标（已回填）

| 指标 | 值 |
| --- | --- |
| 重跑时间 | **2026-10-30 11:11:58**（门禁启动 11:09:38，结束 11:11:58） |
| 环境就绪耗时 | **0s**（`第 1 次检查通过`，服务此前已手工确认） |
| verdict / exit | **green / 0** |
| red / yellow | `[]` / `[]` |
| smoke | **12/12**；执行 6、**执行错误 0**、**违规执行 0**、严格 EA **6/6**；耗时 36.45s |
| 探针（43 条 / 计分 41，repeat=2） | stable_pass / stable_fail / flaky = **41 / 0 / 0**；`flaky_rate=0.0`（healthy） |
| 分套件 | no_data 12/12、clarify 11/11、forbidden 6/6、nonselect 6/6、greeting 6/6（全部 flaky=0） |
| `answer_empty_sql` / `default_empty_sql` | **0 / 0** |
| `KNOWN_FAILS` 命中 / 未登记 | **0 / 0**（JSON `known_fails={}`、`registered_hit=[]`、`unregistered=[]`） |
| `holdout_run` | **false** |
| 门禁总耗时 | **140.26s** |
| 报告路径 / sha256 | `eval/reports/D2R2L_DAY2_FIX_20261030_111158.json` / `2192099A524284177D52090655278286D81F6B6C88C7C1328AFA13B8D95C1F16` |
| 窗口进度 | **2/3 有效天**（Day1 2026-10-29 green；Day2-FIX 2026-10-30 green；作废记录不计） |
| 主任务 | `Next Run=2026/10/31 10:00`、`Status=Ready`、`Last Result=0` |

## 5. 窗口影响

- 窗口轨迹：误记 **2/3（含红）** → 作废后回落 **1/3** → Day2-FIX 后回到 **2/3（有效天口径）**：
  Day1（2026-10-29 green）+ Day2-FIX（2026-10-30 green）= **2 个有效自然日**，
  10:14:13 的 red 因 `invalidated=true` **不计入**。
- Day3 仍待 **2026-10-31**（`scheduled_date=2026-10-31`）；窗口未满 3 天，
  **挂 CI 继续暂缓**（本轮未写任何 workflow），详见 `eval/D2R2L_3DAYS_SUMMARY.md`。
- 3 天窗口只认“有效天”，作废记录既不加天、也不挡同 `scheduled_date` 的重跑。

## 6. 测试（`eval/schedule/test_dedup_scheduled_date.ps1`）

| 用例 | 断言 | 结果 |
| --- | --- | --- |
| C1–C10 | 原去重/锁/窗口/跨日/`counts=false` 语义（追加 `-ServicePorts <临时随机端口>`） | 全 PASS |
| C8 | 跨日日期改为 `(Get-Date).AddDays(1)`（固定 `2026-10-30` 在当天会退化成同日） | PASS |
| C11 | `invalidated=true` 的同 `scheduled_date` → 不阻塞，打印“将执行” | PASS |
| C12 | `invalidated=true` 不计入窗口（即使 `counts_toward_window=true`） | PASS |
| C13 | 环境超时（端口 1 + 等待 1s）→ `exit 2`、未写台账 | PASS |
| C14 | 环境就绪（临时 `TcpListener` 随机端口）→ 正常继续 | PASS |
| C15 | `-Tag D2R2L_DAY2_FIX` 覆盖生效 | PASS |
| S1–S3 | 真实台账 sha 未变 / 无新增报告 / 无残留锁 | PASS |

- 汇总：**18 条全 PASS（15 用例 + 3 条安全校验），`exit 0`**。

## 7. 复盘结论（面试讲稿 3 条要点）

1. **定时任务必须“等依赖就绪”，而不是“到点就跑”**：
   `StartWhenAvailable=true` 只解决“错过场次”，不解决“依赖没起来”；调度器只对时间负责，
   可用性必须由任务自己前置校验（`Wait-ForServices` 四服务 TCP+HTTP 200、超时 `exit 2` 且**不写台账**）。
2. **失败必须区分“环境型”与“业务型”**：
   环境型红（`WinError 1225` / `ClientConnectorError` / 大面积 `execution_error`）与业务型红
   （行为不符 / 违规执行）处置完全不同——前者先修环境再重跑，后者才需改码；
   把两者的证据形态写进文档，才能避免“红就改码”的错误反射。
3. **无效记录要“可作废，但留证”**：
   作废只追加 `invalidated` 等字段、不动 `verdict`/`exit`/报告文件，
   既保证窗口口径正确（不计数、不阻塞同日重跑），又保留完整审计链；
   禁止“删报告/改历史”式的假干净。

## 8. 已知瑕疵（记录，不改代码）

- 自动摘要 `eval/reports/D2R2L_DAY2_FIX_摘要.md` 的 `KNOWN_FAILS` 段显示 **“登记条数：1”**，
  与门禁 JSON 不一致（JSON 为 `known_fails={}`、`registered_hit=[]`、`unregistered=[]`，
  即登记 **0** 条、命中 0、未登记 0）。
  属**摘要渲染文案问题**（模板把“表长度/占位项”计成 1），不影响判定：`verdict=green`、`red=[]`、`yellow=[]` 均以 JSON 为准。
  本轮**只记录不修**，修复需另开轮次并只动渲染层。

## 9. 遗留风险

1. **Docker Desktop 冷启动远超等待窗口**：实测本次从 10:13 启动到容器真正可用约 **1 小时**
   （含一次 Docker Desktop 退出 + 重拉），远超 300s。300s 只能兜“容器启动慢”，
   **兜不住“Docker Desktop 根本没运行”**——此时 `ONLOGON` 与主任务仍会 `exit 2`
   （安全失败、不写假台账），按 `eval/DAY2_BATTLE_PLAN.md` 的战备清单**手动起 Docker 后重跑**。
2. **只验端口不验 DB**：HTTP 200 不代表 schema/数据可查；最终仍要靠门禁首条 SQL 暴露。
3. **服务可能“抖动通过”**：10:42 的 `-DryRun` 曾显示 `环境就绪（耗时 0s）`，
   随后 Docker 退出重拉；说明单次通过不等于持续可用，正式跑前建议再确认一次四服务。
4. **invalidated 记录永久保留**：不会被后续窗口读取（不计数、不去重），但台账条数会持续增长；
   属审计设计意图，若需清理须另开轮次并保留报告文件。
