#Requires -Version 5.1
# One-click bootstrap: base services (mysql/elasticsearch/qdrant/embedding) + api and web containers.
# Usage:
#   powershell -ExecutionPolicy Bypass -File deploy\bootstrap.ps1
#   powershell -ExecutionPolicy Bypass -File deploy\bootstrap.ps1 -InfraOnly
#   powershell -ExecutionPolicy Bypass -File deploy\bootstrap.ps1 -WorkspaceRoot "E:\path\to\6_agentwenjiaoxitong"
#
# Design notes:
# - The base compose lives outside the app git repo (2_ziliao/docker). This script
#   locates it by walking up from the app root, so no duplicated service definitions.
# - Kibana is intentionally NOT started (only the four services the app needs).
# - The ES host port is overridden to 9080 via docker-compose.c5smoke.yaml because
#   9200 falls in the Windows/Hyper-V excluded port range on this machine.
# - Requires a real DEEPSEEK_API_KEY in deploy/.env before starting the api container.

param(
    [string]$WorkspaceRoot = '',
    [int]$WaitSeconds = 900,
    [switch]$SkipBuild,
    [switch]$InfraOnly,
    [switch]$RebuildIndex,
    [switch]$NoStartDocker
)

# Native docker/compose writes progress to stderr; 'Stop' would abort the script on
# a normal "Container xxx Running" line. Keep Continue and check $LASTEXITCODE explicitly.
$ErrorActionPreference = 'Continue'

$ScriptDir = Split-Path -Parent $MyInvocation.MyCommand.Path
$AppRoot   = (Resolve-Path -LiteralPath (Join-Path $ScriptDir '..')).Path
$AppCompose = Join-Path $ScriptDir 'docker-compose.app.yaml'
$EnvFile    = Join-Path $ScriptDir '.env'

function Write-Step([string]$Message) {
    Write-Host ("[bootstrap] {0}" -f $Message) -ForegroundColor Cyan
}

function Fail([string]$Message) {
    Write-Host ("[bootstrap][ERROR] {0}" -f $Message) -ForegroundColor Red
    exit 1
}

function Invoke-Compose {
    # Merge stderr into the host stream so normal compose progress
    # ("Container xxx Running") does not render as a PowerShell error record.
    param([string[]]$Arguments)
    & docker compose @Arguments 2>&1 | ForEach-Object { Write-Host $_ }
    return $LASTEXITCODE
}

function Test-DockerEngine {
    try {
        & docker info *> $null
        return ($LASTEXITCODE -eq 0)
    }
    catch { return $false }
}

function Ensure-DockerEngine {
    if (Test-DockerEngine) {
        Write-Step 'Docker engine already running'
        return
    }
    if ($NoStartDocker) {
        Fail 'Docker engine is not running and -NoStartDocker was set.'
    }
    $desktop = 'C:\Program Files\Docker\Docker\Docker Desktop.exe'
    if (-not (Test-Path -LiteralPath $desktop)) {
        Fail ("Docker Desktop not found: {0}" -f $desktop)
    }
    Write-Step 'Starting Docker Desktop...'
    Start-Process -FilePath $desktop | Out-Null
    $deadline = (Get-Date).AddSeconds($WaitSeconds)
    while ((Get-Date) -lt $deadline) {
        Start-Sleep -Seconds 10
        if (Test-DockerEngine) {
            Write-Step 'Docker engine ready'
            return
        }
        Write-Step 'Waiting for Docker engine...'
    }
    Fail ("Docker engine not ready within {0}s" -f $WaitSeconds)
}

function Resolve-Workspace {
    if (-not [string]::IsNullOrWhiteSpace($WorkspaceRoot)) {
        $candidate = [System.IO.Path]::GetFullPath($WorkspaceRoot)
        if (Test-Path -LiteralPath (Join-Path $candidate '2_ziliao\docker\docker-compose.yaml')) {
            return $candidate
        }
        Fail ("-WorkspaceRoot does not contain 2_ziliao\docker\docker-compose.yaml: {0}" -f $candidate)
    }
    $candidates = @(
        (Join-Path $AppRoot '..\..\..'),
        (Join-Path $AppRoot '..\..\..\..'),
        (Join-Path $AppRoot '..\..')
    )
    foreach ($item in $candidates) {
        $candidate = [System.IO.Path]::GetFullPath($item)
        if (Test-Path -LiteralPath (Join-Path $candidate '2_ziliao\docker\docker-compose.yaml')) {
            return $candidate
        }
    }
    Fail 'Cannot find 2_ziliao\docker\docker-compose.yaml. Pass -WorkspaceRoot <path-to-6_agentwenjiaoxitong>.'
}

function Test-TcpPort([int]$Port) {
    $client = $null
    try {
        $client = New-Object System.Net.Sockets.TcpClient
        $client.Connect('127.0.0.1', $Port)
        return $true
    }
    catch { return $false }
    finally {
        if ($null -ne $client) { try { $client.Close() } catch { } }
    }
}

function Test-HttpOk([int]$Port, [string]$Path) {
    try {
        $uri = ("http://127.0.0.1:{0}{1}" -f $Port, $Path)
        $resp = Invoke-WebRequest -Uri $uri -UseBasicParsing -TimeoutSec 3
        return ($resp.StatusCode -eq 200)
    }
    catch { return $false }
}

