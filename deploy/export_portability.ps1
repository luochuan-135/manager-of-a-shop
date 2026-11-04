#Requires -Version 5.1
# Export a portable bundle: base MySQL SQL, ES plugin, TEI model weights,
# compose files, deployment configs and meta_config.yaml.
#
# Usage:
#   powershell -ExecutionPolicy Bypass -File deploy\export_portability.ps1
#   powershell -ExecutionPolicy Bypass -File deploy\export_portability.ps1 -SkipModel
#   powershell -ExecutionPolicy Bypass -File deploy\export_portability.ps1 -OutputPath D:\backup\portability_bundle.zip -Force
#
# Notes:
# - The bundle never contains deploy/.env or any real API key.
# - Qdrant/ES indexes are NOT exported; they are rebuilt from MySQL + meta_config.yaml
#   by `bootstrap.ps1 -RebuildIndex` on the target machine.
# - Model weights are ~1.2 GB; the bundle is expected to be >1 GB. Do not commit it.

param(
    [string]$WorkspaceRoot = '',
    [string]$OutputPath = '',
    [switch]$SkipModel,
    [switch]$Force
)

$ErrorActionPreference = 'Continue'

$ScriptDir = Split-Path -Parent $MyInvocation.MyCommand.Path
$AppRoot   = (Resolve-Path -LiteralPath (Join-Path $ScriptDir '..')).Path
$Utf8NoBom = New-Object System.Text.UTF8Encoding($false)

function Write-Step([string]$Message) {
    Write-Host ("[export] {0}" -f $Message) -ForegroundColor Cyan
}

function Fail([string]$Message) {
    Write-Host ("[export][ERROR] {0}" -f $Message) -ForegroundColor Red
    exit 1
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
    Fail 'Cannot find 2_ziliao\docker\docker-compose.yaml. Pass -WorkspaceRoot.'
}

function Copy-Required([string]$Source, [string]$Destination) {
    if (-not (Test-Path -LiteralPath $Source)) {
        Fail ("Required path does not exist: {0}" -f $Source)
    }
    Copy-Item -LiteralPath $Source -Destination $Destination -Recurse -Force
}

# ---- resolve paths ---------------------------------------------------------
$workspace  = Resolve-Workspace
$baseDocker = Join-Path $workspace '2_ziliao\docker'
$modelDir   = Join-Path $baseDocker 'embedding\bge-large-zh-v1.5'
$sqlDir     = Join-Path $baseDocker 'mysql'
$esDir      = Join-Path $baseDocker 'elasticsearch'

if ([string]::IsNullOrWhiteSpace($OutputPath)) {
    $OutputPath = Join-Path $ScriptDir 'dist\portability_bundle.zip'
}
$OutputPath = [System.IO.Path]::GetFullPath($OutputPath)
$outDir = Split-Path -Parent $OutputPath
if (-not (Test-Path -LiteralPath $outDir)) {
    New-Item -ItemType Directory -Path $outDir -Force | Out-Null
}
if ((Test-Path -LiteralPath $OutputPath) -and -not $Force) {
    Fail ("Output already exists: {0}. Use -Force to overwrite." -f $OutputPath)
}

$stamp   = (Get-Date).ToString('yyyyMMdd_HHmmss')
$staging = Join-Path $env:TEMP ("portability_export_" + $stamp)
if (Test-Path -LiteralPath $staging) { Remove-Item -LiteralPath $staging -Recurse -Force }
New-Item -ItemType Directory -Path $staging -Force | Out-Null

$bundleBase = Join-Path $staging 'base'
$bundleApp  = Join-Path $staging 'app'
$bundleDeploy = Join-Path $bundleApp 'deploy'
$bundleConf   = Join-Path $bundleApp 'conf'
@($bundleBase, $bundleApp, $bundleDeploy, $bundleConf) | ForEach-Object {
    New-Item -ItemType Directory -Path $_ -Force | Out-Null
}

# ---- base assets -----------------------------------------------------------
Write-Step 'Copying MySQL init SQL'
$sqlDest = Join-Path $bundleBase 'mysql'
New-Item -ItemType Directory -Path $sqlDest -Force | Out-Null
Copy-Required $sqlDir $bundleBase

Write-Step 'Copying Elasticsearch IK plugin/Dockerfile'
$esDest = Join-Path $bundleBase 'elasticsearch'
Copy-Required $esDir $bundleBase

Write-Step 'Copying base compose files'
Copy-Required (Join-Path $baseDocker 'docker-compose.yaml') $bundleBase
Copy-Required (Join-Path $baseDocker 'docker-compose.c5smoke.yaml') $bundleBase

