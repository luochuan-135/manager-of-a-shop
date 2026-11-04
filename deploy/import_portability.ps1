#Requires -Version 5.1
# Restore a portability bundle on a target machine.
# It restores base assets under <WorkspaceRoot>\2_ziliao\docker and app-side configs.
# It does NOT start Docker; the next step is bootstrap.ps1 -RebuildIndex.
#
# Usage:
#   powershell -ExecutionPolicy Bypass -File deploy\import_portability.ps1 -BundlePath D:\backup\portability_bundle.zip -WorkspaceRoot E:\6_agentwenjiaoxitong
#   ... -Force          # overwrite existing base assets
#   ... -SkipVerify     # skip SHA256 verification (not recommended)

param(
    [Parameter(Mandatory = $true)]
    [string]$BundlePath,
    [string]$WorkspaceRoot = '',
    [switch]$Force,
    [switch]$SkipVerify
)

$ErrorActionPreference = 'Continue'

$ScriptDir = Split-Path -Parent $MyInvocation.MyCommand.Path
$AppRoot   = (Resolve-Path -LiteralPath (Join-Path $ScriptDir '..')).Path
$BundlePath = [System.IO.Path]::GetFullPath($BundlePath)

function Write-Step([string]$Message) {
    Write-Host ("[import] {0}" -f $Message) -ForegroundColor Cyan
}

function Fail([string]$Message) {
    Write-Host ("[import][ERROR] {0}" -f $Message) -ForegroundColor Red
    exit 1
}

