# =============================================================================
# Text2SQL 每日门禁幂等包装器（D2R2-lite 3 天窗口）
#
# 职责：
#   1. 读台账（默认 eval/reports/D2R2L_DAYS.json）；
#   2. 以 effective_scheduled_date（scheduled_date 优先，缺失回退 date/run_date）
#      为去重键：本次 -ScheduledDate 已有记录 → exit 0；
#   3. **滚动 3 天窗口**（2026-10-31 改造⑥）：**不再因“窗口已满 3 天”跳过**——
#      只要本次 scheduled_date 未记录，就正常跑门禁；写台账后按有效记录
#      （invalidated != true 且 counts_toward_window != false）取**最近 3 个日期**
#      为窗口内（in_window=true），第 4 条及更早标 in_window=false，并写台账顶层
#      rolling_window（size/days/verdicts/all_green/flaky_max/healthy/evaluated_at/rules）；
#   4. n = 有效日期数 + 1（仅写入台账供追溯），tag = "D2R2L_" +
#      ([datetime]$ScheduledDate).ToString("yyyyMMdd")（日期制，2026-10-31 起）；
#      -Tag 覆盖优先；
#   5. 报告归档为 eval/reports/<tag>_<ts>.json，写摘要 md，追加台账；
#   6. 日志落 eval/reports/schedule/daily_gate_<yyyyMMdd>.log；
#      每次计算滚动窗口后输出 `滚动窗口：最近 3 天 […]；verdicts […]；flaky_max=…；healthy=…`，
#      不健康只追加 `滚动窗口不健康（原因=…）` 告警行，**不改变当日退出码**。
#
# 窗口计数（方案 A，2026-10-29 已决策；2026-10-31 起改为滚动 3 天）：
#   按“不同 effective_scheduled_date”计；但某条 counts_toward_window=false
#   的行不计入窗口（计数处过滤）。改造⑥后 3 天为**滚动窗口**（取最近 3 天评估），
#   **不再因窗口满而跳过**。跨日补跑（scheduled_date != run_date）
#   **必须显式传 -CountsTowardWindow true|false**，缺省即 exit 2（唯一中止场景）；
#   自动触发路径（无参数 → scheduled_date = run_date）默认 counts=true，永不中止。
#
# 并发：eval/reports/schedule/.daily_gate.lock（主任务与 ONLOGON 共用）
#       **原子创建**（[System.IO.File]::Open CreateNew），不再“先查后建”：
#       创建成功 → 持锁；IOException（已存在）→ 读 age：
#         age < LockTimeoutMinutes（默认 30 分钟）→ 视为被占用，exit 0；
#         age >= 阈值 → 记 stale lock，删除后重试原子创建。
#
# 环境前置检查（2026-10-30 事故补丁，防炸雷 2.0；2026-10-30 晚 Docker 自愈；
#   2026-10-30 午 WMI 脱离进程树）：
#   1. Docker 引擎自愈（Wait-ForServices 最前端）：
#      探测 `docker version --format "{{.Server.Version}}"`（$LASTEXITCODE=0 即可用）；
#      探测失败且 `Docker Desktop` 进程存在（进程在但 API 不可用，如实测的 500）：
#        → 日志“Docker 引擎异常（进程存在但 API 不可用），执行 docker desktop stop +
#          wsl --shutdown 后重拉”，依次执行 `docker desktop stop` / `wsl --shutdown`
#          （失败忽略），等 5s，再走下方既有 WMI 拉起；日志注明
#          engine_recovery=stop_wsl_relaunch。docker desktop CLI 不存在 → 跳过该分支，
#          仍走原 WMI 拉起（不报错退出）。
#      不可用 → 日志“Docker 引擎未运行，尝试启动 Docker Desktop...”，
#      按 -DockerLauncher（auto|wmi|start）拉起 -DockerDesktopPath：
#        auto/wmi → 先 WMI `Win32_Process.Create`（子进程父为 WmiPrvSE，脱离任务进程树），
#                   失败则日志“WMI 启动失败…→ 回退 Start-Process”并用 Start-Process 兜底；
#        start    → 直接用 Start-Process（仅测试/兜底）；
#      每 15s 重探，直到 -EngineWaitSeconds（默认与 -ServiceWaitSeconds 相同）；
#      路径不存在 / 启动异常 / 超时 → 日志“Docker 引擎拉起失败/超时 … → exit 2”，
#      **不跑门禁、不写报告、不写台账**。
#   2. 四服务探测（默认端口 13307,9200,6333,8081）：引擎就绪后先显式
#      `docker start mysql/elasticsearch/qdrant/embedding`（避免 Docker Desktop
#      自动重启队列把 mysql 排到最后；11-03 实测晚了 13 分钟），再等待
#      -ServiceWaitSeconds（默认 **900s**），超时 → exit 2，
#      **不跑门禁、不写报告、不写台账**（避免把“容器没起来”误记为环境型 red）。
#   日志区分：`Docker 引擎原本就绪` / `Docker 引擎由本脚本拉起` / `容器启动慢`。
#
# 作废语义（invalidated）：
#   invalidated=true 的台账记录**既不计数、也不参与去重**（作废记录不算数，
#   重跑不会被它挡住）；counts_toward_window=false 且未标 invalidated 的记录
#   **仍参与去重**（仅不计入窗口，保持方案 A / C10 语义）；新记录写 invalidated=false。
#
# 退出码：
#   0  = 正常（含同日去重 / 锁占用 / -DryRun 三种跳过情形；窗口不再阻断）
#   非 0 = 门禁自身判定退出码，原样透传（红 = 1）
#   2  = 本脚本自身异常（路径缺失、报告未生成、JSON 解析失败、
#        跨日补跑缺 -CountsTowardWindow、**环境前置检查超时**等）
#
# 参数：
#   -ScheduledDate        应运行自然日（yyyy-MM-dd），默认今天；手动补跑必须显式传
#   -TriggeredBy          scheduled | manual_backfill，默认 scheduled
#   -Reason               补跑根因说明，默认空
#   -CountsTowardWindow   本次是否计入 3 天窗口（三态：未传/$null、true、false）。
#                         PS 5.1 的 [Nullable[bool]] 不接受字面量 true/false
#                         （参数绑定即报错），故声明为 [object] 并在脚本内归一化，
#                         接受 true / false / 1 / 0 / $true / $false 写法；
#                         同日缺省=true；跨日缺省=中止(exit 2)
#   -LockTimeoutMinutes   锁超时阈值（分钟），默认 30
#   -ServicePorts         环境前置检查端口（逗号分隔），默认 "13307,9200,6333,8081"；
#                         **宿主机 MySQL 映射端口是 13307**（13307->3306），不是 3306；
#                         传空/非法 → 跳过检查（仅供单测提速）
#   -ServiceWaitSeconds   容器/四服务等待上限（秒），默认 **900**；每 15s 重试一次
#   -DockerDesktopPath     Docker Desktop 可执行路径，默认
#                         C:\Program Files\Docker\Docker\Docker Desktop.exe；
#                         供单测注入假启动器
#   -DockerLauncher        拉起方式：auto|wmi|start，默认 auto。
#                         auto/wmi → WMI `Win32_Process.Create`（脱离任务进程树；
#                         ShowWindow=0（隐藏主窗口，静默启动；托盘图标仍需可见），WMI 失败时
#                         回退 Start-Process 并记 launcher=start_fallback；
#                         start → 只用 Start-Process（仅测试/兜底）
#   -EngineWaitSeconds    引擎就绪单独计时（秒），默认 0 → 归一化为
#                         -ServiceWaitSeconds（保持“默认相同”语义）；每 15s 重探
#   -Tag                  可选，覆盖自动 tag（默认 D2R2L_<ScheduledDate:yyyyMMdd>；
#                         报告名与台账 tag 均用它；n 仍按窗口有效天数 + 1 计算并
#                         写入台账仅作追溯；去重仍按 scheduled_date）
#   -DryRun               只计算与打印，不跑门禁、不写报告、不改台账（参数校验与
#                         环境前置检查照常执行）
#   -LedgerPath           台账路径（供单测指向临时文件）
#   -LogDir               日志目录（仅供单测隔离，默认 eval/reports/schedule）
#
# 约定：不修改 app/、prompts/、conf/、daily_gate.py、探针与数据集；
#       不硬编码任何题号；每次运行只调度既有 runner。
#       本文件须保持 UTF-8 BOM（PowerShell 5.1 才正确识别中文）。
# =============================================================================

