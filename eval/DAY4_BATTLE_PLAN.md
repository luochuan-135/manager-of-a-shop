# Day4 作战计划（2026-11-01，日期制 tag 首次运行 + 滚动窗口首次写入）

- 前置：2026-10-31 已完成日期制 tag 改造（默认 `D2R2L_<yyyyMMdd>`）、引擎异常自愈补强（`docker desktop stop` + `wsl --shutdown` 重拉）、轻量 CI 已写但**未推送**。
- 当前台账：5 条（有效 3 天：10-29 / 10-30 / 10-31），`rolling_window` 尚未写入（DryRun 不写）。
- 主任务 `Next Run 2026/11/01 10:00`；ONLOGON `Ready`。

## 1. 时间线预期

| 时间 | 预期 |
| --- | --- |
| 09:5x | 若刚登录，ONLOGON 先触发 → 正常跑（`tag=D2R2L_20261101`），主任务 10:00 走同日去重 |
| 10:00 | 主任务触发；若 ONLOGON 已跑 → 日志 `已有记录(tag=D2R2L_20261101) → 去重 exit 0` |
| 10:00–10:05 | 若 Docker 未起：自愈（WMI；若“进程在但 API 不可用”则先 `docker desktop stop` + `wsl --shutdown`）→ 引擎 30–60s → 四服务 60–120s → 门禁约 140s |
| 10:05–10:08 | 报告落地：`D2R2L_20261101_<ts>.json`；台账新增 `scheduled_date=2026-11-01`、`rolling_window` 首次写入 |

## 2. 三项检查（逐条打勾）

0. **宿主内存与 WSL 余量**（2026-11-01 新增，当晚已压降）：`Get-Process vmmemWSL` 与 `Win32_OperatingSystem.FreePhysicalMemory`。**16:45 实测：`vmmem=8.43GB`（上限 19.5GB）、宿主剩 13.64GB → 已宽裕**（ES 堆限 2GB 生效、ragflow 容器已停）。若 10:00 自愈拉起后仍出现引擎 500：`docker desktop stop` → `wsl --shutdown` → 再用 WMI 重拉，恢复后手动补跑 `-Tag D2R2L_20261102_FIX -ScheduledDate 2026-11-02 -CountsTowardWindow true -TriggeredBy manual_backfill -Reason engine_500_after_selfheal`。

1. **日期 tag**：最新报告名与台账 tag 是否为 `D2R2L_20261101`（不再是 `DAY<n>`）。
2. **滚动窗口**：台账 `rolling_window` 是否为
   - `days = ["2026-10-30","2026-10-31","2026-11-01"]`（升序，取最近 3 天）
   - `verdicts` 含 `green`、`all_green = true`、`flaky_max ≤ 0.05`、`healthy = true`
   - 更早的 `2026-10-29` 记录被标 `in_window=false`
3. **轻量 CI**：`daily_gate_light.yml` **未推送**，本日**不会触发**；只在本地用 `eval/ci_check_reports.py` 校验一次（预期 exit 0），并记录“CI 未上线”。

## 3. 判定与处置

| 现象 | 判定 | 动作 |
| --- | --- | --- |
| 报告 `D2R2L_20261101_*` 存在、台账含 `rolling_window`、healthy=true | **Day4 成功** | 记录指标，更新窗口总结 |
| 任务 `Last Result=2`（环境失败，且未写台账） | 环境失败 | 人工确认 Docker/四服务后：`-Tag D2R2L_20261101_FIX -ScheduledDate 2026-11-01 -CountsTowardWindow true` |
| `Last Result=1` 且大面积 `execution_error` | 环境型红 | 标 `invalidated` + 同上补跑 |
| `Last Result=1` 且业务可复现 | 业务红 | **只读归因**，不改码 |
| 日志出现 `engine_recovery=stop_wsl_relaunch` | 已触发引擎异常自愈 | 记录耗时；若仍失败 → 人工 `docker desktop stop` + `wsl --shutdown` + 重拉 |
| 10:00 无任何日志 | 未触发（关机/未登录） | 登录后 ONLOGON 会自动补；否则手动补跑 |

## 4. 铁律