function Resolve-Workspace {
    if (-not [string]::IsNullOrWhiteSpace($WorkspaceRoot)) {
        return [System.IO.Path]::GetFullPath($WorkspaceRoot)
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
    Fail 'Cannot find 2_ziliao\docker. Pass -WorkspaceRoot <path-to-6_agentwenjiaoxitong>.'
}

function Copy-DirContent([string]$Source, [string]$Destination, [switch]$Overwrite) {
    if (-not (Test-Path -LiteralPath $Source)) { Fail ("Missing bundle directory: {0}" -f $Source) }
    if ((Test-Path -LiteralPath $Destination) -and -not $Overwrite) {
        $existing = @(Get-ChildItem -LiteralPath $Destination -Force -ErrorAction SilentlyContinue)
        if ($existing.Count -gt 0) {
            Fail ("Destination exists and is not empty: {0}. Use -Force to overwrite." -f $Destination)
        }
    }
    New-Item -ItemType Directory -Path $Destination -Force | Out-Null
    Get-ChildItem -LiteralPath $Source -Force | ForEach-Object {
        Copy-Item -LiteralPath $_.FullName -Destination $Destination -Recurse -Force
    }
}

function Ensure-FreeSpace([string]$Path, [int64]$RequiredBytes) {
    $drive = (Get-Item -LiteralPath $Path).PSDrive
    if ($drive.Free -lt $RequiredBytes) {
        Fail ("Not enough free space on {0}: need {1:N2} GB, free {2:N2} GB" -f $drive.Name, ($RequiredBytes / 1GB), ($drive.Free / 1GB))
    }
}

if (-not (Test-Path -LiteralPath $BundlePath)) {
    Fail ("Bundle not found: {0}" -f $BundlePath)
}
$bundleSize = (Get-Item -LiteralPath $BundlePath).Length
Write-Step ("Bundle: {0} ({1:N2} GB)" -f $BundlePath, ($bundleSize / 1GB))

$stamp = (Get-Date).ToString('yyyyMMdd_HHmmss')
$temp  = Join-Path $env:TEMP ("portability_import_" + $stamp)
if (Test-Path -LiteralPath $temp) { Remove-Item -LiteralPath $temp -Recurse -Force }
New-Item -ItemType Directory -Path $temp -Force | Out-Null

Write-Step 'Extracting bundle'
$tar = Get-Command tar -CommandType Application -ErrorAction SilentlyContinue
if ($null -ne $tar) {
    & tar -x -f $BundlePath -C $temp
    $extractExit = $LASTEXITCODE
}
else {
    Expand-Archive -LiteralPath $BundlePath -DestinationPath $temp -Force
    $extractExit = $LASTEXITCODE
}
if ($extractExit -ne 0) {
    Fail ("Extraction failed (exit={0}). Temp kept at {1}" -f $extractExit, $temp)
}

$manifestPath = Join-Path $temp 'MANIFEST.json'
if (-not (Test-Path -LiteralPath $manifestPath)) {
    Fail ("MANIFEST.json not found in bundle. Temp: {0}" -f $temp)
}
$manifest = Get-Content -LiteralPath $manifestPath -Raw -Encoding UTF8 | ConvertFrom-Json

$workspace = Resolve-Workspace
New-Item -ItemType Directory -Path $workspace -Force | Out-Null
Write-Step ("Workspace: {0}" -f $workspace)

if (-not $SkipVerify) {
    Write-Step 'Verifying SHA256 manifest'
    foreach ($entry in $manifest.files) {
        $target = Join-Path $temp $entry.path
        if (-not (Test-Path -LiteralPath $target)) {
            Fail ("Missing file in bundle: {0}" -f $entry.path)
        }
        $item = Get-Item -LiteralPath $target
        if ($item.Length -ne [int64]$entry.bytes) {
            Fail ("Size mismatch: {0}" -f $entry.path)
        }
        $hash = (Get-FileHash -LiteralPath $target -Algorithm SHA256).Hash
        if ($hash -ne $entry.sha256) {
            Fail ("SHA256 mismatch: {0}" -f $entry.path)
        }
    }
    Write-Step 'SHA256 verification passed'
}

$modelBytes = [int64]$manifest.model_bytes
if ($modelBytes -gt 0) {
    Ensure-FreeSpace $workspace ($modelBytes + 2GB)
}

$baseDocker = Join-Path $workspace '2_ziliao\docker'
$destMysql  = Join-Path $baseDocker 'mysql'
$destEs     = Join-Path $baseDocker 'elasticsearch'
$destModel  = Join-Path $baseDocker 'embedding\bge-large-zh-v1.5'
@($baseDocker, (Join-Path $baseDocker 'embedding')) | ForEach-Object {
    New-Item -ItemType Directory -Path $_ -Force | Out-Null
}

Write-Step 'Restoring MySQL init SQL'
Copy-DirContent (Join-Path $temp 'base\mysql') $destMysql -Overwrite:$Force

Write-Step 'Restoring base compose files'
Copy-Item -LiteralPath (Join-Path $temp 'base\docker-compose.yaml') -Destination $baseDocker -Force
Copy-Item -LiteralPath (Join-Path $temp 'base\docker-compose.c5smoke.yaml') -Destination $baseDocker -Force

Write-Step 'Restoring Elasticsearch IK plugin/Dockerfile'
Copy-DirContent (Join-Path $temp 'base\elasticsearch') $destEs -Overwrite:$Force

if (Test-Path -LiteralPath (Join-Path $temp 'base\embedding\bge-large-zh-v1.5')) {
    Write-Step 'Restoring TEI model weights'
    Copy-DirContent (Join-Path $temp 'base\embedding\bge-large-zh-v1.5') $destModel -Overwrite:$Force
}
else {
    Write-Step 'Bundle has no model weights; put bge-large-zh-v1.5 under 2_ziliao\docker\embedding manually.'
}

$destMeta = Join-Path $AppRoot 'conf\meta_config.yaml'
if (-not (Test-Path -LiteralPath $destMeta) -or $Force) {
    $sourceMeta = Join-Path $temp 'app\conf\meta_config.yaml'
    if (Test-Path -LiteralPath $sourceMeta) {
        Write-Step 'Restoring conf/meta_config.yaml'
        Copy-Item -LiteralPath $sourceMeta -Destination $destMeta -Force
    }
}

$destEnvExample = Join-Path $ScriptDir '.env.example'
if (-not (Test-Path -LiteralPath $destEnvExample) -or $Force) {
    $sourceEnv = Join-Path $temp 'app\deploy\.env.example'
    if (Test-Path -LiteralPath $sourceEnv) {
        Copy-Item -LiteralPath $sourceEnv -Destination $destEnvExample -Force
    }
}
$destEnv = Join-Path $ScriptDir '.env'
if (-not (Test-Path -LiteralPath $destEnv)) {
    Copy-Item -LiteralPath $destEnvExample -Destination $destEnv -Force
    Write-Step 'Created deploy\.env from .env.example (fill DEEPSEEK_API_KEY before bootstrap).'
}

Remove-Item -LiteralPath $temp -Recurse -Force -ErrorAction SilentlyContinue

Write-Host ''
Write-Step 'Import complete'
Write-Host '  Next steps:'
Write-Host '    1) Edit deploy\.env and set DEEPSEEK_API_KEY to a real key.'
Write-Host '    2) powershell -ExecutionPolicy Bypass -File deploy\bootstrap.ps1 -RebuildIndex'
Write-Host '       (first boot on a new machine: rebuilds Qdrant columns/metrics and ES values)'