param(
    [string]$ScheduledDate = (Get-Date).ToString('yyyy-MM-dd'),
    [string]$TriggeredBy = 'scheduled',
    [string]$Reason = '',
    [object]$CountsTowardWindow = $null,
    [int]$LockTimeoutMinutes = 30,
    [string]$ServicePorts = '13307,9200,6333,8081',
    [int]$ServiceWaitSeconds = 900,
    [string]$DockerDesktopPath = 'C:\Program Files\Docker\Docker\Docker Desktop.exe',
    [ValidateSet('auto', 'wmi', 'start')]
    [string]$DockerLauncher = 'auto',
    [int]$EngineWaitSeconds = 0,
    [string]$Tag = '',
    [switch]$DryRun,
    [string]$LedgerPath = '',
    [string]$LogDir = ''
)

$ErrorActionPreference = 'Stop'

# ---- 路径解析（本脚本位于 eval\schedule\，项目根 = 上两级） -----------------
$ScriptDir   = Split-Path -Parent $MyInvocation.MyCommand.Path
$ProjectRoot = (Resolve-Path -LiteralPath (Join-Path $ScriptDir '..\..')).Path
$EvalDir     = Join-Path $ProjectRoot 'eval'
$ReportsDir  = Join-Path $EvalDir 'reports'
$DefaultLogDir = Join-Path $ReportsDir 'schedule'
$LockPath    = Join-Path $DefaultLogDir '.daily_gate.lock'
$PythonExe   = Join-Path $ProjectRoot '.venv\Scripts\python.exe'
$GateScript  = Join-Path $EvalDir 'daily_gate.py'
$WindowDays  = 3
$RunDate     = (Get-Date).ToString('yyyy-MM-dd')

if ([string]::IsNullOrWhiteSpace($ScheduledDate)) {
    $ScheduledDate = $RunDate
}
if ([string]::IsNullOrWhiteSpace($LedgerPath)) {
    $LedgerPath = Join-Path $ReportsDir 'D2R2L_DAYS.json'
}
if ([string]::IsNullOrWhiteSpace($LogDir)) {
    $LogDir = $DefaultLogDir
}
$LogPath = Join-Path $LogDir ('daily_gate_' + (Get-Date).ToString('yyyyMMdd') + '.log')
# 引擎等待默认与四服务等待相同（0 视为未显式指定）
if ($EngineWaitSeconds -le 0) { $EngineWaitSeconds = $ServiceWaitSeconds }

# -Tag 与内部变量 $tag 在 PowerShell 中同名（大小写不敏感），先保存覆盖值
$tagOverride = ''
if (-not [string]::IsNullOrWhiteSpace($Tag)) { $tagOverride = ([string]$Tag).Trim() }

$Utf8NoBom = New-Object System.Text.UTF8Encoding($false)
# 摘要用带 BOM 的 UTF-8：Windows 工具（记事本 / Get-Content 默认编码）才能正确显示中文
$Utf8Bom   = New-Object System.Text.UTF8Encoding($true)

# ---- 日志：同时写控制台与日志文件 -------------------------------------------
function Write-Log {
    param([string]$Message)
    $line = '[{0}] {1}' -f (Get-Date).ToString('yyyy-MM-dd HH:mm:ss'), $Message
    Write-Host $line
    Add-Content -LiteralPath $LogPath -Value $line -Encoding UTF8
}

# ---- effective_scheduled_date：scheduled_date 优先，缺失回退 date/run_date ---
function Get-EffectiveScheduledDate {
    param($Row)
    if ($null -eq $Row) { return '' }
    if ($null -ne $Row.scheduled_date) {
        $s = [string]$Row.scheduled_date
        if (-not [string]::IsNullOrWhiteSpace($s)) { return $s.Trim() }
    }
    if ($null -ne $Row.date) {
        $d = [string]$Row.date
        if (-not [string]::IsNullOrWhiteSpace($d)) { return $d.Trim() }
    }
    if ($null -ne $Row.run_date) {
        $r = [string]$Row.run_date
        if (-not [string]::IsNullOrWhiteSpace($r)) { return $r.Trim() }
    }
    return ''
}

# ---- 作废判定：invalidated=true 的行既不计数、也不参与去重（2026-10-30 事故） --
# 与 counts_toward_window=false 的区别：后者仅“不计入窗口”，仍参与同日去重；
# 前者是记录本身作废（例如环境未就绪误报），连去重资格都没有，重跑不被阻挡。
function Test-Invalidated {
    param($Row)
    if ($null -eq $Row) { return $false }
    $prop = $Row.PSObject.Properties['invalidated']
    if ($null -eq $prop -or $null -eq $prop.Value) { return $false }
    $v = $prop.Value
    if ($v -is [bool]) { return $v }
    $s = ([string]$v).Trim().ToLowerInvariant()
    return ($s -eq 'true' -or $s -eq '1')
}

# ---- 窗口归属：counts_toward_window=false 的行不计入窗口（方案 A） -----------
function Test-CountsTowardWindow {
    param($Row)
    if ($null -eq $Row) { return $true }
    $prop = $Row.PSObject.Properties['counts_toward_window']
    if ($null -eq $prop -or $null -eq $prop.Value) { return $true }
    $v = $prop.Value
    if ($v -is [bool]) { return $v }
    $s = ([string]$v).Trim().ToLowerInvariant()
    if ($s -eq 'false' -or $s -eq '0') { return $false }
    return $true
}

