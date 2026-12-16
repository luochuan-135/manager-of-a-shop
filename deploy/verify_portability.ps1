#Requires -Version 5.1
# Read-only verification of the restored knowledge base:
# MySQL table counts, ES index/doc counts, Qdrant collections/points, model weights.
#
# Usage:
#   powershell -File deploy\verify_portability.ps1 -Save      # write baseline
#   powershell -File deploy\verify_portability.ps1 -Compare   # compare with baseline
#
# The baseline is written to deploy\dist\restore_baseline.json (gitignored).

param(
    [string]$BaselinePath = '',
    [switch]$Save,
    [switch]$Compare
)

$ErrorActionPreference = 'Continue'

$ScriptDir = Split-Path -Parent $MyInvocation.MyCommand.Path
$AppRoot   = (Resolve-Path -LiteralPath (Join-Path $ScriptDir '..')).Path
$Utf8NoBom = New-Object System.Text.UTF8Encoding($false)

if ([string]::IsNullOrWhiteSpace($BaselinePath)) {
    $BaselinePath = Join-Path $ScriptDir 'dist\restore_baseline.json'
}
$BaselinePath = [System.IO.Path]::GetFullPath($BaselinePath)
$baselineDir = Split-Path -Parent $BaselinePath
if (-not (Test-Path -LiteralPath $baselineDir)) {
    New-Item -ItemType Directory -Path $baselineDir -Force | Out-Null
}

function Write-Step([string]$Message) {
    Write-Host ("[verify] {0}" -f $Message) -ForegroundColor Cyan
}

function Fail([string]$Message) {
    Write-Host ("[verify][ERROR] {0}" -f $Message) -ForegroundColor Red
    exit 1
}

function Get-MySqlCounts {
    $sql = "SELECT table_schema, COUNT(*) FROM information_schema.tables WHERE table_schema IN ('dw','meta') GROUP BY table_schema;"
    if ([string]::IsNullOrWhiteSpace($env:DB_PASSWORD)) { Fail 'DB_PASSWORD env is required (load deploy/.env)' }
    $dbUser = if ($env:DB_USER) { $env:DB_USER } else { 'dataagent_ro' }
    $raw = & docker exec -e "MYSQL_PWD=$env:DB_PASSWORD" mysql mysql --host=127.0.0.1 --user=$dbUser --skip-column-names --batch -e $sql 2>$null
    if ($LASTEXITCODE -ne 0) { Fail 'MySQL count query failed. Is the mysql container running?' }
    $counts = @{ dw = 0; meta = 0 }
    foreach ($line in $raw) {
        $parts = ([string]$line).Trim() -split "`t"
        if ($parts.Count -ge 2 -and $counts.ContainsKey($parts[0])) {
            $counts[$parts[0]] = [int]$parts[1]
        }
    }
    return $counts
}

function Get-EsCounts {
    try {
        $indices = Invoke-RestMethod -Uri 'http://localhost:9200/_cat/indices?format=json' -TimeoutSec 10
    }
    catch { Fail ("ES is not reachable on 9200: {0}" -f $_.Exception.Message) }
    $docs = 0
    foreach ($idx in @($indices)) {
        $docs += [int64]$idx.'docs.count'
    }
    return @{ indices = @($indices).Count; docs = $docs }
}

function Get-QdrantCounts {
    try {
        $collections = Invoke-RestMethod -Uri 'http://localhost:6333/collections' -TimeoutSec 10
    }
    catch { Fail ("Qdrant is not reachable on 6333: {0}" -f $_.Exception.Message) }
    $names = @($collections.result.collections | ForEach-Object { $_.name })
    $points = 0
    foreach ($name in $names) {
        $body = '{"exact": true}'
        try {
            $count = Invoke-RestMethod -Uri ("http://localhost:6333/collections/{0}/points/count" -f $name) `
                -Method Post -ContentType 'application/json' -Body $body -TimeoutSec 10
            $points += [int64]$count.result.count
        }
        catch {
            Write-Step ("Qdrant count failed for {0}: {1}" -f $name, $_.Exception.Message)
        }
    }
    return @{ collections = $names.Count; names = $names; points = $points }
}

function Get-ModelInfo {
    $modelFile = Join-Path $AppRoot '..\..\..\infra\docker\embedding\bge-large-zh-v1.5\pytorch_model.bin'
    $modelFile = [System.IO.Path]::GetFullPath($modelFile)
    if (Test-Path -LiteralPath $modelFile) {
        $sizeGb = [math]::Round((Get-Item -LiteralPath $modelFile).Length / 1GB, 2)
        return @{ exists = $true; size_gb = $sizeGb }
    }
    return @{ exists = $false; size_gb = 0 }
}

$current = [PSCustomObject]@{
    timestamp   = (Get-Date).ToString('o')
    mysql       = Get-MySqlCounts
    es          = Get-EsCounts
    qdrant      = Get-QdrantCounts
    model       = Get-ModelInfo
}

Write-Step 'Current counts:'
$current | ConvertTo-Json -Depth 5

if ($Save) {
    [System.IO.File]::WriteAllText($BaselinePath, ($current | ConvertTo-Json -Depth 5), $Utf8NoBom)
    Write-Step ("Baseline saved: {0}" -f $BaselinePath)
}

if ($Compare) {
    if (-not (Test-Path -LiteralPath $BaselinePath)) {
        Fail ("Baseline not found: {0}. Run with -Save first." -f $BaselinePath)
    }
    $baseline = Get-Content -LiteralPath $BaselinePath -Raw -Encoding UTF8 | ConvertFrom-Json
    $checks = @(
        @{ name = 'mysql.dw_tables';  current = $current.mysql.dw;              baseline = $baseline.mysql.dw },
        @{ name = 'mysql.meta_tables'; current = $current.mysql.meta;           baseline = $baseline.mysql.meta },
        @{ name = 'es.indices';       current = $current.es.indices;           baseline = $baseline.es.indices },
        @{ name = 'es.docs';          current = $current.es.docs;              baseline = $baseline.es.docs },
        @{ name = 'qdrant.collections'; current = $current.qdrant.collections; baseline = $baseline.qdrant.collections },
        @{ name = 'qdrant.points';    current = $current.qdrant.points;        baseline = $baseline.qdrant.points },
        @{ name = 'model.exists';     current = $current.model.exists;         baseline = $baseline.model.exists },
        @{ name = 'model.size_gb';    current = $current.model.size_gb;        baseline = $baseline.model.size_gb }
    )
    $failed = @()
    foreach ($check in $checks) {
        $same = ($check.current -eq $check.baseline)
        $mark = if ($same) { 'PASS' } else { 'FAIL' }
        Write-Host ("[{0}] {1}: current={2} baseline={3}" -f $mark, $check.name, $check.current, $check.baseline)
        if (-not $same) { $failed += $check.name }
    }
    if ($failed.Count -gt 0) {
        Fail ("Mismatch: {0}" -f ($failed -join ', '))
    }
    Write-Step 'All counts match the baseline'
}

if (-not $Save -and -not $Compare) {
    Write-Step 'Read-only check only; use -Save or -Compare to persist/compare.'
}