- 禁止同日跑 Day5；禁止跑 holdout；禁止用 CI 替代本地台账。
- 窗口不健康只告警，不阻断当日退出码；但连续 2 天不健康需人工介入。
- 任何人工补跑必须显式 `-ScheduledDate` 与 `-CountsTowardWindow`，并在 `-Reason` 写根因。

## 5. 缺口审计（本轮新增）

1. **跨年 tag**：`yyyyMMdd` 纯数值，已由 C22 验证 `2027-01-01 → D2R2L_20270101`，无截断。
2. **台账提交方案**：仓库已推到 Gitee（`origin/master`，`65c5753`），云端可读到台账；但 **Gitee 不执行 `.github/workflows`**，需在 Gitee Go 导入 `.workflow/daily-gate-light.yml`（待后台核对插件/时区），或按 `eval/CI_GITEE.md §4` 走 GitHub 镜像。
3. **Runner 与本地端口冲突**：双保险方案要求串行或端口重映射（3308/9081/6335/8082）并隔离数据集，否则可能读到同一库仍判绿——已在 `CI_SELF_HOSTED_RUNNER.md` 写明。
4. **内存压力（已处理 2026-11-01 14:45）**：ES 堆限 2GB（`heap_max` 7.78→2.00GB）、`vmmemWSL` 14.95→8.41GB、宿主剩余 6.79→13.75GB；`ragflow-es-01`/`ragflow-mysql` 已停（`docker start` 可恢复）。

## 6. 明早故障树与抢救命令（2026-11-01 晚固化）

> 任务静默状态（2026-11-02 09:08 实测）：两个任务的 `<Arguments>` 均含 `-WindowStyle Hidden`，手动 `/run` 期间 **可见 PowerShell 窗口 = 0**，日志正常写入、同日去重 exit 0。**仍可见的只是 Docker Desktop 窗口（最小化 `ShowWindow=7`，Electron 无法真正隐藏）**，不影响门禁。

> 第一步永远是：`.\eval\schedule\check_health.ps1`（全绿打印 `All services healthy` 且 exit 0；有红则打印具体服务并 exit 1）。

### 场景 A：10:00 触发但 `exit 2`（环境未就绪、未写台账）
1. 看日志 `eval\reports\schedule\daily_gate_20261102.log`，确认是“引擎/服务未就绪”。
2. `docker ps -a --filter name=elasticsearch`：
   - `Exited` → `docker start elasticsearch` → 等 20 秒 → `curl http://localhost:9080/`（**注意是 9080，不是 9200**）应 200。
   - 若 `ragflow-es-01` 抢了 9080 → `docker stop ragflow-es-01`。
3. 补跑：
   ```powershell
   .\eval\schedule\run_daily_gate.ps1 -Tag D2R2L_20261102_FIX -ScheduledDate 2026-11-02 `
     -CountsTowardWindow $true -TriggeredBy manual_backfill -Reason env_not_ready_exit2
   ```

### 场景 B：Docker 引擎假死（`docker version` 超时 / API 500）
```powershell
docker desktop stop
wsl --shutdown
# 等 5 秒后用 WMI 重拉（脱离进程树，避免被任务树回收）
$p = "C:\Program Files\Docker\Docker\Docker Desktop.exe"
$si = New-CimInstance -ClassName Win32_ProcessStartup -ClientOnly -Property @{ ShowWindow = [uint16]7 }
$r = Invoke-CimMethod -ClassName Win32_Process -MethodName Create `
      -Arguments @{ CommandLine = ('"{0}"' -f $p); ProcessStartupInformation = $si }
```
然后：`check_health.ps1` → `run_daily_gate.ps1 -DryRun -ScheduledDate 2026-11-02 -CountsTowardWindow $true` → 若主任务已失败，按场景 A 补跑。

### 场景 C：门禁 red（业务/模型退化）
1. 打开 `D2R2L_20261102_*.json`，定位失败的 smoke 或探针与 `failure_type`。
2. **不当场改码**；先在下方“待归因项”登记，完成取证（报告 + 日志 + 逐题 diff）后再决定是否另起小批修复。

| 日期 | 用例 | failure_type | 证据路径 | 结论 |
| --- | --- | --- | --- | --- |
|  |  |  |  |  |

