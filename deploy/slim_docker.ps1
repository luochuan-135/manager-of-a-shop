#Requires -Version 5.1
# Safe Docker disk slimming playbook.
# Default is DRY-RUN: only prints stats/plan. Use -Execute to actually prune/compact.
#
# Usage:
#   powershell -File deploy\slim_docker.ps1                 # dry-run (safe)
#   powershell -File deploy\slim_docker.ps1 -Execute        # admin required
#   powershell -File deploy\slim_docker.ps1 -Execute -SkipPrune
#
# Safety:
# - Never passes --volumes to docker prune (would delete MySQL/ES/Qdrant data).
# - Never deletes the VHDX file.
# - Resolves the VHDX path from Docker settings-store (CustomWslDistroDir).

param(
    [switch]$Execute,
    [switch]$SkipPrune,
    [string]$VhdxPath = ''
)

$ErrorActionPreference = 'Continue'

$ScriptDir = Split-Path -Parent $MyInvocation.MyCommand.Path

function Write-Step([string]$Message) {
    Write-Host ("[slim] {0}" -f $Message) -ForegroundColor Cyan
}

function Fail([string]$Message) {
    Write-Host ("[slim][ERROR] {0}" -f $Message) -ForegroundColor Red
    exit 1
}

function Get-DriveFreeGb([string]$Path) {
    try {
        $root = [System.IO.Path]::GetPathRoot([System.IO.Path]::GetFullPath($Path))
        $drive = (Get-Item -LiteralPath $root).PSDrive
        return [math]::Round($drive.Free / 1GB, 2)
    }
    catch { return $null }
}

function Resolve-Vhdx {
    if (-not [string]::IsNullOrWhiteSpace($VhdxPath)) {
        $candidate = [System.IO.Path]::GetFullPath($VhdxPath)
        if (Test-Path -LiteralPath $candidate) { return $candidate }
        Fail ("VHDX not found: {0}" -f $candidate)
    }
    $candidates = @()
    $settings = Join-Path $env:APPDATA 'Docker\settings-store.json'
    if (Test-Path -LiteralPath $settings) {
        try {
            $payload = Get-Content -LiteralPath $settings -Raw -Encoding UTF8 | ConvertFrom-Json
            $custom = $payload.CustomWslDistroDir
            if (-not [string]::IsNullOrWhiteSpace($custom)) {
                $candidates += (Join-Path $custom 'disk\docker_data.vhdx')
            }
        }
        catch { }
    }
    $candidates += @(
        (Join-Path $env:LOCALAPPDATA 'Docker\wsl\disk\docker_data.vhdx'),
        'D:\DockerData\DockerDesktopWSL\disk\docker_data.vhdx'
    )
    foreach ($candidate in $candidates) {
        if (Test-Path -LiteralPath $candidate) {
            return [System.IO.Path]::GetFullPath($candidate)
        }
    }
    Fail 'Cannot find docker_data.vhdx. Pass -VhdxPath explicitly.'
}

function Test-Admin {
    $identity = [Security.Principal.WindowsIdentity]::GetCurrent()
    $principal = New-Object Security.Principal.WindowsPrincipal($identity)
    return $principal.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)
}

$vhdx = Resolve-Vhdx
$vhdxItem = Get-Item -LiteralPath $vhdx
$beforeGb = [math]::Round($vhdxItem.Length / 1GB, 2)
$freeGb = Get-DriveFreeGb $vhdx

Write-Step ("VHDX: {0}" -f $vhdx)
Write-Step ("VHDX size: {0} GB" -f $beforeGb)
Write-Step ("Drive free: {0} GB" -f $freeGb)
Write-Host ''
Write-Step 'Docker space usage:'
& docker system df 2>&1 | ForEach-Object { Write-Host $_ }
Write-Host ''

if (-not $Execute) {
    Write-Step 'DRY-RUN. Planned steps (re-run with -Execute as Administrator):'
    Write-Host '  1) docker system prune -a      (WITHOUT --volumes)'
    Write-Host '  2) docker desktop stop + wsl --shutdown'
    Write-Host '  3) Optimize-VHD -Path <vhdx> -Mode Full  (or diskpart compact fallback)'
    Write-Host '  4) docker desktop start; docker ps; docker system df'
    Write-Host ''
    Write-Host '  Red lines: never delete the VHDX; never prune --volumes without a data backup.'
    exit 0
}

if (-not (Test-Admin)) {
    Fail ' -Execute requires an Administrator PowerShell.'
}

if (-not $SkipPrune) {
    Write-Step 'Pruning unused images/containers/build cache (no volumes)'
    & docker system prune -a -f 2>&1 | ForEach-Object { Write-Host $_ }
    if ($LASTEXITCODE -ne 0) { Fail 'docker system prune failed.' }
}
else {
    Write-Step 'SkipPrune: skipping docker system prune -a'
}

Write-Step 'Stopping Docker Desktop and WSL'
& docker desktop stop 2>&1 | Out-Null
& wsl --shutdown 2>&1 | Out-Null
Start-Sleep -Seconds 10

$optimize = Get-Command Optimize-VHD -CommandType Cmdlet -ErrorAction SilentlyContinue
if ($null -ne $optimize) {
    Write-Step 'Compacting VHDX with Optimize-VHD'
    Optimize-VHD -Path $vhdx -Mode Full
    if (-not $?) { Fail 'Optimize-VHD failed.' }
}
else {
    Write-Step 'Optimize-VHD not available; using diskpart compact vdisk'
    $diskpartScript = Join-Path $env:TEMP ("slim_vhdx_" + (Get-Date).ToString('yyyyMMdd_HHmmss') + ".txt")
    @(
        ('select vdisk file="{0}"' -f $vhdx),
        'attach vdisk readonly',
        'compact vdisk',
        'detach vdisk',
        'exit'
    ) | Set-Content -LiteralPath $diskpartScript -Encoding ASCII
    & diskpart /s $diskpartScript 2>&1 | ForEach-Object { Write-Host $_ }
    if ($LASTEXITCODE -ne 0) { Fail ("diskpart failed. Script kept at {0}" -f $diskpartScript) }
    Remove-Item -LiteralPath $diskpartScript -Force -ErrorAction SilentlyContinue
}

$afterItem = Get-Item -LiteralPath $vhdx
$afterGb = [math]::Round($afterItem.Length / 1GB, 2)
Write-Step ("VHDX after compact: {0} GB (before {1} GB)" -f $afterGb, $beforeGb)

Write-Step 'Starting Docker Desktop'
$desktop = 'C:\Program Files\Docker\Docker\Docker Desktop.exe'
if (Test-Path -LiteralPath $desktop) {
    Start-Process -FilePath $desktop | Out-Null
}
$deadline = (Get-Date).AddSeconds(300)
while ((Get-Date) -lt $deadline) {
    Start-Sleep -Seconds 10
    & docker info *> $null
    if ($LASTEXITCODE -eq 0) { break }
    Write-Step 'Waiting for Docker engine...'
}
& docker ps --format 'table {{.Names}}\t{{.Status}}' 2>&1 | ForEach-Object { Write-Host $_ }
& docker system df 2>&1 | ForEach-Object { Write-Host $_ }
Write-Step 'Slimming complete. Verify your containers and run check_health.ps1.'
