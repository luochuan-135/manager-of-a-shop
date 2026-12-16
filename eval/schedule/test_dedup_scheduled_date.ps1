# =============================================================================
# run_daily_gate.ps1 的 scheduled_date 去重/锁/窗口/环境前置检查/Docker 自愈 兼容性测试
# （29 例 + 3 条安全校验；C7 已按 2026-10-31 滚动窗口改写，新增 C18–C21、C22–C24）
#
# 原则：
#   1. 全部使用临时目录中的台账（-LedgerPath）与临时日志目录（-LogDir）；
#   2. 一律 -DryRun，不调用 daily_gate.py、不生成门禁报告；
#   3. 不触碰真实台账 eval/reports/D2R2L_DAYS.json（开头/结尾校验 sha256）；
#   4. 仅锁测试会在真实锁路径 eval/reports/schedule/.daily_gate.lock 上
#      创建/老化/清理锁文件（try/finally 保证清理）。
#   5. 环境前置检查：套件启动时起一个**临时 TcpListener（随机端口）**，
#      除 C13（故意用不可达端口 1 造超时）外，全部用例传 -ServicePorts <该端口>，
#      既证明“端口可达 → 继续”，又不依赖本机 Docker 是否真的起来了，用例可重复。
#      注意：HTTP 200 校验**只在端口号属于默认集合 9200/6333/8081 时启用**，
#      随机端口只做 TCP，所以临时监听器无需真实 HTTP 服务。
#   6. Docker 引擎探测：套件启动时把一个“假 docker.cmd（恒 exit 0）”前置到子进程
#      PATH，使既有用例不依赖本机 Docker 状态；S4/S5/S7 再各自前置自己的假 docker.cmd
#      （S4/S7 首次失败、启动器写标记后成功；S5 恒失败）。
#      另前置“假 wsl.cmd（恒 exit 0）”：引擎异常自愈分支会执行 `wsl --shutdown`，
#      单测绝不能真的关停本机 WSL（会杀掉 Docker Desktop 后端），故用假 CLI 吸收。
#   7. 拉起方式：S4 用 -DockerLauncher start（不走 WMI）；S6 用 -DockerLauncher wmi +
#      不存在的路径；S7 用 -DockerLauncher wmi + 存在的 .cmd（WMI 无法执行 .cmd，
#      返回非 0 → 回退 Start-Process 可执行）。
#
# 输出：每条 PASS/FAIL + 汇总；全通过 exit 0，否则 exit 1。
# 本文件须保持 UTF-8 BOM（PowerShell 5.1 才正确识别中文）。
# =============================================================================

$ErrorActionPreference = 'Stop'

$ScriptDir   = Split-Path -Parent $MyInvocation.MyCommand.Path
$ProjectRoot = (Resolve-Path -LiteralPath (Join-Path $ScriptDir '..\..')).Path
$Runner      = Join-Path $ScriptDir 'run_daily_gate.ps1'
$RealReports = Join-Path $ProjectRoot 'eval\reports'
$RealLedger  = Join-Path $RealReports 'D2R2L_DAYS.json'
$LockPath    = Join-Path (Join-Path $RealReports 'schedule') '.daily_gate.lock'

$TempRoot = Join-Path $env:TEMP ('d2r2l_dedup_' + (Get-Date).ToString('yyyyMMdd_HHmmss'))
New-Item -ItemType Directory -Path $TempRoot -Force | Out-Null

$Utf8NoBom = New-Object System.Text.UTF8Encoding($false)

# 假 docker CLI（引擎恒可用）：让既有用例不依赖本机 Docker 是否运行
$fakeOkDir = Join-Path $TempRoot 'fakebin_ok'
New-Item -ItemType Directory -Path $fakeOkDir -Force | Out-Null
[System.IO.File]::WriteAllText((Join-Path $fakeOkDir 'docker.cmd'),
    "@echo off`r`necho 28.5.1`r`nexit /b 0`r`n", $Utf8NoBom)
# 假 wsl：吸收 engine_recovery 分支里的 `wsl --shutdown`，绝不真的关停本机 WSL
[System.IO.File]::WriteAllText((Join-Path $fakeOkDir 'wsl.cmd'),
    "@echo off`r`nexit /b 0`r`n", $Utf8NoBom)
$envPathBackup = $env:PATH
$env:PATH = $fakeOkDir + ';' + $env:PATH

# 临时 TCP 监听器（随机端口）：供除 C13 外的全部用例当作“环境已就绪”的服务端口；
# 随机端口不属于默认集合 9200/6333/8081，按实现只做 TCP 探测，不发 HTTP 请求。
$listener = New-Object System.Net.Sockets.TcpListener([System.Net.IPAddress]::Loopback, 0)
$listener.Start()
$svcPort = [int]$listener.LocalEndpoint.Port

$results = New-Object System.Collections.Generic.List[string]
$script:failCount = 0

function Add-Result {
    param([string]$Name, [bool]$Pass, [string]$Detail)
    $flag = 'FAIL'
    if ($Pass) { $flag = 'PASS' }
    if (-not $Pass) { $script:failCount++ }
    $line = ('[{0}] {1} :: {2}' -f $flag, $Name, $Detail)
    $results.Add($line)
    Write-Host $line
}

function Write-TempLedger {
    param([string]$Path, $Days)
    $obj = [PSCustomObject]@{
        window = 'D2R2L'
        days   = @($Days)
    }
    $json = $obj | ConvertTo-Json -Depth 6
    [System.IO.File]::WriteAllText($Path, $json, $Utf8NoBom)
}

function New-Day {
    param([int]$N, [string]$Date, [string]$Tag, $Extra)
    $o = [ordered]@{
        n      = $N
        date   = $Date
        tag    = $Tag
        report = ('eval/reports/{0}_20261029_000000.json' -f $Tag)
        verdict = 'green'
        exit   = 0
    }
    if ($null -ne $Extra) {
        foreach ($k in $Extra.Keys) { $o[$k] = $Extra[$k] }
    }
    return [PSCustomObject]$o
}

function Invoke-Runner {
    param([string[]]$RunnerArgs)
    $out = & powershell.exe -NoProfile -ExecutionPolicy Bypass -File $Runner @RunnerArgs 2>&1 | Out-String
    return [PSCustomObject]@{ Output = $out; Code = $LASTEXITCODE }
}

function Get-LogText {
    param([string]$Dir)
    $f = Get-ChildItem -LiteralPath $Dir -Filter 'daily_gate_*.log' -ErrorAction SilentlyContinue |
        Sort-Object LastWriteTime -Descending | Select-Object -First 1
    if ($null -eq $f) { return '' }
    return (Get-Content -LiteralPath $f.FullName -Raw -Encoding UTF8)
}

# 只取“滚动窗口：最近 3 天 …”那一行（避免被台账统计行里的日期干扰）
function Get-RollingLine {
    param([string]$Text)
    $line = @($Text -split "`r?`n" | Where-Object { $_ -match '滚动窗口：最近 3 天' } | Select-Object -First 1)
    if ($line.Count -eq 0) { return '' }
    return [string]$line[0]
}

# ---- 基线快照 ---------------------------------------------------------------
$realLedgerShaBefore = $null
if (Test-Path -LiteralPath $RealLedger) {
    $realLedgerShaBefore = (Get-FileHash -LiteralPath $RealLedger -Algorithm SHA256).Hash
}
$reportNamesBefore = @(Get-ChildItem -LiteralPath $RealReports -File -ErrorAction SilentlyContinue |
    Where-Object { $_.Name -match '^daily_gate_' -or $_.Name -match '^D2R2L_' } |
    ForEach-Object { $_.Name })

Write-Host ('临时目录：{0}' -f $TempRoot)
Write-Host ('真实台账 sha（前）：{0}' -f $realLedgerShaBefore)
Write-Host ''

$lockCreatedByTest = $false