if ($SkipModel) {
    Write-Step 'Skipping TEI model weights (-SkipModel)'
}
else {
    Write-Step 'Copying TEI model weights (~1.2 GB, this can take a while)'
    $modelDest = Join-Path $bundleBase 'embedding'
    New-Item -ItemType Directory -Path $modelDest -Force | Out-Null
    Copy-Required $modelDir $modelDest
}

# ---- app/deploy files ------------------------------------------------------
Write-Step 'Copying deployment configs (no .env / no secrets)'
$appFiles = @(
    'docker-compose.app.yaml',
    'app_config.container.yaml',
    'Dockerfile.app',
    'bootstrap.ps1',
    'README.md',
    '.env.example',
    'import_portability.ps1',
    'export_portability.ps1',
    'PORTABILITY.md'
)
foreach ($name in $appFiles) {
    $source = Join-Path $ScriptDir $name
    if (Test-Path -LiteralPath $source) {
        Copy-Item -LiteralPath $source -Destination (Join-Path $bundleDeploy $name) -Force
    }
    else {
        Write-Step ("Optional app file missing, skipped: {0}" -f $name)
    }
}

Write-Step 'Copying conf/meta_config.yaml'
$metaConfig = Join-Path $AppRoot 'conf\meta_config.yaml'
if (Test-Path -LiteralPath $metaConfig) {
    Copy-Item -LiteralPath $metaConfig -Destination (Join-Path $bundleConf 'meta_config.yaml') -Force
}
else {
    Write-Step 'conf/meta_config.yaml not found; index rebuild will need it on the target machine.'
}

# ---- manifest --------------------------------------------------------------
Write-Step 'Computing SHA256 manifest'
$files = @(Get-ChildItem -LiteralPath $staging -Recurse -File | Sort-Object FullName)
$manifestFiles = New-Object System.Collections.Generic.List[object]
$totalBytes = [int64]0
foreach ($file in $files) {
    $relative = $file.FullName.Substring($staging.Length).TrimStart('\')
    $hash = (Get-FileHash -LiteralPath $file.FullName -Algorithm SHA256).Hash
    $manifestFiles.Add([PSCustomObject]@{
        path   = $relative
        bytes  = $file.Length
        sha256 = $hash
    })
    $totalBytes += $file.Length
}

$modelBytes = 0
if (-not $SkipModel) {
    $modelBytes = (Get-ChildItem -LiteralPath $modelDir -Recurse -File | Measure-Object Length -Sum).Sum
}

$manifest = [PSCustomObject]@{
    generated_at    = (Get-Date).ToString('o')
    app_root        = $AppRoot
    workspace_root  = $workspace
    model_included  = (-not $SkipModel)
    model_bytes     = $modelBytes
    total_bytes     = $totalBytes
    files           = $manifestFiles
}
$manifestPath = Join-Path $staging 'MANIFEST.json'
[System.IO.File]::WriteAllText($manifestPath, ($manifest | ConvertTo-Json -Depth 5), $Utf8NoBom)
$totalBytes += (Get-Item -LiteralPath $manifestPath).Length

# ---- zip -------------------------------------------------------------------
Write-Step ("Creating archive: {0}" -f $OutputPath)
$tar = Get-Command tar -CommandType Application -ErrorAction SilentlyContinue
if ($null -ne $tar) {
    & tar -a -c -f $OutputPath -C $staging .
    $zipExit = $LASTEXITCODE
}
else {
    Write-Step 'tar not found; falling back to Compress-Archive'
    if (Test-Path -LiteralPath $OutputPath) { Remove-Item -LiteralPath $OutputPath -Force }
    Compress-Archive -Path (Join-Path $staging '*') -DestinationPath $OutputPath -CompressionLevel Optimal -Force
    $zipExit = $LASTEXITCODE
}
if ($zipExit -ne 0 -or -not (Test-Path -LiteralPath $OutputPath)) {
    Fail ("Archive creation failed (exit={0}). Staging kept at {1}" -f $zipExit, $staging)
}

$zipItem = Get-Item -LiteralPath $OutputPath
$zipHash = (Get-FileHash -LiteralPath $OutputPath -Algorithm SHA256).Hash
$zipBytes = $zipItem.Length

Remove-Item -LiteralPath $staging -Recurse -Force -ErrorAction SilentlyContinue

Write-Host ''
Write-Step 'Export complete'
Write-Host ("  bundle     : {0}" -f $OutputPath)
Write-Host ("  bundle size: {0:N2} GB" -f ($zipBytes / 1GB))
Write-Host ("  source size: {0:N2} GB" -f ($totalBytes / 1GB))
Write-Host ("  model      : {0}" -f $(if ($SkipModel) { 'skipped' } else { ('{0:N2} GB' -f ($modelBytes / 1GB)) }))
Write-Host ("  sha256     : {0}" -f $zipHash)
Write-Host '  Next: copy the zip to external storage, then run import_portability.ps1 on the target machine.'