# ---- 滚动 3 天窗口（改造⑥，2026-10-31） -------------------------------------
# 规则：
#   1. 只有 invalidated != true 且 counts_toward_window != false 的记录是“有效记录”；
#   2. 有效记录按 effective_scheduled_date **降序**排序，取最近 3 个日期为窗口内
#      （同一日期只占一个槽，取最后写入的那条），标 in_window=true；
#   3. 其余（第 4 个及更早、invalidated、counts=false）一律标 in_window=false；
#   4. rolling_window.flaky_max = 窗口内 3 天报告 probes.flaky_rate 的最大值；
#      任一报告读不到 → null（日志注明），此时 healthy=false（保守兜底）；
#   5. healthy = all_green && flaky_max <= 0.05；健康结论只告警，**不改当日退出码**。
function Get-ReportFlakyInfo {
    param([string]$ReportPath)
    $info = [PSCustomObject]@{ Read = $false; FlakyRate = $null; CriticalFlakyZero = $null }
    if ([string]::IsNullOrWhiteSpace($ReportPath)) { return $info }
    $full = [string]$ReportPath
    if (-not [System.IO.Path]::IsPathRooted($full)) { $full = Join-Path $ProjectRoot $full }
    if (-not (Test-Path -LiteralPath $full)) { return $info }
    try {
        $p = Get-Content -LiteralPath $full -Raw -Encoding UTF8 | ConvertFrom-Json
        if ($null -eq $p.probes) { return $info }
        if ($null -ne $p.probes.flaky_rate) { $info.FlakyRate = [double]$p.probes.flaky_rate }
        if ($null -ne $p.probes.suites) {
            $hasCrit = $false
            $critOk = $true
            foreach ($suiteName in @('forbidden', 'greeting')) {
                $prop = $p.probes.suites.PSObject.Properties[$suiteName]
                if ($null -eq $prop -or $null -eq $prop.Value) { continue }
                if ($null -eq $prop.Value.flaky) { continue }
                $hasCrit = $true
                if ([int]$prop.Value.flaky -ne 0) { $critOk = $false }
            }
            if ($hasCrit) { $info.CriticalFlakyZero = $critOk }
        }
        $info.Read = $true
    }
    catch { }
    return $info
}

function Update-RollingWindow {
    param([object[]]$Rows)

    $eligible = @()
    $index = 0
    foreach ($row in @($Rows)) {
        if ($null -eq $row) { continue }
        $index++
        if (Test-Invalidated $row) { continue }
        if (-not (Test-CountsTowardWindow $row)) { continue }
        $d = Get-EffectiveScheduledDate $row
        if ([string]::IsNullOrWhiteSpace($d)) { continue }
        $eligible += [PSCustomObject]@{ Row = $row; Date = $d; Index = $index }
    }

    # 降序取最近 3 个日期（同日期只占一个槽）
    $windowRows = @()
    $seenDates = @{}
    if ($eligible.Count -gt 0) {
        $ordered = @($eligible | Sort-Object -Property @{ Expression = { $_.Date }; Descending = $true }, @{ Expression = { $_.Index }; Descending = $true })
        foreach ($e in $ordered) {
            if ($windowRows.Count -ge $WindowDays) { break }
            if ($seenDates.ContainsKey($e.Date)) { continue }
            $seenDates[$e.Date] = $true
            $windowRows += $e
        }
    }
    $winIndexes = @($windowRows | ForEach-Object { $_.Index })

    # 标记 in_window（窗口内 true，其余一律 false）
    foreach ($e in $eligible) {
        $member = $winIndexes -contains $e.Index
        Add-Member -InputObject $e.Row -NotePropertyName 'in_window' -NotePropertyValue ([bool]$member) -Force
    }
    foreach ($row in @($Rows)) {
        if ($null -eq $row) { continue }
        if ($null -eq $row.PSObject.Properties['in_window']) {
            Add-Member -InputObject $row -NotePropertyName 'in_window' -NotePropertyValue $false
        }
    }

    # 展示顺序为日期升序（旧→新），选择时按降序取“最近 3 天”
    $displayRows = @($windowRows)
    [array]::Reverse($displayRows)
    $days     = @($displayRows | ForEach-Object { $_.Date })
    $verdicts = @($displayRows | ForEach-Object { [string]$_.Row.verdict })
    $allGreen = $true
    foreach ($v in $verdicts) { if ($v -ne 'green') { $allGreen = $false } }

    $flakyMax  = $null
    $unreadable = @()
    $critKnown = $true
    $critOk    = $true
    foreach ($w in $windowRows) {
        $ri = Get-ReportFlakyInfo ([string]$w.Row.report)
        if ($ri.Read -and $null -ne $ri.FlakyRate) {
            if ($null -eq $flakyMax -or $ri.FlakyRate -gt $flakyMax) { $flakyMax = $ri.FlakyRate }
        }
        else {
            $unreadable += ([string]$w.Row.tag)
        }
        if ($null -eq $ri.CriticalFlakyZero) { $critKnown = $false }
        elseif (-not $ri.CriticalFlakyZero) { $critOk = $false }
    }
    $crit = $null
    if ($critKnown -and $windowRows.Count -gt 0) { $crit = $critOk }
    if (-not $critKnown) {
        Write-Log '滚动窗口：报告缺少 forbidden/greeting flaky 字段，critical_flaky_zero 记为 null'
    }
    if ($unreadable.Count -gt 0) {
        Write-Log ('滚动窗口：{0} 天报告不可读（tag={1}），flaky_max 记为 null' -f $unreadable.Count, ($unreadable -join ','))
    }

    $reasons = @()
    if (-not $allGreen) {
        $bad = @()
        foreach ($w in $windowRows) {
            if ([string]$w.Row.verdict -ne 'green') { $bad += ('{0}={1}' -f $w.Date, [string]$w.Row.verdict) }
        }
        $reasons += ('非全 green（{0}）' -f ($bad -join ','))
    }
    if ($null -eq $flakyMax) {
        $reasons += ('flaky_max 不可读（{0}）' -f ($unreadable -join ','))
    }
    elseif ($flakyMax -gt 0.05) {
        $reasons += ('flaky_max={0} > 0.05' -f ([string]::Format([System.Globalization.CultureInfo]::InvariantCulture, '{0}', $flakyMax)))
    }
    $healthy = ($allGreen -and ($null -ne $flakyMax) -and ([double]$flakyMax -le 0.05))

    $evaluatedAt = ([System.DateTimeOffset]::Now).ToString('yyyy-MM-ddTHH:mm:sszzz')
    $rules = [PSCustomObject][ordered]@{
        all_green           = $true
        flaky_le            = 0.05
        critical_flaky_zero = $true
    }
    $meta = [PSCustomObject][ordered]@{
        size                = $WindowDays
        days                = @($days)
        verdicts            = @($verdicts)
        all_green           = $allGreen
        flaky_max           = $flakyMax
        healthy             = $healthy
        critical_flaky_zero = $crit
        evaluated_at        = $evaluatedAt
        rules               = $rules
    }
    return [PSCustomObject]@{
        Days     = @($days)
        Verdicts = @($verdicts)
        FlakyMax = $flakyMax
        Healthy  = $healthy
        Reasons  = @($reasons)
        Meta     = $meta
    }
}