try {
    # =========================================================================
    # 用例 1：旧 Day1（只有 date=2026-10-29）→ effective=date；本次同日 → 去重 exit 0
    # =========================================================================
    $log1 = Join-Path $TempRoot 'log1'; New-Item -ItemType Directory -Path $log1 -Force | Out-Null
    $led1 = Join-Path $TempRoot 'ledger1.json'
    Write-TempLedger -Path $led1 -Days @( (New-Day -N 1 -Date '2026-10-29' -Tag 'D2R2L_DAY1' -Extra $null) )
    $r1 = Invoke-Runner @('-DryRun', '-ScheduledDate', '2026-10-29', '-CountsTowardWindow', 'true', '-ServicePorts', $svcPort, '-LedgerPath', $led1, '-LogDir', $log1)
    $t1 = Get-LogText $log1
    $ok1 = ($r1.Code -eq 0) -and ($t1 -match 'scheduled_date=2026-10-29 已有记录') -and ($t1 -match 'tag=D2R2L_DAY1')
    Add-Result 'C1 旧Day1按date回退去重' $ok1 ('exit={0}; 命中回退日志={1}' -f $r1.Code, ($t1 -match 'scheduled_date=2026-10-29 已有记录'))

    # =========================================================================
    # 用例 2：同一 scheduled_date 第二次触发 → exit 0
    # =========================================================================
    $log2 = Join-Path $TempRoot 'log2'; New-Item -ItemType Directory -Path $log2 -Force | Out-Null
    $led2 = Join-Path $TempRoot 'ledger2.json'
    Write-TempLedger -Path $led2 -Days @(
        (New-Day -N 1 -Date '2026-10-29' -Tag 'D2R2L_DAY1' -Extra $null),
        (New-Day -N 2 -Date '2026-10-30' -Tag 'D2R2L_DAY2' -Extra @{ scheduled_date = '2026-10-30'; run_date = '2026-10-30' })
    )
    $r2 = Invoke-Runner @('-DryRun', '-ScheduledDate', '2026-10-30', '-CountsTowardWindow', 'true', '-ServicePorts', $svcPort, '-LedgerPath', $led2, '-LogDir', $log2)
    $t2 = Get-LogText $log2
    $ok2 = ($r2.Code -eq 0) -and ($t2 -match 'scheduled_date=2026-10-30 已有记录')
    Add-Result 'C2 同scheduled_date二次触发去重' $ok2 ('exit={0}; 去重日志={1}' -f $r2.Code, ($t2 -match 'scheduled_date=2026-10-30 已有记录'))

    # =========================================================================
    # 用例 3：不同 scheduled_date（2026-10-30）→ 应执行 tag=D2R2L_20261030
    # =========================================================================
    $log3 = Join-Path $TempRoot 'log3'; New-Item -ItemType Directory -Path $log3 -Force | Out-Null
    $led3 = Join-Path $TempRoot 'ledger3.json'
    Write-TempLedger -Path $led3 -Days @( (New-Day -N 1 -Date '2026-10-29' -Tag 'D2R2L_DAY1' -Extra $null) )
    $r3 = Invoke-Runner @('-DryRun', '-ScheduledDate', '2026-10-30', '-CountsTowardWindow', 'true', '-ServicePorts', $svcPort, '-LedgerPath', $led3, '-LogDir', $log3)
    $ok3 = ($r3.Code -eq 0) -and ($r3.Output -match 'tag=D2R2L_20261030') -and ($r3.Output -notmatch '_MANUAL')
    Add-Result 'C3 新scheduled_date使用日期制tag' $ok3 ('exit={0}; 输出含 tag=D2R2L_20261030={1}' -f $r3.Code, ($r3.Output -match 'tag=D2R2L_20261030'))

    # =========================================================================
    # 用例 4：manual_backfill + reason → 仍用日期制 tag（不再追加 _MANUAL）
    # =========================================================================
    $log4 = Join-Path $TempRoot 'log4'; New-Item -ItemType Directory -Path $log4 -Force | Out-Null
    $led4 = Join-Path $TempRoot 'ledger4.json'
    Write-TempLedger -Path $led4 -Days @( (New-Day -N 1 -Date '2026-10-29' -Tag 'D2R2L_DAY1' -Extra $null) )
    $r4 = Invoke-Runner @('-DryRun', '-ScheduledDate', '2026-10-30', '-TriggeredBy', 'manual_backfill', '-Reason', 'not_triggered', '-CountsTowardWindow', 'true', '-ServicePorts', $svcPort, '-LedgerPath', $led4, '-LogDir', $log4)
    $ok4 = ($r4.Code -eq 0) -and ($r4.Output -match 'tag=D2R2L_20261030') -and ($r4.Output -notmatch '_MANUAL')
    Add-Result 'C4 手动补跑仍用日期制tag' $ok4 ('exit={0}; 输出含 tag=D2R2L_20261030={1}; 无_MANUAL={2}' -f $r4.Code, ($r4.Output -match 'tag=D2R2L_20261030'), ($r4.Output -notmatch '_MANUAL'))

    # =========================================================================
    # 用例 5：锁存在且未超时 → exit 0 且日志说明
    # =========================================================================
    $log5 = Join-Path $TempRoot 'log5'; New-Item -ItemType Directory -Path $log5 -Force | Out-Null
    $led5 = Join-Path $TempRoot 'ledger5.json'
    Write-TempLedger -Path $led5 -Days @( (New-Day -N 1 -Date '2026-10-29' -Tag 'D2R2L_DAY1' -Extra $null) )
    [System.IO.File]::WriteAllText($LockPath, ("pid={0}`r`ncreated=fake" -f $PID), $Utf8NoBom)
    $lockCreatedByTest = $true
    (Get-Item -LiteralPath $LockPath).LastWriteTime = (Get-Date).AddMinutes(-20)
    $r5 = Invoke-Runner @('-DryRun', '-ScheduledDate', '2026-10-30', '-CountsTowardWindow', 'true', '-ServicePorts', $svcPort, '-LedgerPath', $led5, '-LogDir', $log5)
    $t5 = Get-LogText $log5
    $ok5 = ($r5.Code -eq 0) -and ($t5 -match '锁被占用') -and ($r5.Output -notmatch '将执行')
    if (Test-Path -LiteralPath $LockPath) { Remove-Item -LiteralPath $LockPath -Force }
    $lockCreatedByTest = $false
    Add-Result 'C5 锁未超时则跳过' $ok5 ('exit={0}; 锁占用日志={1}; 未进入执行={2}' -f $r5.Code, ($t5 -match '锁被占用'), ($r5.Output -notmatch '将执行'))

    # =========================================================================
    # 用例 6：锁超时（LastWriteTime 改到 3 小时前）→ 清理残留并继续（DryRun）
    # =========================================================================
    $log6 = Join-Path $TempRoot 'log6'; New-Item -ItemType Directory -Path $log6 -Force | Out-Null
    $led6 = Join-Path $TempRoot 'ledger6.json'
    Write-TempLedger -Path $led6 -Days @( (New-Day -N 1 -Date '2026-10-29' -Tag 'D2R2L_DAY1' -Extra $null) )
    [System.IO.File]::WriteAllText($LockPath, ("pid={0}`r`ncreated=stale" -f $PID), $Utf8NoBom)
    $lockCreatedByTest = $true
    (Get-Item -LiteralPath $LockPath).LastWriteTime = (Get-Date).AddHours(-3)
    $r6 = Invoke-Runner @('-DryRun', '-ScheduledDate', '2026-10-30', '-CountsTowardWindow', 'true', '-ServicePorts', $svcPort, '-LedgerPath', $led6, '-LogDir', $log6)
    $t6 = Get-LogText $log6
    $ok6 = ($r6.Code -eq 0) -and ($t6 -match 'stale lock removed') -and ($t6 -match '30 分钟') -and ($r6.Output -match 'tag=D2R2L_20261030')
    if (Test-Path -LiteralPath $LockPath) { Remove-Item -LiteralPath $LockPath -Force }
    $lockCreatedByTest = $false
    Add-Result 'C6 残留锁超时(3h>=30m)后清理并继续' $ok6 ('exit={0}; stale日志={1}; 30m阈值={2}; 继续执行={3}' -f $r6.Code, ($t6 -match 'stale lock removed'), ($t6 -match '30 分钟'), ($r6.Output -match 'tag=D2R2L_20261030'))

    # =========================================================================
    # 用例 C6b：锁未超时但 pid 已不存在 → 立即清理并继续（11-04 Ctrl+C 残留锁修复）
    # =========================================================================
    $log6b = Join-Path $TempRoot 'log6b'; New-Item -ItemType Directory -Path $log6b -Force | Out-Null
    $led6b = Join-Path $TempRoot 'ledger6b.json'
    Write-TempLedger -Path $led6b -Days @( (New-Day -N 1 -Date '2026-10-29' -Tag 'D2R2L_DAY1' -Extra $null) )
    [System.IO.File]::WriteAllText($LockPath, "pid=999998`r`ncreated=orphan", $Utf8NoBom)
    $lockCreatedByTest = $true
    (Get-Item -LiteralPath $LockPath).LastWriteTime = (Get-Date).AddMinutes(-5)
    $r6b = Invoke-Runner @('-DryRun', '-ScheduledDate', '2026-10-30', '-CountsTowardWindow', 'true', '-ServicePorts', $svcPort, '-LedgerPath', $led6b, '-LogDir', $log6b)
    $t6b = Get-LogText $log6b
    $ok6b = ($r6b.Code -eq 0) -and ($t6b -match 'pid=999998 已不存在') -and ($r6b.Output -match 'tag=D2R2L_20261030')
    if (Test-Path -LiteralPath $LockPath) { Remove-Item -LiteralPath $LockPath -Force }
    $lockCreatedByTest = $false
    Add-Result 'C6b 锁PID已死则立即清理' $ok6b ('exit={0}; 死PID日志={1}; 继续执行={2}' -f $r6b.Code, ($t6b -match 'pid=999998 已不存在'), ($r6b.Output -match 'tag=D2R2L_20261030'))

    # =========================================================================
    # 用例 7（改写，2026-10-31 滚动窗口）：台账已有 3 个有效日期
    # （10-29/30/31）→ 11-01 **不再跳过**，应执行 tag=D2R2L_20261101，并打印滚动窗口
    # =========================================================================
    $log7 = Join-Path $TempRoot 'log7'; New-Item -ItemType Directory -Path $log7 -Force | Out-Null
    $led7 = Join-Path $TempRoot 'ledger7.json'
    Write-TempLedger -Path $led7 -Days @(
        (New-Day -N 1 -Date '2026-10-29' -Tag 'D2R2L_DAY1' -Extra $null),
        (New-Day -N 2 -Date '2026-10-30' -Tag 'D2R2L_DAY2_FIX' -Extra @{ scheduled_date = '2026-10-30'; counts_toward_window = $true }),
        (New-Day -N 3 -Date '2026-10-31' -Tag 'D2R2L_DAY3' -Extra @{ scheduled_date = '2026-10-31'; counts_toward_window = $true })
    )
    $r7 = Invoke-Runner @('-DryRun', '-ScheduledDate', '2026-11-01', '-CountsTowardWindow', 'true', '-ServicePorts', $svcPort, '-LedgerPath', $led7, '-LogDir', $log7)
    $t7 = Get-LogText $log7
    $ok7 = ($r7.Code -eq 0) -and ($r7.Output -match 'tag=D2R2L_20261101') -and ($t7 -match '滚动窗口') -and ($t7 -notmatch '窗口已满')
    Add-Result 'C7 窗口满3天后11-01仍执行' $ok7 ('exit={0}; tag=D2R2L_20261101={1}; 含滚动窗口={2}; 无窗口满跳过={3}' -f `
        $r7.Code, ($r7.Output -match 'tag=D2R2L_20261101'), ($t7 -match '滚动窗口'), ($t7 -notmatch '窗口已满'))

    # =========================================================================
    # 用例 8：跨日补跑缺 -CountsTowardWindow → exit 2（防炸雷核心）
    # =========================================================================
    $log8 = Join-Path $TempRoot 'log8'; New-Item -ItemType Directory -Path $log8 -Force | Out-Null
    $led8 = Join-Path $TempRoot 'ledger8.json'
    Write-TempLedger -Path $led8 -Days @( (New-Day -N 1 -Date '2026-10-29' -Tag 'D2R2L_DAY1' -Extra $null) )
    # 跨日日期用“明天”而非固定 2026-10-30：固定日期在 2026-10-30 当天等于 run_date，
    # 会退化成同日默认 counts=true（用例失效），故改为相对今天的恒跨日日期。
    $crossDayDate = (Get-Date).AddDays(1).ToString('yyyy-MM-dd')
    $r8 = Invoke-Runner @('-DryRun', '-ScheduledDate', $crossDayDate, '-ServicePorts', $svcPort, '-LedgerPath', $led8, '-LogDir', $log8)
    $t8 = Get-LogText $log8
    $ok8 = ($r8.Code -eq 2) -and ($t8 -match '跨日补跑必须显式指定')
    Add-Result 'C8 跨日缺CountsTowardWindow则exit2' $ok8 ('scheduled_date={0}; exit={1}; 中止日志={2}' -f $crossDayDate, $r8.Code, ($t8 -match '跨日补跑必须显式指定'))

    # =========================================================================
    # 用例 9：跨日显式传 -CountsTowardWindow true → 通过并打印 tag
    # =========================================================================
    $log9 = Join-Path $TempRoot 'log9'; New-Item -ItemType Directory -Path $log9 -Force | Out-Null
    $led9 = Join-Path $TempRoot 'ledger9.json'
    Write-TempLedger -Path $led9 -Days @( (New-Day -N 1 -Date '2026-10-29' -Tag 'D2R2L_DAY1' -Extra $null) )
    $r9 = Invoke-Runner @('-DryRun', '-ScheduledDate', '2026-10-30', '-CountsTowardWindow', 'true', '-ServicePorts', $svcPort, '-LedgerPath', $led9, '-LogDir', $log9)
    $t9 = Get-LogText $log9
    $ok9 = ($r9.Code -eq 0) -and ($r9.Output -match 'tag=D2R2L_20261030') -and ($t9 -match 'counts_toward_window=True')
    Add-Result 'C9 跨日传true则通过' $ok9 ('exit={0}; tag={1}; counts=True={2}' -f $r9.Code, ($r9.Output -match 'tag=D2R2L_20261030'), ($t9 -match 'counts_toward_window=True'))

    # =========================================================================
    # 用例 10：counts_toward_window=false 不计入窗口（3 条记录只有 2 天计入）
    # =========================================================================
    $log10 = Join-Path $TempRoot 'log10'; New-Item -ItemType Directory -Path $log10 -Force | Out-Null
    $led10 = Join-Path $TempRoot 'ledger10.json'
    Write-TempLedger -Path $led10 -Days @(
        (New-Day -N 1 -Date '2026-10-29' -Tag 'D2R2L_DAY1' -Extra $null),
        (New-Day -N 2 -Date '2026-10-30' -Tag 'D2R2L_DAY2' -Extra @{ scheduled_date = '2026-10-30'; counts_toward_window = $false }),
        (New-Day -N 3 -Date '2026-10-31' -Tag 'D2R2L_DAY3' -Extra @{ scheduled_date = '2026-10-31'; counts_toward_window = $true })
    )
    $r10 = Invoke-Runner @('-DryRun', '-ScheduledDate', '2026-11-01', '-CountsTowardWindow', 'true', '-ServicePorts', $svcPort, '-LedgerPath', $led10, '-LogDir', $log10)
    $t10 = Get-LogText $log10
    $ok10 = ($r10.Code -eq 0) -and ($r10.Output -match 'tag=D2R2L_20261101') -and ($t10 -match '不同 effective_scheduled_date 2 个') -and ($t10 -match '不计入窗口 1 个')
    Add-Result 'C10 counts=false不计入窗口' $ok10 ('exit={0}; 计入2天={1}; 排除1天={2}; tag=D2R2L_20261101={3}' -f $r10.Code, ($t10 -match '不同 effective_scheduled_date 2 个'), ($t10 -match '不计入窗口 1 个'), ($r10.Output -match 'tag=D2R2L_20261101'))

    # =========================================================================
    # 用例 11：台账含 invalidated=true 的同 scheduled_date 记录 → 不阻塞，正常推进
    # =========================================================================
    $log11 = Join-Path $TempRoot 'log11'; New-Item -ItemType Directory -Path $log11 -Force | Out-Null
    $led11 = Join-Path $TempRoot 'ledger11.json'
    Write-TempLedger -Path $led11 -Days @(
        (New-Day -N 1 -Date '2026-10-29' -Tag 'D2R2L_DAY1' -Extra $null),
        (New-Day -N 2 -Date '2026-10-30' -Tag 'D2R2L_DAY2' -Extra @{
            scheduled_date = '2026-10-30'; run_date = '2026-10-30'
            counts_toward_window = $false; invalidated = $true
            invalidated_reason = 'environment_not_ready_invalid'
        })
    )
    $r11 = Invoke-Runner @('-DryRun', '-ScheduledDate', '2026-10-30', '-CountsTowardWindow', 'true', '-ServicePorts', $svcPort, '-LedgerPath', $led11, '-LogDir', $log11)
    $t11 = Get-LogText $log11
    $ok11 = ($r11.Code -eq 0) -and ($r11.Output -match '将执行') -and ($t11 -notmatch '已有记录') -and ($t11 -match '已作废 1 条')
    Add-Result 'C11 invalidated同日记录不阻塞重跑' $ok11 ('exit={0}; 打印将执行={1}; 未命中去重={2}; 已作废1条={3}' -f $r11.Code, ($r11.Output -match '将执行'), ($t11 -notmatch '已有记录'), ($t11 -match '已作废 1 条'))

    # =========================================================================
    # 用例 12：invalidated=true 不计入窗口（即使 counts_toward_window=true）
    #          与 C10（counts=false 且未作废）区分：后者“不计窗口但仍去重”
    # =========================================================================
    $log12 = Join-Path $TempRoot 'log12'; New-Item -ItemType Directory -Path $log12 -Force | Out-Null
    $led12 = Join-Path $TempRoot 'ledger12.json'
    Write-TempLedger -Path $led12 -Days @(
        (New-Day -N 1 -Date '2026-10-29' -Tag 'D2R2L_DAY1' -Extra $null),
        (New-Day -N 2 -Date '2026-10-30' -Tag 'D2R2L_DAY2' -Extra @{
            scheduled_date = '2026-10-30'; counts_toward_window = $true; invalidated = $true
        })
    )
    $r12 = Invoke-Runner @('-DryRun', '-ScheduledDate', '2026-10-31', '-CountsTowardWindow', 'true', '-ServicePorts', $svcPort, '-LedgerPath', $led12, '-LogDir', $log12)
    $t12 = Get-LogText $log12
    $ok12 = ($r12.Code -eq 0) -and ($r12.Output -match 'tag=D2R2L_20261031') -and ($t12 -match '不同 effective_scheduled_date 1 个') -and ($t12 -notmatch '窗口已满')
    Add-Result 'C12 invalidated不计入窗口' $ok12 ('exit={0}; 有效1天={1}; tag=D2R2L_20261031={2}; 未判窗口满={3}' -f $r12.Code, ($t12 -match '不同 effective_scheduled_date 1 个'), ($r12.Output -match 'tag=D2R2L_20261031'), ($t12 -notmatch '窗口已满'))

    # =========================================================================
    # 用例 13：环境前置检查超时 → exit 2 且未写台账（用不可达端口 1 + 等待 1s）
    # =========================================================================
    $log13 = Join-Path $TempRoot 'log13'; New-Item -ItemType Directory -Path $log13 -Force | Out-Null
    $led13 = Join-Path $TempRoot 'ledger13.json'
    Write-TempLedger -Path $led13 -Days @( (New-Day -N 1 -Date '2026-10-29' -Tag 'D2R2L_DAY1' -Extra $null) )
    $led13ShaBefore = (Get-FileHash -LiteralPath $led13 -Algorithm SHA256).Hash
    $r13 = Invoke-Runner @('-DryRun', '-ScheduledDate', '2026-10-30', '-CountsTowardWindow', 'true', '-ServicePorts', '1', '-ServiceWaitSeconds', '1', '-LedgerPath', $led13, '-LogDir', $log13)
    $t13 = Get-LogText $log13
    $led13ShaAfter = (Get-FileHash -LiteralPath $led13 -Algorithm SHA256).Hash
    $ok13 = ($r13.Code -eq 2) -and ($t13 -match '环境未就绪') -and ($r13.Output -notmatch '将执行') -and ($led13ShaBefore -eq $led13ShaAfter)
    Add-Result 'C13 环境超时则exit2且不写台账' $ok13 ('exit={0}; 未就绪日志={1}; 未打印将执行={2}; 台账sha未变={3}' -f $r13.Code, ($t13 -match '环境未就绪'), ($r13.Output -notmatch '将执行'), ($led13ShaBefore -eq $led13ShaAfter))

    # =========================================================================
    # 用例 14：环境前置检查通过 → 正常继续（临时 TcpListener 随机端口）
    #          随机端口非默认集合，只做 TCP；日志应含“环境就绪”
    # =========================================================================
    $log14 = Join-Path $TempRoot 'log14'; New-Item -ItemType Directory -Path $log14 -Force | Out-Null
    $led14 = Join-Path $TempRoot 'ledger14.json'
    Write-TempLedger -Path $led14 -Days @( (New-Day -N 1 -Date '2026-10-29' -Tag 'D2R2L_DAY1' -Extra $null) )
    $r14 = Invoke-Runner @('-DryRun', '-ScheduledDate', '2026-10-30', '-CountsTowardWindow', 'true', '-ServicePorts', $svcPort, '-ServiceWaitSeconds', '5', '-LedgerPath', $led14, '-LogDir', $log14)
    $t14 = Get-LogText $log14
    $ok14 = ($r14.Code -eq 0) -and ($t14 -match '环境就绪') -and ($r14.Output -match 'tag=D2R2L_20261030')
    Add-Result 'C14 环境就绪则继续' $ok14 ('exit={0}; 环境就绪={1}; tag=D2R2L_20261030={2}; 端口={3}' -f $r14.Code, ($t14 -match '环境就绪'), ($r14.Output -match 'tag=D2R2L_20261030'), $svcPort)

    # =========================================================================
    # 用例 15：-Tag 覆盖生效（DryRun 输出含指定 tag，n 仍按有效天数+1）
    # =========================================================================
    $log15 = Join-Path $TempRoot 'log15'; New-Item -ItemType Directory -Path $log15 -Force | Out-Null
    $led15 = Join-Path $TempRoot 'ledger15.json'
    Write-TempLedger -Path $led15 -Days @( (New-Day -N 1 -Date '2026-10-29' -Tag 'D2R2L_DAY1' -Extra $null) )
    $r15 = Invoke-Runner @('-DryRun', '-ScheduledDate', '2026-10-30', '-CountsTowardWindow', 'true', '-Tag', 'D2R2L_20261030_FIX', '-ServicePorts', $svcPort, '-LedgerPath', $led15, '-LogDir', $log15)
    $t15 = Get-LogText $log15
    $ok15 = ($r15.Code -eq 0) -and ($r15.Output -match 'tag=D2R2L_20261030_FIX') -and ($t15 -match '-Tag 覆盖生效')
    Add-Result 'C15 -Tag覆盖生效' $ok15 ('exit={0}; 输出含指定tag={1}; 覆盖日志={2}' -f $r15.Code, ($r15.Output -match 'tag=D2R2L_20261030_FIX'), ($t15 -match '-Tag 覆盖生效'))

    # =========================================================================
    # 用例 S4：Docker 自愈成功分支（-DockerLauncher start，不走 WMI）
    #   假 docker CLI：启动器写标记前恒失败、写标记后返回版本号；
    #   假启动器 fake-docker.cmd 写 %TEMP%\d2r2l_fake_launched.txt
    #   断言：标记文件生成、exit 0、日志含 launcher=Start-Process；
    #         不出现 WMI 尝试/回退日志（start 分支不尝试 WMI）。
    # =========================================================================
    $logS4 = Join-Path $TempRoot 'logS4'; New-Item -ItemType Directory -Path $logS4 -Force | Out-Null
    $ledS4 = Join-Path $TempRoot 'ledgerS4.json'
    Write-TempLedger -Path $ledS4 -Days @( (New-Day -N 1 -Date '2026-10-29' -Tag 'D2R2L_DAY1' -Extra $null) )
    $markerS4 = Join-Path $env:TEMP 'd2r2l_fake_launched.txt'
    if (Test-Path -LiteralPath $markerS4) { Remove-Item -LiteralPath $markerS4 -Force }
    $fakeBinS4 = Join-Path $TempRoot 'fakebin_s4'
    New-Item -ItemType Directory -Path $fakeBinS4 -Force | Out-Null
    [System.IO.File]::WriteAllText((Join-Path $fakeBinS4 'docker.cmd'),
        "@echo off`r`nif not exist `"$markerS4`" exit /b 1`r`necho 28.5.1`r`nexit /b 0`r`n", $Utf8NoBom)
    [System.IO.File]::WriteAllText((Join-Path $fakeBinS4 'wsl.cmd'),
        "@echo off`r`nexit /b 0`r`n", $Utf8NoBom)
    $launcherS4 = Join-Path $TempRoot 'fake-docker.cmd'
    [System.IO.File]::WriteAllText($launcherS4,
        "@echo off`r`necho launched > %TEMP%\d2r2l_fake_launched.txt`r`n", $Utf8NoBom)
    $oldPathS4 = $env:PATH
    try {
        $env:PATH = $fakeBinS4 + ';' + $oldPathS4
        $rS4 = Invoke-Runner @('-DryRun', '-ScheduledDate', '2026-10-30', '-CountsTowardWindow', 'true', '-ServicePorts', $svcPort, '-ServiceWaitSeconds', '30', '-DockerDesktopPath', $launcherS4, '-DockerLauncher', 'start', '-LedgerPath', $ledS4, '-LogDir', $logS4)
    }
    finally {
        $env:PATH = $oldPathS4
    }
    $tS4 = Get-LogText $logS4
    $okS4 = ($rS4.Code -eq 0) -and ($tS4 -match 'Docker 引擎未运行，尝试启动') -and ($tS4 -match '来源=已拉起') -and ($tS4 -match 'launcher=Start-Process') -and (Test-Path -LiteralPath $markerS4) -and ($tS4 -notmatch '尝试启动 Docker Desktop（WMI）') -and ($tS4 -notmatch '回退 Start-Process')
    Add-Result 'S4 Docker自愈成功拉起(start分支)' $okS4 ('exit={0}; 未运行日志={1}; 已拉起日志={2}; launcher=Start-Process={3}; 标记文件={4}; 无WMI尝试={5}; 无回退={6}; 日志片段={7}' -f `
        $rS4.Code, ($tS4 -match 'Docker 引擎未运行，尝试启动'), ($tS4 -match '来源=已拉起'), ($tS4 -match 'launcher=Start-Process'), (Test-Path -LiteralPath $markerS4), ($tS4 -notmatch '尝试启动 Docker Desktop（WMI）'), ($tS4 -notmatch '回退 Start-Process'), (($tS4 -split "`r?`n" | Select-String -Pattern 'Docker 引擎|Docker Desktop' | Select-Object -First 4) -join ' | '))
    if (Test-Path -LiteralPath $markerS4) { Remove-Item -LiteralPath $markerS4 -Force -ErrorAction SilentlyContinue }

    # =========================================================================
    # 用例 S5：Docker 自愈失败分支（启动路径不存在）→ exit 2，台账/报告均无变化
    # =========================================================================
    $logS5 = Join-Path $TempRoot 'logS5'; New-Item -ItemType Directory -Path $logS5 -Force | Out-Null
    $ledS5 = Join-Path $TempRoot 'ledgerS5.json'
    Write-TempLedger -Path $ledS5 -Days @( (New-Day -N 1 -Date '2026-10-29' -Tag 'D2R2L_DAY1' -Extra $null) )
    $ledS5ShaBefore = (Get-FileHash -LiteralPath $ledS5 -Algorithm SHA256).Hash
    $reportsS5Before = @(Get-ChildItem -LiteralPath $RealReports -File -ErrorAction SilentlyContinue |
        Where-Object { $_.Name -match '^daily_gate_' -or $_.Name -match '^D2R2L_' } | ForEach-Object { $_.Name })
    $fakeBinS5 = Join-Path $TempRoot 'fakebin_s5'
    New-Item -ItemType Directory -Path $fakeBinS5 -Force | Out-Null
    [System.IO.File]::WriteAllText((Join-Path $fakeBinS5 'docker.cmd'),
        "@echo off`r`nexit /b 1`r`n", $Utf8NoBom)
    [System.IO.File]::WriteAllText((Join-Path $fakeBinS5 'wsl.cmd'),
        "@echo off`r`nexit /b 0`r`n", $Utf8NoBom)
    $missingS5 = Join-Path $TempRoot 'missing-docker-desktop.exe'
    $oldPathS5 = $env:PATH
    try {
        $env:PATH = $fakeBinS5 + ';' + $oldPathS5
        $rS5 = Invoke-Runner @('-DryRun', '-ScheduledDate', '2026-10-30', '-CountsTowardWindow', 'true', '-ServicePorts', '1', '-ServiceWaitSeconds', '3', '-DockerDesktopPath', $missingS5, '-LedgerPath', $ledS5, '-LogDir', $logS5)
    }
    finally {
        $env:PATH = $oldPathS5
    }
    $tS5 = Get-LogText $logS5
    $ledS5ShaAfter = (Get-FileHash -LiteralPath $ledS5 -Algorithm SHA256).Hash
    $reportsS5After = @(Get-ChildItem -LiteralPath $RealReports -File -ErrorAction SilentlyContinue |
        Where-Object { $_.Name -match '^daily_gate_' -or $_.Name -match '^D2R2L_' } | ForEach-Object { $_.Name })
    $newReportsS5 = @($reportsS5After | Where-Object { $reportsS5Before -notcontains $_ })
    $okS5 = ($rS5.Code -eq 2) -and ($tS5 -match '拉起失败/超时') -and ($ledS5ShaBefore -eq $ledS5ShaAfter) -and ($newReportsS5.Count -eq 0)
    Add-Result 'S5 Docker自愈失败则exit2' $okS5 ('exit={0}; 拉起失败日志={1}; 台账sha未变={2}; 新增报告={3}' -f `
        $rS5.Code, ($tS5 -match '拉起失败/超时'), ($ledS5ShaBefore -eq $ledS5ShaAfter), ($newReportsS5.Count))

    # =========================================================================
    # 用例 S6：-DockerLauncher wmi + 路径不存在 → 不尝试任何拉起，exit 2，台账 sha 未变
    # =========================================================================
    $logS6 = Join-Path $TempRoot 'logS6'; New-Item -ItemType Directory -Path $logS6 -Force | Out-Null
    $ledS6 = Join-Path $TempRoot 'ledgerS6.json'
    Write-TempLedger -Path $ledS6 -Days @( (New-Day -N 1 -Date '2026-10-29' -Tag 'D2R2L_DAY1' -Extra $null) )
    $ledS6ShaBefore = (Get-FileHash -LiteralPath $ledS6 -Algorithm SHA256).Hash
    $fakeBinS6 = Join-Path $TempRoot 'fakebin_s6'
    New-Item -ItemType Directory -Path $fakeBinS6 -Force | Out-Null
    [System.IO.File]::WriteAllText((Join-Path $fakeBinS6 'docker.cmd'),
        "@echo off`r`nexit /b 1`r`n", $Utf8NoBom)
    [System.IO.File]::WriteAllText((Join-Path $fakeBinS6 'wsl.cmd'),
        "@echo off`r`nexit /b 0`r`n", $Utf8NoBom)
    $missingS6 = Join-Path $TempRoot 'missing-docker-desktop-wmi.exe'
    $oldPathS6 = $env:PATH
    try {
        $env:PATH = $fakeBinS6 + ';' + $oldPathS6
        $rS6 = Invoke-Runner @('-DryRun', '-ScheduledDate', '2026-10-30', '-CountsTowardWindow', 'true', '-ServicePorts', '1', '-ServiceWaitSeconds', '3', '-DockerLauncher', 'wmi', '-DockerDesktopPath', $missingS6, '-LedgerPath', $ledS6, '-LogDir', $logS6)
    }
    finally {
        $env:PATH = $oldPathS6
    }
    $tS6 = Get-LogText $logS6
    $ledS6ShaAfter = (Get-FileHash -LiteralPath $ledS6 -Algorithm SHA256).Hash
    $okS6 = ($rS6.Code -eq 2) -and ($tS6 -match '路径不存在') -and ($tS6 -notmatch '尝试启动 Docker Desktop（WMI）') -and ($ledS6ShaBefore -eq $ledS6ShaAfter)
    Add-Result 'S6 wmi+路径不存在则exit2不拉起' $okS6 ('exit={0}; 路径不存在日志={1}; 未尝试WMI={2}; 台账sha未变={3}' -f `
        $rS6.Code, ($tS6 -match '路径不存在'), ($tS6 -notmatch '尝试启动 Docker Desktop（WMI）'), ($ledS6ShaBefore -eq $ledS6ShaAfter))

    # =========================================================================
    # 用例 S7：-DockerLauncher wmi + 存在的 .vbs（WMI Create 无法执行脚本，返回非 0）
    #   → 日志“WMI 启动失败 … 回退 Start-Process” → Start-Process（ShellExecute）
    #   执行 .vbs 写标记 → 假 docker CLI 变为可用 → exit 0（证明回退兜底有效）。
    #   说明：实测 WMI 对 .cmd 会成功执行（rc=0），无法触发失败分支，故用 .vbs
    #   （WMI rc=8、无 ProcessId；Start-Process 可执行脚本）。
    # =========================================================================
    $logS7 = Join-Path $TempRoot 'logS7'; New-Item -ItemType Directory -Path $logS7 -Force | Out-Null
    $ledS7 = Join-Path $TempRoot 'ledgerS7.json'
    Write-TempLedger -Path $ledS7 -Days @( (New-Day -N 1 -Date '2026-10-29' -Tag 'D2R2L_DAY1' -Extra $null) )
    $markerS7 = Join-Path $TempRoot 'd2r2l_fake_launched_s7.txt'
    if (Test-Path -LiteralPath $markerS7) { Remove-Item -LiteralPath $markerS7 -Force }
    $fakeBinS7 = Join-Path $TempRoot 'fakebin_s7'
    New-Item -ItemType Directory -Path $fakeBinS7 -Force | Out-Null
    [System.IO.File]::WriteAllText((Join-Path $fakeBinS7 'docker.cmd'),
        "@echo off`r`nif not exist `"$markerS7`" exit /b 1`r`necho 28.5.1`r`nexit /b 0`r`n", $Utf8NoBom)
    [System.IO.File]::WriteAllText((Join-Path $fakeBinS7 'wsl.cmd'),
        "@echo off`r`nexit /b 0`r`n", $Utf8NoBom)
    $launcherS7 = Join-Path $TempRoot 'fake-docker-s7.vbs'
    $vbsS7 = @"
Set fso = CreateObject("Scripting.FileSystemObject")
Set f = fso.CreateTextFile("$markerS7", True)
f.Write "launched"
f.Close
"@
    [System.IO.File]::WriteAllText($launcherS7, $vbsS7, $Utf8NoBom)
    $oldPathS7 = $env:PATH
    try {
        $env:PATH = $fakeBinS7 + ';' + $oldPathS7
        $rS7 = Invoke-Runner @('-DryRun', '-ScheduledDate', '2026-10-30', '-CountsTowardWindow', 'true', '-ServicePorts', $svcPort, '-ServiceWaitSeconds', '30', '-DockerLauncher', 'wmi', '-DockerDesktopPath', $launcherS7, '-LedgerPath', $ledS7, '-LogDir', $logS7)
    }
    finally {
        $env:PATH = $oldPathS7
    }
    $tS7 = Get-LogText $logS7
    $okS7 = ($rS7.Code -eq 0) -and ($tS7 -match '尝试启动 Docker Desktop（WMI）') -and ($tS7 -match 'WMI 启动失败') -and ($tS7 -match '回退 Start-Process') -and ($tS7 -match 'launcher=start_fallback') -and (Test-Path -LiteralPath $markerS7)
    Add-Result 'S7 WMI失败回退Start-Process' $okS7 ('exit={0}; 尝试WMI={1}; WMI失败={2}; 回退={3}; launcher=start_fallback={4}; 标记文件={5}; 日志片段={6}' -f `
        $rS7.Code, ($tS7 -match '尝试启动 Docker Desktop（WMI）'), ($tS7 -match 'WMI 启动失败'), ($tS7 -match '回退 Start-Process'), ($tS7 -match 'launcher=start_fallback'), (Test-Path -LiteralPath $markerS7), (($tS7 -split "`r?`n" | Select-String -Pattern 'WMI|Docker Desktop|引擎就绪' | Select-Object -First 4) -join ' | '))
    if (Test-Path -LiteralPath $markerS7) { Remove-Item -LiteralPath $markerS7 -Force -ErrorAction SilentlyContinue }

    # =========================================================================
    # 用例 C16：-ServiceWaitSeconds 默认值 = 900（DryRun 日志“等待上限 900s”）
    # =========================================================================
    $log16 = Join-Path $TempRoot 'log16'; New-Item -ItemType Directory -Path $log16 -Force | Out-Null
    $led16 = Join-Path $TempRoot 'ledger16.json'
    Write-TempLedger -Path $led16 -Days @( (New-Day -N 1 -Date '2026-10-29' -Tag 'D2R2L_DAY1' -Extra $null) )
    # 不传 -ServiceWaitSeconds，走默认值
    $r16 = Invoke-Runner @('-DryRun', '-ScheduledDate', '2026-10-30', '-CountsTowardWindow', 'true', '-ServicePorts', $svcPort, '-LedgerPath', $led16, '-LogDir', $log16)
    $t16 = Get-LogText $log16
    $ok16 = ($r16.Code -eq 0) -and ($t16 -match '等待上限 900s') -and ($r16.Output -match 'tag=D2R2L_20261030')
    Add-Result 'C16 ServiceWait默认900s' $ok16 ('exit={0}; 等待上限900s={1}; tag=D2R2L_20261030={2}' -f $r16.Code, ($t16 -match '等待上限 900s'), ($r16.Output -match 'tag=D2R2L_20261030'))

    # =========================================================================
    # 用例 C17：锁原子化
    #   17a 新鲜锁（age<30m）→ 顺序触发两次，均 exit 0 且日志“锁被占用”
    #   17b 陈旧锁（3h）→ 清理后继续（DryRun），结束后锁不存在
    # =========================================================================
    $log17a = Join-Path $TempRoot 'log17a'; New-Item -ItemType Directory -Path $log17a -Force | Out-Null
    $led17a = Join-Path $TempRoot 'ledger17a.json'
    Write-TempLedger -Path $led17a -Days @( (New-Day -N 1 -Date '2026-10-29' -Tag 'D2R2L_DAY1' -Extra $null) )
    [System.IO.File]::WriteAllText($LockPath, ("pid={0}`r`ncreated=fresh" -f $PID), $Utf8NoBom)
    $lockCreatedByTest = $true
    (Get-Item -LiteralPath $LockPath).LastWriteTime = (Get-Date).AddMinutes(-20)
    $r17a1 = Invoke-Runner @('-DryRun', '-ScheduledDate', '2026-10-30', '-CountsTowardWindow', 'true', '-ServicePorts', $svcPort, '-LedgerPath', $led17a, '-LogDir', $log17a)
    $r17a2 = Invoke-Runner @('-DryRun', '-ScheduledDate', '2026-10-30', '-CountsTowardWindow', 'true', '-ServicePorts', $svcPort, '-LedgerPath', $led17a, '-LogDir', $log17a)
    $t17a = Get-LogText $log17a
    $ok17a = ($r17a1.Code -eq 0) -and ($r17a2.Code -eq 0) -and ($t17a -match '锁被占用') -and ($t17a -match ("pid={0}" -f $PID))
    if (Test-Path -LiteralPath $LockPath) { Remove-Item -LiteralPath $LockPath -Force -ErrorAction SilentlyContinue }
    $lockCreatedByTest = $false
    Add-Result 'C17a 新鲜锁两次均被占用' $ok17a ('第1次exit={0}; 第2次exit={1}; 锁被占用日志={2}; 读到pid={3}' -f $r17a1.Code, $r17a2.Code, ($t17a -match '锁被占用'), ($t17a -match ("pid={0}" -f $PID)))

    $log17b = Join-Path $TempRoot 'log17b'; New-Item -ItemType Directory -Path $log17b -Force | Out-Null
    $led17b = Join-Path $TempRoot 'ledger17b.json'
    Write-TempLedger -Path $led17b -Days @( (New-Day -N 1 -Date '2026-10-29' -Tag 'D2R2L_DAY1' -Extra $null) )
    [System.IO.File]::WriteAllText($LockPath, "pid=999997`r`ncreated=stale", $Utf8NoBom)
    $lockCreatedByTest = $true
    (Get-Item -LiteralPath $LockPath).LastWriteTime = (Get-Date).AddHours(-3)
    $r17b = Invoke-Runner @('-DryRun', '-ScheduledDate', '2026-10-30', '-CountsTowardWindow', 'true', '-ServicePorts', $svcPort, '-LedgerPath', $led17b, '-LogDir', $log17b)
    $t17b = Get-LogText $log17b
    $lockGone17b = -not (Test-Path -LiteralPath $LockPath)
    $lockCreatedByTest = $false
    $ok17b = ($r17b.Code -eq 0) -and ($t17b -match 'stale lock removed') -and ($r17b.Output -match '将执行') -and $lockGone17b
    Add-Result 'C17b 陈旧锁清理后继续' $ok17b ('exit={0}; stale日志={1}; 继续执行={2}; 锁已释放={3}' -f $r17b.Code, ($t17b -match 'stale lock removed'), ($r17b.Output -match '将执行'), $lockGone17b)

    # =========================================================================
    # 用例 C18：滚动窗口只取最近 3 天
    #   台账 4 个有效日期（10-28/29/30/31）→ DryRun 日志“最近 3 天”应为
    #   [2026-10-29,2026-10-30,2026-10-31]，最老的 10-28 不在窗口内
    # =========================================================================
    $log18 = Join-Path $TempRoot 'log18'; New-Item -ItemType Directory -Path $log18 -Force | Out-Null
    $led18 = Join-Path $TempRoot 'ledger18.json'
    Write-TempLedger -Path $led18 -Days @(
        (New-Day -N 1 -Date '2026-10-28' -Tag 'D2R2L_DAY0' -Extra @{ scheduled_date = '2026-10-28' }),
        (New-Day -N 2 -Date '2026-10-29' -Tag 'D2R2L_DAY1' -Extra @{ scheduled_date = '2026-10-29' }),
        (New-Day -N 3 -Date '2026-10-30' -Tag 'D2R2L_DAY2_FIX' -Extra @{ scheduled_date = '2026-10-30' }),
        (New-Day -N 4 -Date '2026-10-31' -Tag 'D2R2L_DAY3' -Extra @{ scheduled_date = '2026-10-31' })
    )
    $r18 = Invoke-Runner @('-DryRun', '-ScheduledDate', '2026-11-01', '-CountsTowardWindow', 'true', '-ServicePorts', $svcPort, '-LedgerPath', $led18, '-LogDir', $log18)
    $t18 = Get-LogText $log18
    $rl18 = Get-RollingLine $t18
    $win18 = ($rl18 -match '\[2026-10-29,2026-10-30,2026-10-31\]')
    $old18 = ($rl18 -match '2026-10-28')
    $ok18 = ($r18.Code -eq 0) -and $win18 -and (-not $old18)
    Add-Result 'C18 滚动窗口只取最近3天' $ok18 ('exit={0}; 窗口=[10-29,10-30,10-31]={1}; 未含10-28={2}; 行={3}' -f $r18.Code, $win18, (-not $old18), $rl18)

    # =========================================================================
    # 用例 C19：滚动窗口不健康（最近 3 天含 1 个 red）
    #   报告不可读 → flaky_max=null → healthy=false；DryRun 仍 exit 0，只告警不阻断
    # =========================================================================
    $log19 = Join-Path $TempRoot 'log19'; New-Item -ItemType Directory -Path $log19 -Force | Out-Null
    $led19 = Join-Path $TempRoot 'ledger19.json'
    Write-TempLedger -Path $led19 -Days @(
        (New-Day -N 1 -Date '2026-10-29' -Tag 'D2R2L_DAY1' -Extra @{ scheduled_date = '2026-10-29' }),
        (New-Day -N 2 -Date '2026-10-30' -Tag 'D2R2L_DAY2' -Extra @{ scheduled_date = '2026-10-30'; verdict = 'red'; exit = 1 }),
        (New-Day -N 3 -Date '2026-10-31' -Tag 'D2R2L_DAY3' -Extra @{ scheduled_date = '2026-10-31' })
    )
    $r19 = Invoke-Runner @('-DryRun', '-ScheduledDate', '2026-11-01', '-CountsTowardWindow', 'true', '-ServicePorts', $svcPort, '-LedgerPath', $led19, '-LogDir', $log19)
    $t19 = Get-LogText $log19
    $ok19 = ($r19.Code -eq 0) -and ($t19 -match 'healthy=false') -and ($t19 -match '滚动窗口不健康') -and ($t19 -match '2026-10-30=red')
    Add-Result 'C19 窗口不健康只告警不阻断' $ok19 ('exit={0}; healthy=false={1}; 不健康日志={2}; 标出red={3}' -f `
        $r19.Code, ($t19 -match 'healthy=false'), ($t19 -match '滚动窗口不健康'), ($t19 -match '2026-10-30=red'))

    # =========================================================================
    # 用例 C20：invalidated 记录不进入滚动窗口
    #   1 条 invalidated（10-28）+ 3 条有效（10-29/30/31）→ 窗口仍是 3 条有效日期
    # =========================================================================
    $log20 = Join-Path $TempRoot 'log20'; New-Item -ItemType Directory -Path $log20 -Force | Out-Null
    $led20 = Join-Path $TempRoot 'ledger20.json'
    Write-TempLedger -Path $led20 -Days @(
        (New-Day -N 1 -Date '2026-10-28' -Tag 'D2R2L_DAY0_INVALID' -Extra @{
            scheduled_date = '2026-10-28'; counts_toward_window = $false; invalidated = $true
            invalidated_reason = 'dependency_missing'
        }),
        (New-Day -N 1 -Date '2026-10-29' -Tag 'D2R2L_DAY1' -Extra @{ scheduled_date = '2026-10-29' }),
        (New-Day -N 2 -Date '2026-10-30' -Tag 'D2R2L_DAY2_FIX' -Extra @{ scheduled_date = '2026-10-30' }),
        (New-Day -N 3 -Date '2026-10-31' -Tag 'D2R2L_DAY3' -Extra @{ scheduled_date = '2026-10-31' })
    )
    $r20 = Invoke-Runner @('-DryRun', '-ScheduledDate', '2026-11-01', '-CountsTowardWindow', 'true', '-ServicePorts', $svcPort, '-LedgerPath', $led20, '-LogDir', $log20)
    $t20 = Get-LogText $log20
    $rl20 = Get-RollingLine $t20
    $win20 = ($rl20 -match '\[2026-10-29,2026-10-30,2026-10-31\]')
    $ok20 = ($r20.Code -eq 0) -and $win20 -and ($rl20 -notmatch '2026-10-28')
    Add-Result 'C20 invalidated不入滚动窗口' $ok20 ('exit={0}; 窗口=[10-29,10-30,10-31]={1}; 未含10-28={2}; 行={3}' -f $r20.Code, $win20, ($rl20 -notmatch '2026-10-28'), $rl20)

    # =========================================================================
    # 用例 C21：同日去重仍生效（滚动窗口改造后的回归）
    # =========================================================================
    $today21 = (Get-Date).ToString('yyyy-MM-dd')
    $log21 = Join-Path $TempRoot 'log21'; New-Item -ItemType Directory -Path $log21 -Force | Out-Null
    $led21 = Join-Path $TempRoot 'ledger21.json'
    Write-TempLedger -Path $led21 -Days @(
        (New-Day -N 1 -Date $today21 -Tag 'D2R2L_DAY_TODAY' -Extra @{ scheduled_date = $today21 })
    )
    $r21 = Invoke-Runner @('-DryRun', '-ScheduledDate', $today21, '-CountsTowardWindow', 'true', '-ServicePorts', $svcPort, '-LedgerPath', $led21, '-LogDir', $log21)
    $t21 = Get-LogText $log21
    $ok21 = ($r21.Code -eq 0) -and ($t21 -match ('scheduled_date={0} 已有记录' -f [regex]::Escape($today21))) -and ($r21.Output -notmatch '将执行')
    Add-Result 'C21 同日去重回归' $ok21 ('scheduled_date={0}; exit={1}; 去重日志={2}; 未打印将执行={3}' -f `
        $today21, $r21.Code, ($t21 -match ('scheduled_date={0} 已有记录' -f [regex]::Escape($today21))), ($r21.Output -notmatch '将执行'))

    # =========================================================================
    # 用例 C22：日期制 tag 跨年不截断
    #   -DryRun -ScheduledDate 2027-01-01 -CountsTowardWindow true → tag=D2R2L_20270101、exit 0
    # =========================================================================
    $log22 = Join-Path $TempRoot 'log22'; New-Item -ItemType Directory -Path $log22 -Force | Out-Null
    $led22 = Join-Path $TempRoot 'ledger22.json'
    Write-TempLedger -Path $led22 -Days @( (New-Day -N 1 -Date '2026-10-29' -Tag 'D2R2L_DAY1' -Extra $null) )
    $r22 = Invoke-Runner @('-DryRun', '-ScheduledDate', '2027-01-01', '-CountsTowardWindow', 'true', '-ServicePorts', $svcPort, '-ServiceWaitSeconds', '5', '-LedgerPath', $led22, '-LogDir', $log22)
    $t22 = Get-LogText $log22
    $ok22 = ($r22.Code -eq 0) -and ($r22.Output -match 'tag=D2R2L_20270101')
    Add-Result 'C22 日期制tag跨年不截断' $ok22 ('exit={0}; 输出含 tag=D2R2L_20270101={1}' -f $r22.Code, ($r22.Output -match 'tag=D2R2L_20270101'))

    # =========================================================================
    # 用例 C23：-Tag 覆盖优先于日期制默认 tag
    #   -DryRun -ScheduledDate 2026-11-01 -Tag D2R2L_20261101_FIX → 输出该 tag
    # =========================================================================
    $log23 = Join-Path $TempRoot 'log23'; New-Item -ItemType Directory -Path $log23 -Force | Out-Null
    $led23 = Join-Path $TempRoot 'ledger23.json'
    Write-TempLedger -Path $led23 -Days @( (New-Day -N 1 -Date '2026-10-29' -Tag 'D2R2L_DAY1' -Extra $null) )
    $r23 = Invoke-Runner @('-DryRun', '-ScheduledDate', '2026-11-01', '-CountsTowardWindow', 'true', '-Tag', 'D2R2L_20261101_FIX', '-ServicePorts', $svcPort, '-LedgerPath', $led23, '-LogDir', $log23)
    $t23 = Get-LogText $log23
    $ok23 = ($r23.Code -eq 0) -and ($r23.Output -match 'tag=D2R2L_20261101_FIX') -and ($t23 -match '-Tag 覆盖生效')
    Add-Result 'C23 -Tag覆盖优先于日期制' $ok23 ('exit={0}; 输出含指定tag={1}; 覆盖日志={2}' -f $r23.Code, ($r23.Output -match 'tag=D2R2L_20261101_FIX'), ($t23 -match '-Tag 覆盖生效'))

    # =========================================================================
    # 用例 C24：引擎异常自愈分支（静态断言）
    #   说明：无法在不破坏本机 Docker 的前提下真实造出“进程存在但 API 返回 500”，
    #   故退化为源码静态断言：脚本内必须包含引擎异常日志与 engine_recovery 标记，
    #   以及 stop / wsl --shutdown 两条命令。分支触发条件见脚本 Test-DockerDesktopRunning。
    # =========================================================================
    $src24 = Get-Content -LiteralPath $Runner -Raw -Encoding UTF8
    $hasLog24 = ($src24 -match 'Docker 引擎异常（进程存在但 API 不可用）')
    $hasMark24 = ($src24 -match 'engine_recovery=stop_wsl_relaunch')
    $hasStop24 = ($src24 -match '& docker desktop stop')
    $hasWsl24 = ($src24 -match '& wsl --shutdown')
    $hasCond24 = ($src24 -match 'Test-DockerDesktopRunning')
    $ok24 = $hasLog24 -and $hasMark24 -and $hasStop24 -and $hasWsl24 -and $hasCond24
    Add-Result 'C24 引擎异常自愈分支(静态断言)' $ok24 ('异常日志={0}; engine_recovery标记={1}; docker desktop stop={2}; wsl --shutdown={3}; 进程存在判定={4}' -f `
        $hasLog24, $hasMark24, $hasStop24, $hasWsl24, $hasCond24)

    # =========================================================================
    # C25（静态断言）：finally 终态日志存在 —— 2026-11-01 “锁已释放但无终态说明”盲区
    # =========================================================================
    $src25 = Get-Content -LiteralPath $Runner -Raw -Encoding UTF8
    $hasFin25 = ($src25 -match 'finally：退出前状态')
    Add-Result 'C25 finally 终态日志(静态断言)' $hasFin25 ('含 finally 终态日志={0}' -f $hasFin25)
}
finally {
    if ($lockCreatedByTest -and (Test-Path -LiteralPath $LockPath)) {
        Remove-Item -LiteralPath $LockPath -Force -ErrorAction SilentlyContinue
    }
    if ($null -ne $listener) {
        try { $listener.Stop() } catch { }
        $listener = $null
    }
    if ($null -ne $envPathBackup) { $env:PATH = $envPathBackup }
    $markerS4 = Join-Path $env:TEMP 'd2r2l_fake_launched.txt'
    if (Test-Path -LiteralPath $markerS4) { Remove-Item -LiteralPath $markerS4 -Force -ErrorAction SilentlyContinue }
    $markerS7 = Join-Path $TempRoot 'd2r2l_fake_launched_s7.txt'
    if (Test-Path -LiteralPath $markerS7) { Remove-Item -LiteralPath $markerS7 -Force -ErrorAction SilentlyContinue }
}

# ---- 收尾校验：真实台账未被触碰、未产生门禁报告 ------------------------------
$realLedgerShaAfter = $null
if (Test-Path -LiteralPath $RealLedger) {
    $realLedgerShaAfter = (Get-FileHash -LiteralPath $RealLedger -Algorithm SHA256).Hash
}
$reportNamesAfter = @(Get-ChildItem -LiteralPath $RealReports -File -ErrorAction SilentlyContinue |
    Where-Object { $_.Name -match '^daily_gate_' -or $_.Name -match '^D2R2L_' } |
    ForEach-Object { $_.Name })
$newReports = @($reportNamesAfter | Where-Object { $reportNamesBefore -notcontains $_ })

$ledgerUntouched = ($realLedgerShaBefore -eq $realLedgerShaAfter)
$noNewReport    = ($newReports.Count -eq 0)
$lockClean      = -not (Test-Path -LiteralPath $LockPath)

Add-Result 'S1 真实台账sha未变' $ledgerUntouched ('前={0}; 后={1}' -f $realLedgerShaBefore, $realLedgerShaAfter)
Add-Result 'S2 未新增门禁/归档报告' $noNewReport ('新增={0}' -f ($newReports -join ','))
Add-Result 'S3 测试锁已清理' $lockClean ('锁存在={0}' -f (Test-Path -LiteralPath $LockPath))

# ---- 清理临时目录 ------------------------------------------------------------
if (Test-Path -LiteralPath $TempRoot) {
    Remove-Item -LiteralPath $TempRoot -Recurse -Force -ErrorAction SilentlyContinue
}

Write-Host ''
Write-Host ('==== 汇总：共 {0} 条，FAIL {1} 条 ====' -f $results.Count, $script:failCount)
if ($script:failCount -gt 0) {
    exit 1
}
exit 0