function Wait-BaseServices {
    $deadline = (Get-Date).AddSeconds($WaitSeconds)
    while ((Get-Date) -lt $deadline) {
        $bad = New-Object System.Collections.Generic.List[string]
        if (-not (Test-TcpPort 13307)) { $bad.Add('13307(mysql)') }
        if (-not (Test-HttpOk 9080 '/')) { $bad.Add('9080(es)') }
        if (-not (Test-TcpPort 6333)) { $bad.Add('6333(qdrant)') }
        if (-not (Test-HttpOk 8081 '/info')) { $bad.Add('8081(tei)') }
        if ($bad.Count -eq 0) {
            Write-Step 'Four base services are ready'
            return
        }
        Write-Step ("Waiting services: {0}" -f ($bad -join ', '))
        Start-Sleep -Seconds 10
    }
    Fail ("Base services not ready within {0}s" -f $WaitSeconds)
}

function Assert-RealKey {
    if (-not (Test-Path -LiteralPath $EnvFile)) {
        Fail 'deploy/.env not found. Copy deploy/.env.example to deploy/.env and fill DEEPSEEK_API_KEY.'
    }
    $line = Select-String -LiteralPath $EnvFile -Pattern '^DEEPSEEK_API_KEY=' | Select-Object -First 1
    if ($null -eq $line) {
        Fail 'DEEPSEEK_API_KEY is missing in deploy/.env.'
    }
    $value = ([string]$line.Line -split '=', 2)[1].Trim()
    if ($value.Length -eq 0 -or $value -match 'REPLACE|<') {
        Fail 'DEEPSEEK_API_KEY is still a placeholder. Fill the real key before starting the api container.'
    }
}

function Wait-ApiHealthy {
    $deadline = (Get-Date).AddSeconds(180)
    while ((Get-Date) -lt $deadline) {
        $status = (& docker inspect --format '{{if .State.Health}}{{.State.Health.Status}}{{else}}{{.State.Status}}{{end}}' dataagent-api 2>$null)
        if ($status -eq 'healthy') {
            Write-Step 'dataagent-api is healthy'
            return
        }
        Start-Sleep -Seconds 5
    }
    Fail 'dataagent-api did not become healthy within 180s. Run: docker logs dataagent-api'
}

function Wait-WebHealthy {
    $deadline = (Get-Date).AddSeconds(180)
    while ((Get-Date) -lt $deadline) {
        $status = (& docker inspect --format '{{if .State.Health}}{{.State.Health.Status}}{{else}}{{.State.Status}}{{end}}' dataagent-web 2>$null)
        if ($status -eq 'healthy') {
            Write-Step 'dataagent-web is healthy'
            return
        }
        Start-Sleep -Seconds 5
    }
    Fail 'dataagent-web did not become healthy within 180s. Run: docker logs dataagent-web'
}

# ---- main ------------------------------------------------------------------
$workspace = Resolve-Workspace
$baseCompose = Join-Path $workspace '2_ziliao\docker\docker-compose.yaml'
$esOverride  = Join-Path $workspace '2_ziliao\docker\docker-compose.c5smoke.yaml'

Write-Step ("Workspace root: {0}" -f $workspace)
Ensure-DockerEngine

Write-Step 'Starting base services (mysql/elasticsearch/qdrant/embedding)'
$baseExit = Invoke-Compose @('-f', $baseCompose, '-f', $esOverride, 'up', '-d', 'mysql', 'elasticsearch', 'qdrant', 'embedding')
if ($baseExit -ne 0) {
    Fail 'docker compose failed to start base services.'
}
Wait-BaseServices

if ($InfraOnly) {
    Write-Step 'InfraOnly: base services are ready; api container was not started.'
    exit 0
}

Assert-RealKey

$upArgs = @('-f', $AppCompose, 'up', '-d')
if (-not $SkipBuild) { $upArgs += '--build' }
Write-Step ("Starting api and web containers: docker compose {0}" -f ($upArgs -join ' '))
$appExit = Invoke-Compose $upArgs
if ($appExit -ne 0) {
    Fail 'docker compose failed to start the api/web containers.'
}
Wait-ApiHealthy
Wait-WebHealthy

if ($RebuildIndex) {
    Write-Step 'Rebuilding Qdrant/ES knowledge base (first boot / restore only)'
    & docker exec dataagent-api python -m app.scripts.build_meta_knowledge -c conf/meta_config.yaml 2>&1 | ForEach-Object { Write-Host $_ }
    $rebuildExit = $LASTEXITCODE
    if ($rebuildExit -ne 0) {
        Fail ("Knowledge base rebuild failed (exit={0}). Check: docker logs dataagent-api" -f $rebuildExit)
    }
    Write-Step 'Knowledge base rebuild completed'
}

Write-Host ''
Write-Step 'Bootstrap complete'
Write-Host '  Web UI   : http://localhost:8099'
Write-Host '  API docs : http://localhost:8000/docs'
Write-Host '  Smoke    : curl.exe -N -sS -X POST http://localhost:8000/api/query -H "Content-Type: application/json" --data-binary "@query.json"'
Write-Host '  Logs     : docker logs -f dataagent-api / docker logs -f dataagent-web'