function Write-RollingWindowLog {
    param($Window)
    $flakyText = 'null'
    if ($null -ne $Window.FlakyMax) {
        $d = [double]$Window.FlakyMax
        if ($d -eq [math]::Floor($d)) {
            $flakyText = [string]::Format([System.Globalization.CultureInfo]::InvariantCulture, '{0:F1}', $d)
        }
        else {
            $flakyText = [string]::Format([System.Globalization.CultureInfo]::InvariantCulture, '{0}', $d)
        }
    }
    Write-Log ('滚动窗口：最近 3 天 [{0}]；verdicts [{1}]；flaky_max={2}；healthy={3}' -f `
        ($Window.Days -join ','), ($Window.Verdicts -join ','), $flakyText, ([string]$Window.Healthy).ToLowerInvariant())
    if (-not $Window.Healthy) {
        Write-Log ('滚动窗口不健康（原因={0}）' -f ($Window.Reasons -join '；'))
    }
}

# ---- 环境前置检查（防炸雷 2.0：容器未就绪绝不产出“环境型 red”） -------------
# 规则：
#   1. 每个端口先做 TCP 探测：127.0.0.1:<port>，[System.Net.Sockets.TcpClient]，
#      连接超时 2s；失败即视为该端口未就绪。
#   2. HTTP 校验**仅对端口号属于默认集合** 9200 / 6333 / 8081 启用（分别校验
#      ES 根路径 /、Qdrant /collections、TEI /info，要求 StatusCode=200）；
#      非默认端口（如 13307、单测临时 TcpListener 端口）只做 TCP，不发 HTTP 请求，
#      避免对未知服务误发请求。
#   3. 每 15s 重试一次，直到 -ServiceWaitSeconds 超时；超时 → 返回 $false，
#      调用方 exit 2（不跑门禁、不写报告、不写台账）。
function Get-ServiceHttpPath {
    param([int]$Port)
    switch ($Port) {
        9200 { return '/' }
        6333 { return '/collections' }
        8081 { return '/info' }
        default { return '' }
    }
}

function Test-TcpPort {
    param([int]$Port, [int]$TimeoutMs = 2000)
    $client = New-Object System.Net.Sockets.TcpClient
    try {
        $iar = $client.BeginConnect('127.0.0.1', $Port, $null, $null)
        if (-not $iar.AsyncWaitHandle.WaitOne($TimeoutMs, $false)) { return $false }
        $client.EndConnect($iar)
        return $true
    }
    catch { return $false }
    finally {
        try { $client.Close() } catch { }
    }
}

function Test-HttpOk {
    param([int]$Port, [string]$Path, [int]$TimeoutSec = 3)
    $url = 'http://127.0.0.1:{0}{1}' -f $Port, $Path
    try {
        $resp = Invoke-WebRequest -Uri $url -UseBasicParsing -TimeoutSec $TimeoutSec -ErrorAction Stop
        return ([int]$resp.StatusCode -eq 200)
    }
    catch { return $false }
}

function Test-DockerEngine {
    # 引擎探测：$LASTEXITCODE=0 视为可用。docker CLI 缺失时直接调用会抛异常 → 视为不可用。
    try {
        $null = & docker version --format '{{.Server.Version}}' 2>$null
        return ($LASTEXITCODE -eq 0)
    }
    catch { return $false }
}

# WMI 拉起：子进程父为 WmiPrvSE，脱离调用方的任务/终端进程树（Task Scheduler 结束
# 任务时不会连带回收）。ShowWindow 必须经 Win32_ProcessStartup 的 ClientOnly 实例
# 传入（直接对 [wmiclass] 设属性不可靠）；ShowWindow=0（隐藏主窗口、静默启动，
# 实测托盘图标仍可见、引擎正常；若未来版本隐藏启动导致托盘丢失，回退为 1）。
function Start-DockerProcessViaWmi {
    param([string]$DesktopPath)
    $result = [PSCustomObject]@{ Success = $false; Pid = $null; ReturnValue = $null; Error = '' }
    try {
        $startup = New-CimInstance -ClassName Win32_ProcessStartup -ClientOnly `
            -Property @{ ShowWindow = [uint16]7 } -ErrorAction Stop
        $cmdLine = '"{0}"' -f $DesktopPath
        $r = Invoke-CimMethod -ClassName Win32_Process -MethodName Create `
            -Arguments @{ CommandLine = $cmdLine; ProcessStartupInformation = $startup } -ErrorAction Stop
        $result.ReturnValue = [int]$r.ReturnValue
        if ($null -ne $r.ProcessId) { $result.Pid = [int]$r.ProcessId }
        if ($result.ReturnValue -eq 0 -and $null -ne $r.ProcessId -and [int]$r.ProcessId -gt 0) {
            $result.Success = $true
        }
        else {
            $result.Error = ('rc={0}' -f $result.ReturnValue)
        }
    }
    catch {
        $result.Error = ('异常={0}' -f $_.Exception.Message)
    }
    return $result
}

function Test-DockerDesktopRunning {
    # 进程名是 “Docker Desktop”（无 .exe）。存在进程 ≠ 引擎可用：
    # 实测进程在但 API 返回 500 时，再拉起一个新实例无法恢复。
    try {
        $p = Get-Process -Name 'Docker Desktop' -ErrorAction SilentlyContinue
        return ($null -ne $p)
    }
    catch { return $false }
}

function Ensure-DockerEngine {
    param([string]$DesktopPath, [int]$WaitSeconds, [string]$Launcher = 'auto')
    $startedAt = Get-Date
    if (Test-DockerEngine) {
        Write-Log 'Docker 引擎原本就绪（来源=已运行）'
        return $true
    }
    # 引擎异常自愈：进程在但 API 不可用（今晚实测 500）→ 先停 Desktop 并重启 WSL 后端，
    # 否则“再拉起一个实例”不会恢复。docker desktop CLI 不存在时跳过本分支，仍走原拉起。
    if (Test-DockerDesktopRunning) {
        $dockerCli = Get-Command docker -CommandType Application -ErrorAction SilentlyContinue
        if ($null -ne $dockerCli) {
            Write-Log 'Docker 引擎异常（进程存在但 API 不可用），执行 docker desktop stop + wsl --shutdown 后重拉'
            try { & docker desktop stop 2>$null | Out-Null } catch { }
            try { & wsl --shutdown 2>$null | Out-Null } catch { }
            Start-Sleep -Seconds 5
            Write-Log 'engine_recovery=stop_wsl_relaunch'
        }
        else {
            Write-Log 'docker desktop CLI 不存在，跳过 engine_recovery 分支（仍按原流程拉起）'
        }
    }
    Write-Log 'Docker 引擎未运行，尝试启动 Docker Desktop...'
    if ([string]::IsNullOrWhiteSpace($DesktopPath) -or -not (Test-Path -LiteralPath $DesktopPath)) {
        Write-Log ('Docker 引擎拉起失败/超时（路径不存在：{0}，未尝试任何拉起，已等 0s）→ exit 2（不跑门禁、不写报告、不写台账）' -f $DesktopPath)
        return $false
    }
    $launchSource = 'start_fallback'
    $launched = $false
    if ($Launcher -eq 'auto' -or $Launcher -eq 'wmi') {
        Write-Log ('尝试启动 Docker Desktop（WMI）：{0}' -f $DesktopPath)
        $wmi = Start-DockerProcessViaWmi -DesktopPath $DesktopPath
        if ($wmi.Success) {
            Write-Log ('Docker Desktop 已通过 WMI 启动（PID={0}，已脱离任务进程树）' -f $wmi.Pid)
            $launchSource = 'WMI'
            $launched = $true
        }
        else {
            Write-Log ('WMI 启动失败（{0}）→ 回退 Start-Process' -f $wmi.Error)
        }
    }
    else {
        $launchSource = 'Start-Process'
    }
    if (-not $launched) {
        try {
            Start-Process -FilePath $DesktopPath -ErrorAction Stop | Out-Null
            Write-Log ('Docker Desktop 已通过 Start-Process 启动（launcher={0}）' -f $launchSource)
        }
        catch {
            $msg = $_.Exception.Message
            Write-Log ('Docker 引擎拉起失败/超时（路径={0}，启动异常：{1}，已等 0s）→ exit 2（不跑门禁、不写报告、不写台账）' -f $DesktopPath, $msg)
            return $false
        }
    }
    if ($WaitSeconds -lt 0) { $WaitSeconds = 0 }
    $deadline = $startedAt.AddSeconds($WaitSeconds)
    while ($true) {
        if ((Get-Date) -ge $deadline) {
            $elapsed = [int]((Get-Date) - $startedAt).TotalSeconds
            Write-Log ('Docker 引擎拉起失败/超时（路径={0}，已等 {1}s / 上限 {2}s）→ exit 2（不跑门禁、不写报告、不写台账）' -f $DesktopPath, $elapsed, $WaitSeconds)
            return $false
        }
        Start-Sleep -Seconds 15
        if (Test-DockerEngine) {
            $elapsed = [int]((Get-Date) - $startedAt).TotalSeconds
            Write-Log ('Docker 引擎就绪（耗时 {0}s，来源=已拉起，launcher={1}）' -f $elapsed, $launchSource)
            return $true
        }
        $elapsed = [int]((Get-Date) - $startedAt).TotalSeconds
        Write-Log ('Docker 引擎尚未就绪（已等 {0}s / 上限 {1}s），15s 后重试' -f $elapsed, $WaitSeconds)
    }
}

function Start-BaseServices {
    # 引擎就绪 ≠ 容器已启动：Docker Desktop 会按自动重启队列慢慢拉起，
    # 11-03 实测 mysql 在引擎就绪 13 分钟后才启动，直接把 600s 等待耗光。
    # 这里显式 start 四个基础服务，保证探测窗口从“容器已请求启动”开始计时。
    param([string[]]$Names = @('mysql', 'elasticsearch', 'qdrant', 'embedding'))
    if ([string]::IsNullOrWhiteSpace($Names)) { return }
    $running  = @(& docker ps --format '{{.Names}}' 2>$null)
    $existing = @(& docker ps -a --format '{{.Names}}' 2>$null)
    foreach ($name in $Names) {
        if ($running -contains $name) {
            Write-Log ('基础服务已运行：{0}' -f $name)
            continue
        }
        if ($existing -notcontains $name) {
            Write-Log ('基础服务不存在（跳过）：{0}' -f $name)
            continue
        }
        & docker start $name 2>$null | Out-Null
        $startExit = $LASTEXITCODE
        if ($startExit -eq 0) {
            Write-Log ('基础服务已显式启动：{0}' -f $name)
        }
        else {
            Write-Log ('基础服务启动失败：{0}（docker start exit={1}）' -f $name, $startExit)
        }
    }
}

function Wait-ForServices {
    param([string]$Ports, [int]$WaitSeconds = 900, [string]$DesktopPath = '', [int]$EngineWait = 0, [string]$Launcher = 'auto')

    $list = @()
    if (-not [string]::IsNullOrWhiteSpace($Ports)) {
        foreach ($q in ($Ports -split ',')) {
            $s = $q.Trim()
            if ($s -eq '') { continue }
            $num = 0
            if ([int]::TryParse($s, [ref]$num) -and $num -ge 1 -and $num -le 65535) { $list += $num }
        }
    }
    $list = @($list | Sort-Object -Unique)
    if ($list.Count -eq 0) {
        Write-Log '未配置有效 -ServicePorts，跳过环境前置检查'
        return $true
    }
    if ($WaitSeconds -lt 0) { $WaitSeconds = 0 }

    # Docker 自愈放在四服务检查最前端：引擎没起来时端口永远不可达
    if (-not (Ensure-DockerEngine -DesktopPath $DesktopPath -WaitSeconds $EngineWait -Launcher $Launcher)) {
        return $false
    }
    Start-BaseServices

    $spec = ($list | ForEach-Object { [string]$_ }) -join ','
    Write-Log ('环境前置检查开始：端口 {0}；等待上限 {1}s；每 15s 重试（9200/6333/8081 额外校验 HTTP 200）' -f $spec, $WaitSeconds)

    $startedAt = Get-Date
    $deadline  = $startedAt.AddSeconds($WaitSeconds)
    $attempt   = 0
    while ($true) {
        $attempt++
        $failed = New-Object System.Collections.Generic.List[string]
        foreach ($port in $list) {
            if (-not (Test-TcpPort -Port $port -TimeoutMs 2000)) {
                $failed.Add(('{0}(TCP)' -f $port))
                continue
            }
            $httpPath = Get-ServiceHttpPath -Port $port
            if (-not [string]::IsNullOrWhiteSpace($httpPath)) {
                if (-not (Test-HttpOk -Port $port -Path $httpPath -TimeoutSec 3)) {
                    $failed.Add(('{0}(HTTP {1})' -f $port, $httpPath))
                }
            }
        }
        $elapsed = [int]((Get-Date) - $startedAt).TotalSeconds
        if ($failed.Count -eq 0) {
            Write-Log ('环境就绪（耗时 {0}s，第 {1} 次检查通过）' -f $elapsed, $attempt)
            return $true
        }
        if ((Get-Date) -ge $deadline) {
            Write-Log ('环境未就绪：{0}，等待 {1}s 后放弃 → exit 2（不跑门禁、不写报告、不写台账）' -f ($failed -join '；'), $WaitSeconds)
            return $false
        }
        Write-Log ('环境检查第 {0} 次未通过（{1}），容器启动慢，15s 后重试（已等待 {2}s / 上限 {3}s）' -f $attempt, ($failed -join '；'), $elapsed, $WaitSeconds)
        Start-Sleep -Seconds 15
    }
}

$lockAcquired = $false

# ---- 原子锁：CreateNew 成功即持锁；IOException（已存在）→ 看 age -------------
function Enter-DailyGateLock {
    param([string]$Path, [int]$TimeoutSeconds, [int]$LockTimeoutMinutes, [string]$Content)
    for ($i = 0; $i -lt 5; $i++) {
        try {
            $fs = [System.IO.File]::Open($Path, [System.IO.FileMode]::CreateNew, [System.IO.FileAccess]::Write)
            try {
                $bytes = $Utf8NoBom.GetBytes($Content)
                $fs.Write($bytes, 0, $bytes.Length)
                $fs.Flush()
            }
            finally {
                try { $fs.Close() } catch { }
                try { $fs.Dispose() } catch { }
            }
            return [PSCustomObject]@{ Acquired = $true; Age = 0; Pid = [string]$PID }
        }
        catch [System.IO.IOException] {
            if (-not (Test-Path -LiteralPath $Path)) {
                Start-Sleep -Milliseconds 100
                continue
            }
            $age = ((Get-Date) - (Get-Item -LiteralPath $Path).LastWriteTime).TotalSeconds
            # 先判 PID 是否还活着：任务被 Ctrl+C / 计划任务“结束”杀掉时不会走 finally，
            # 锁会残留；只按 age 判会把下一次触发挡在门外（11-03/11-04 实测）。
            $pidText = 'unknown'
            try {
                $line = Get-Content -LiteralPath $Path -TotalCount 1 -ErrorAction SilentlyContinue
                if ($null -ne $line -and ([string]$line) -match '^pid=([0-9]+)') { $pidText = $Matches[1] }
            }
            catch { }
            if ($pidText -match '^[0-9]+$') {
                $owner = Get-Process -Id ([int]$pidText) -ErrorAction SilentlyContinue
                if ($null -eq $owner) {
                    Write-Log ('stale lock removed：{0}（pid={1} 已不存在，age={2:F0}s，视为残留）' -f $Path, $pidText, $age)
                    Remove-Item -LiteralPath $Path -Force -ErrorAction SilentlyContinue
                    continue
                }
            }
            if ($age -lt $TimeoutSeconds) {
                return [PSCustomObject]@{ Acquired = $false; Age = $age; Pid = $pidText }
            }
            Write-Log ('stale lock removed：{0}（age={1:F0}s >= {2} 分钟 / {3}s，视为残留）' -f $Path, $age, $LockTimeoutMinutes, $TimeoutSeconds)
            Remove-Item -LiteralPath $Path -Force -ErrorAction SilentlyContinue
            continue
        }
    }
    # 连续多次竞争仍未拿到：按“被占用”安全跳过（exit 0）
    return [PSCustomObject]@{ Acquired = $false; Age = $TimeoutSeconds; Pid = 'unknown' }
}

try {
    if (-not (Test-Path -LiteralPath $LogDir)) {
        New-Item -ItemType Directory -Path $LogDir -Force | Out-Null
    }
    if ([string]::IsNullOrWhiteSpace($TriggeredBy)) { $TriggeredBy = 'scheduled' }

    # ---- 0. 参数校验 -------------------------------------------------------
    try {
        $parsed = [datetime]::ParseExact($ScheduledDate, 'yyyy-MM-dd', $null)
        $ScheduledDate = $parsed.ToString('yyyy-MM-dd')
    }
    catch {
        throw ("-ScheduledDate 格式非法（应为 yyyy-MM-dd）：{0}" -f $ScheduledDate)
    }

    Write-Log ('开始：项目根={0}；scheduled_date={1}；run_date={2}；triggered_by={3}；reason={4}；dry_run={5}' -f `
        $ProjectRoot, $ScheduledDate, $RunDate, $TriggeredBy, $Reason, [bool]$DryRun)

    # ---- 0.2 窗口计数归属（方案 A）：跨日补跑必须显式指定 -------------------
    $runDate   = $RunDate
    $schedDate = $ScheduledDate
    $crossDay  = ($schedDate -ne $runDate)

    # 三态归一化：未传/$null → $null；true/false/1/0（含 $true/$false）→ [bool]
    $countsParam = $null
    if ($null -ne $CountsTowardWindow) {
        if ($CountsTowardWindow -is [bool]) {
            $countsParam = [bool]$CountsTowardWindow
        }
        else {
            $t = ([string]$CountsTowardWindow).Trim().ToLowerInvariant()
            if ($t -eq 'true' -or $t -eq '1') { $countsParam = $true }
            elseif ($t -eq 'false' -or $t -eq '0') { $countsParam = $false }
            elseif ([string]::IsNullOrWhiteSpace($t)) { $countsParam = $null }
            else {
                Write-Log ('-CountsTowardWindow 取值非法（仅 true|false）：{0}，已中止' -f [string]$CountsTowardWindow)
                exit 2
            }
        }
    }

    if ($crossDay -and $null -eq $countsParam) {
        Write-Log ('跨日补跑必须显式指定 -CountsTowardWindow true|false，已中止（scheduled_date={0} / run_date={1}）' -f $schedDate, $runDate)
        exit 2
    }
    if ($crossDay) {
        $counts = [bool]$countsParam
        Write-Log ('跨日补跑：scheduled_date={0} / run_date={1}；counts_toward_window={2}（显式指定）' -f $schedDate, $runDate, $counts)
    }
    elseif ($null -eq $countsParam) {
        $counts = $true
        Write-Log ('同日运行：scheduled_date={0} / run_date={1}；counts_toward_window=true（默认）' -f $schedDate, $runDate)
    }
    else {
        $counts = [bool]$countsParam
        Write-Log ('同日运行：scheduled_date={0} / run_date={1}；counts_toward_window={2}（显式指定）' -f $schedDate, $runDate, $counts)
    }

    # ---- 1. 读取台账（文件不存在 / 为空 / 字段缺失均视为空窗口） -------------
    $days = @()
    if (Test-Path -LiteralPath $LedgerPath) {
        $raw = Get-Content -LiteralPath $LedgerPath -Raw -Encoding UTF8
        if (-not [string]::IsNullOrWhiteSpace($raw)) {
            $ledger = $raw | ConvertFrom-Json
            if ($null -ne $ledger -and $null -ne $ledger.days) {
                $days = @($ledger.days | Where-Object { $null -ne $_ })
            }
        }
    }
    # invalidated=true 的记录：既不计数、也不参与去重（作废即不存在）
    $active       = @($days | Where-Object { -not (Test-Invalidated $_) })
    $invalidated  = @($days | Where-Object { Test-Invalidated $_ })
    $allEffective = @($active | ForEach-Object { Get-EffectiveScheduledDate $_ } | Where-Object { -not [string]::IsNullOrWhiteSpace($_) })
    $effective    = @($active | Where-Object { Test-CountsTowardWindow $_ } | ForEach-Object { Get-EffectiveScheduledDate $_ } | Where-Object { -not [string]::IsNullOrWhiteSpace($_) })
    $distinct     = @($effective | Sort-Object -Unique)
    $excluded     = @($allEffective | Where-Object { $distinct -notcontains $_ } | Sort-Object -Unique)
    Write-Log ('台账记录 {0} 条（其中 invalidated 已作废 {1} 条，不计数且不参与去重）；不同 effective_scheduled_date {2} 个（{3}）；滚动窗口 {4} 天（取最近 N 天评估，不阻断当日运行）；不计入窗口 {5} 个（{6}）；台账={7}' -f `
        $days.Count, $invalidated.Count, $distinct.Count, ($distinct -join ','), $WindowDays, $excluded.Count, ($excluded -join ','), $LedgerPath)

    # ---- 2. scheduled_date 去重（只看未作废记录） -------------------------
    if ($allEffective -contains $ScheduledDate) {
        $hit = @($active | Where-Object { (Get-EffectiveScheduledDate $_) -eq $ScheduledDate })
        $hitTag = ''
        if ($hit.Count -gt 0) { $hitTag = [string]$hit[0].tag }
        Write-Log ('scheduled_date={0} 已有记录(tag={1}) → 去重 exit 0（不跑门禁、不写报告、不改台账）' -f $ScheduledDate, $hitTag)
        exit 0
    }

    # ---- 3. 编号与 tag ------------------------------------------------------
    $n = $distinct.Count + 1
    if (-not [string]::IsNullOrWhiteSpace($tagOverride)) {
        $tag = $tagOverride
        Write-Log ('-Tag 覆盖生效：tag={0}（n 仍按窗口有效天数+1={1}；报告名与台账 tag 均用该值）' -f $tag, $n)
    }
    else {
        # 日期制 tag（2026-10-31 起）：n 只写台账作追溯，不再进入 tag/报告名
        $tag = 'D2R2L_' + ([datetime]$ScheduledDate).ToString('yyyyMMdd')
    }

    # ---- 5. 原子锁（先于 -DryRun：锁占用同样跳过；stale 则清理） ------------
    if ($LockTimeoutMinutes -lt 1) { $LockTimeoutMinutes = 30 }
    $lockTimeoutSeconds = $LockTimeoutMinutes * 60
    $lockContent = @(
        ('pid={0}' -f $PID),
        ('created={0}' -f (Get-Date).ToString('yyyy-MM-dd HH:mm:ss')),
        ('scheduled_date={0}' -f $ScheduledDate),
        ('run_date={0}' -f $RunDate),
        ('triggered_by={0}' -f $TriggeredBy)
    ) -join "`r`n"
    $lockResult = Enter-DailyGateLock -Path $LockPath -TimeoutSeconds $lockTimeoutSeconds -LockTimeoutMinutes $LockTimeoutMinutes -Content $lockContent
    if (-not $lockResult.Acquired) {
        Write-Log ('锁被占用：{0}（pid={1}，age={2:F0}s < {3} 分钟，阈值 {4}s）→ 本轮跳过 exit 0' -f $LockPath, $lockResult.Pid, $lockResult.Age, $LockTimeoutMinutes, $lockTimeoutSeconds)
        exit 0
    }
    $lockAcquired = $true
    Write-Log ('锁已获取（原子创建）：{0}（pid={1}，scheduled_date={2}）' -f $LockPath, $PID, $ScheduledDate)

    $gateExit = $null   # 供 finally 的终态日志使用（未跑到门禁时为 $null，不改变任何判定）
    try {
        # ---- 6. -DryRun：环境前置检查 + 只计算，不执行 ----------------------
        # 放在 try 内，确保 DryRun 路径同样经 finally 释放锁
        if ($DryRun) {
            if (-not (Wait-ForServices -Ports $ServicePorts -WaitSeconds $ServiceWaitSeconds -DesktopPath $DockerDesktopPath -EngineWait $EngineWaitSeconds -Launcher $DockerLauncher)) {
                Write-Log '环境前置检查失败，已中止（-DryRun 同样不跑门禁、不写报告、不改台账）'
                exit 2
            }
            Write-Log ('-DryRun：将执行 tag={0}；scheduled_date={1}；run_date={2}；counts_toward_window={3}；不跑门禁、不写报告、不改台账 → exit 0' -f `
                $tag, $ScheduledDate, $RunDate, $counts)
            $dryRw = Update-RollingWindow -Rows $days
            Write-RollingWindowLog -Window $dryRw
            exit 0
        }

        # ---- 7. 环境前置检查（持锁期间；超时 → exit 2，不跑门禁、不写台账） --
        if (-not (Wait-ForServices -Ports $ServicePorts -WaitSeconds $ServiceWaitSeconds -DesktopPath $DockerDesktopPath -EngineWait $EngineWaitSeconds -Launcher $DockerLauncher)) {
            Write-Log '环境前置检查失败，已中止（未跑门禁、未写报告、未写台账）'
            exit 2
        }

        # ---- 8. 跑当日门禁 -------------------------------------------------
        Write-Log ('开始第 {0} 天门禁，tag={1}，scheduled_date={2}' -f $n, $tag, $ScheduledDate)

        $before = @(Get-ChildItem -LiteralPath $ReportsDir -Filter 'daily_gate_*.json' -ErrorAction SilentlyContinue |
            ForEach-Object { $_.Name })
        $startedAt = Get-Date

        Push-Location -LiteralPath $ProjectRoot
        try {
            $env:PYTHONIOENCODING = 'utf-8'
            & $PythonExe $GateScript --tag $tag 2>&1 | Tee-Object -FilePath $LogPath -Append
            $gateExit = $LASTEXITCODE
        }
        finally {
            Pop-Location
        }
        Write-Log ('门禁退出码 {0}' -f $gateExit)

        # ---- 9. 定位本次新生成的报告 ---------------------------------------
        $fresh = @(Get-ChildItem -LiteralPath $ReportsDir -Filter 'daily_gate_*.json' -ErrorAction SilentlyContinue |
            Where-Object { $before -notcontains $_.Name } |
            Sort-Object LastWriteTime -Descending)
        if ($fresh.Count -eq 0) {
            Write-Log '未识别到本次新增报告（前缀 daily_gate_），可能门禁在写报告前异常'
            if ($gateExit -ne 0) { exit $gateExit }
            exit 2
        }
        $report = $fresh[0]

        $stamp    = $report.BaseName -replace '^daily_gate_', ''
        $destName = ('{0}_{1}.json' -f $tag, $stamp)
        $destPath = Join-Path $ReportsDir $destName
        Copy-Item -LiteralPath $report.FullName -Destination $destPath -Force
        Write-Log ('报告已归档：{0}（源 {1}）' -f $destName, $report.Name)

        # ---- 10. 读取判定并追加台账 ------------------------------------------
        $payload    = Get-Content -LiteralPath $destPath -Raw -Encoding UTF8 | ConvertFrom-Json
        $verdict    = [string]$payload.verdict.status
        $reportExit = [int]$payload.exit_code

        $countsTowardWindow = $counts

        $entry = [PSCustomObject]@{
            n                     = $n
            scheduled_date        = $ScheduledDate
            run_date              = $RunDate
            tag                   = $tag
            report                = ('eval/reports/' + $destName)
            verdict               = $verdict
            exit                  = $reportExit
            triggered_by          = $TriggeredBy
            reason                = $Reason
            counts_toward_window  = $countsTowardWindow
            invalidated           = $false
        }
        $days = @($days) + $entry
        # ---- 滚动 3 天窗口：标记 in_window 并写顶层 rolling_window ------------
        $rw = Update-RollingWindow -Rows $days
        $out  = [PSCustomObject][ordered]@{
            window         = 'D2R2L'
            rolling_window = $rw.Meta
            days           = @($days)
        }
        $json = $out | ConvertTo-Json -Depth 8
        [System.IO.File]::WriteAllText($LedgerPath, $json, $Utf8NoBom)
        Write-Log ('台账已更新：有效日期 {0} 个（滚动窗口取最近 {1} 天；scheduled_date={2}，tag={3}，counts_toward_window={4}），verdict={5}' -f `
            @($days | Where-Object { -not (Test-Invalidated $_) -and (Test-CountsTowardWindow $_) } | ForEach-Object { Get-EffectiveScheduledDate $_ } | Sort-Object -Unique).Count, `
            $WindowDays, $ScheduledDate, $tag, $countsTowardWindow, $verdict)
        Write-RollingWindowLog -Window $rw

        # ---- 11. 写可读摘要 -------------------------------------------------
        $sha       = (Get-FileHash -LiteralPath $destPath -Algorithm SHA256).Hash
        $smoke     = $payload.smoke
        $probes    = $payload.probes
        $known     = $payload.known_fails
        $duration  = $payload.meta.duration_s
        $holdout   = $payload.holdout_run

        # 探针层空 SQL 计数（answer_empty_sql / default_empty_sql 只在探针报告 meta 里）
        $answerEmpty  = '未读取'
        $defaultEmpty = '未读取'
        if ($probes -and $probes.report -and (Test-Path -LiteralPath $probes.report)) {
            $probeMeta = (Get-Content -LiteralPath $probes.report -Raw -Encoding UTF8 | ConvertFrom-Json).meta
            if ($null -ne $probeMeta.answer_empty_sql_ids) {
                $answerEmpty = @($probeMeta.answer_empty_sql_ids).Count
            }
            if ($null -ne $probeMeta.default_empty_sql_ids) {
                $defaultEmpty = @($probeMeta.default_empty_sql_ids).Count
            }
        }

        $md = New-Object System.Collections.Generic.List[string]
        $md.Add(('# {0} 门禁摘要（scheduled_date={1} / run_date={2}）' -f $tag, $ScheduledDate, $RunDate))
        $md.Add('')
        $md.Add('- 口径：**v2（D2R2-lite 新口径）**：旧口径 + `execution_error` + `answer_empty_sql` + `default_empty_sql`')
        $md.Add(('- 命令：`$env:PYTHONIOENCODING=''utf-8''; .venv\Scripts\python.exe eval\daily_gate.py --tag {0}`' -f $tag))
        $md.Add(('- 触发：`triggered_by={0}`；`reason={1}`；`counts_toward_window={2}`' -f $TriggeredBy, $Reason, $countsTowardWindow))
        $md.Add(('- 报告：`eval/reports/{0}`（sha256 `{1}`）' -f $destName, $sha))
        $md.Add(('- 耗时：{0}s；`holdout_run={1}`' -f $duration, $holdout))
        $md.Add('')
        $md.Add('## 判定')
        $md.Add('')
        $md.Add('| 项 | 值 |')
        $md.Add('| --- | --- |')
        $md.Add(('| verdict | **{0}** |' -f $verdict))
        $md.Add(('| exit code | **{0}** |' -f $reportExit))
        $md.Add(('| red | `{0}` |' -f (($payload.verdict.red | ForEach-Object { $_ }) -join '；')))
        $md.Add(('| yellow | `{0}` |' -f (($payload.verdict.yellow | ForEach-Object { $_ }) -join '；')))
        $md.Add('')
        if ($smoke) {
            $md.Add('## smoke（C5_dev 固定 12 条）')
            $md.Add('')
            $md.Add(('- 通过 **{0}/{1}**；执行错误 **{2}**；违规执行 **{3}**；严格 EA **{4}/{5}**' -f `
                $smoke.passed, $smoke.total, $smoke.exec_errors, $smoke.forbidden_executions, `
                $smoke.strict_ea_passed, $smoke.strict_ea_evaluated))
            $md.Add(('- 耗时：{0}s（exit {1}）' -f $smoke.duration_s, $smoke.return_code))
        }
        if ($probes) {
            $md.Add('')
            $md.Add(('## 探针（{0} 条 / 计分 {1}，repeat={2}）' -f $probes.probe_count, $probes.scored, $probes.repeat))
            $md.Add('')
            $md.Add(('- stable_pass / stable_fail / flaky：**{0} / {1} / {2}**' -f $probes.stable_pass, $probes.stable_fail, $probes.flaky))
            $md.Add(('- stable_pass_rate / flaky_rate：{0} / {1}（{2}）' -f $probes.stable_pass_rate, $probes.flaky_rate, $probes.flaky_tier))
            $md.Add(('- `answer_empty_sql`：**{0}**；`default_empty_sql`：**{1}**（探针层；dev60 由 `d2_answer_empty_check` 后处理）' -f $answerEmpty, $defaultEmpty))
            $md.Add(('- 耗时：{0}s（exit {1}）' -f $probes.duration_s, $probes.return_code))
            if ($probes.suites) {
                $md.Add('')
                $md.Add('| suite | 计分 | stable_pass | stable_fail | flaky | flaky_rate | 分档 |')
                $md.Add('| --- | --- | --- | --- | --- | --- | --- |')
                foreach ($name in $probes.suites.PSObject.Properties.Name) {
                    $b = $probes.suites.$name
                    $md.Add(('| {0} | {1} | {2} | {3} | {4} | {5} | {6} |' -f `
                        $name, $b.scored, $b.stable_pass, $b.stable_fail, $b.flaky, $b.flaky_rate, $b.flaky_tier))
                }
            }
        }
        if ($known) {
            $md.Add('')
            $md.Add('## KNOWN_FAILS')
            $md.Add('')
            $md.Add(('- 登记条数：{0}' -f @($known.known_fails.PSObject.Properties.Name | Where-Object { $_ }).Count))
            $md.Add(('- 命中：`{0}`' -f (@($known.registered_hit) -join '、')))
            $md.Add(('- 未登记 stable_fail：`{0}`' -f (@($known.unregistered) -join '、')))
            $md.Add(('- 可缩表：`{0}`' -f (@($known.shrink_candidates) -join '、')))
        }
        $md.Add('')
        $winDaysCount = @($rw.Meta.days | Where-Object { $_ }).Count
        $winSize      = if ($rw.Meta.size) { [int]$rw.Meta.size } else { $WindowDays }
        $validDateCnt = @($days | Where-Object { -not (Test-Invalidated $_) -and (Test-CountsTowardWindow $_) } | ForEach-Object { Get-EffectiveScheduledDate $_ } | Sort-Object -Unique).Count
        $md.Add(('窗口进度：**{0}/{1} 天**（滚动窗口最近 {1} 天；有效日期共 {2} 个；`counts_toward_window=false` 不计入；台账 `{3}`）' -f `
            $winDaysCount, $winSize, $validDateCnt, $LedgerPath))
        $md.Add('')
        $md.Add('> 本摘要由 `eval/schedule/run_daily_gate.ps1` 自动生成；门禁红则只做只读归因，不改码。')

        $mdPath = Join-Path $ReportsDir ($tag + '_摘要.md')
        [System.IO.File]::WriteAllText($mdPath, ($md -join "`r`n"), $Utf8Bom)
        Write-Log ('摘要已写入：{0}' -f $mdPath)

        # ---- 12. 退出码透传 -------------------------------------------------
        if ($gateExit -ne 0) {
            Write-Log ('门禁非 0（{0}），原样透传退出码' -f $gateExit)
            exit $gateExit
        }
        Write-Log ('完成：{0} scheduled_date={1} verdict={2}' -f $tag, $ScheduledDate, $verdict)
        exit 0
    }
    finally {
        # 终态日志（2026-11-01 事故补丁）：任何离开 try 的路径都留一行，
        # 避免“锁已释放但没有终态说明”的排查盲区；仅日志，不改变退出码与判定。
        Write-Log ('finally：退出前状态（lockAcquired={0}；gateExit={1}；scheduled_date={2}；pid={3}）' -f `
            $lockAcquired, $(if ($null -eq $gateExit) { 'null' } else { $gateExit }), $ScheduledDate, $PID)
        if ($lockAcquired -and (Test-Path -LiteralPath $LockPath)) {
            Remove-Item -LiteralPath $LockPath -Force -ErrorAction SilentlyContinue
            $lockAcquired = $false
            Write-Log ('锁已释放：{0}' -f $LockPath)
        }
    }
}
catch {
    $msg = $_.Exception.Message
    Write-Log ('脚本异常：' + $msg)
    exit 2
}
