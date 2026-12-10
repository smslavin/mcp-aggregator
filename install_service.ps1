#Requires -RunAsAdministrator
<#
.SYNOPSIS
    Install the MCP Aggregator as a Windows service via NSSM.

.DESCRIPTION
    Installs one service: <ServicePrefix> McpAggregator (port 8100).
    NSSM must be on PATH (https://nssm.cc/download). Run as Administrator.

    The aggregator discovers tools from its backend MCP servers at startup,
    and keeps retrying a backend that isn't up yet, so it depends on no other
    service. A dependency would make stopping any one backend's service stop
    the aggregator, and with it every product's tools.

.PARAMETER ServicePrefix
    The service name's prefix. Default: the AGENT_RECON_SERVICE_PREFIX environment variable, else "AVEVA Agent Recon". An install from
    before #22 used "AVEVA Demo": the script refuses while it is there, and
    gives the command that removes it.

.EXAMPLE
    # Edit the Configuration block below, then:
    .\install_service.ps1
#>
param([string]$ServicePrefix = $(if ($env:AGENT_RECON_SERVICE_PREFIX) { $env:AGENT_RECON_SERVICE_PREFIX } else { "AVEVA Agent Recon" }))

Set-StrictMode -Version Latest
$ErrorActionPreference = "Stop"

# -- Configuration --------------------------------------------------------------

$Root          = $PSScriptRoot
$Port          = "8100"
$BackendsFile  = "backends.production.json"  # relative to $Root; use backends.json for demo

# -- End Configuration ----------------------------------------------------------

if (-not (Get-Command nssm -ErrorAction SilentlyContinue)) {
    Write-Error "nssm not found on PATH. Download from https://nssm.cc/download and add to PATH."
}

$svcName = "$ServicePrefix McpAggregator"

# Another aggregator, such as one installed before the rename to "AVEVA Agent
# Recon", would keep the port: the new one would restart every 60 s, and after
# a reboot whichever started first would win (#29).
. (Join-Path $Root "scripts\ServiceConflicts.ps1")
$problems = @(Get-ServiceConflicts @{ $svcName = [int]$Port } -ServicePrefix $ServicePrefix `
    -PortHint "Stop it, or change `$Port in this script." `
    -Uninstall @{ "*" = '.\uninstall_service.ps1 -ServicePrefix "{0}"' })
if ($problems.Count -gt 0) {
    Write-Host "`nCannot install; fix these first:" -ForegroundColor Red
    $problems | ForEach-Object { Write-Host "  - $_" -ForegroundColor Red }
    exit 1
}

# backends.production.json is gitignored (site-specific). Seed it from the
# committed example on first install; never overwrite an existing one.
$backendsPath = Join-Path $Root $BackendsFile
if (-not (Test-Path $backendsPath)) {
    $example = [System.IO.Path]::ChangeExtension($backendsPath, ".example.json")
    if (-not (Test-Path $example)) {
        Write-Error "$BackendsFile not found and no example to copy ($example)."
    }
    Copy-Item $example $backendsPath
    Write-Host "Created $BackendsFile from $(Split-Path $example -Leaf)"
}

$LogDir = Join-Path $Root "logs"
New-Item -ItemType Directory -Path $LogDir -Force | Out-Null

$exe     = Join-Path $Root ".venv\Scripts\python.exe"

Write-Host "Installing $svcName ..." -ForegroundColor Cyan

$existing = Get-Service -Name $svcName -ErrorAction SilentlyContinue
if ($existing) {
    if ($existing.Status -eq "Running") { nssm stop $svcName confirm }
    nssm remove $svcName confirm
}

nssm install $svcName $exe "server.py"
nssm set $svcName AppDirectory $Root
nssm set $svcName Description "MCP Aggregator - unified SSE endpoint for all backend MCP servers (port $Port)"

$envBlock = "AGGREGATOR_PORT=$Port`nBACKENDS_FILE=$BackendsFile"
nssm set $svcName AppEnvironmentExtra $envBlock

nssm set $svcName AppStdout (Join-Path $LogDir "mcp-aggregator-stdout.log")
nssm set $svcName AppStderr (Join-Path $LogDir "mcp-aggregator-stderr.log")
nssm set $svcName AppStdoutCreationDisposition 4
nssm set $svcName AppStderrCreationDisposition 4
nssm set $svcName AppRotateFiles 1
nssm set $svcName AppRotateBytes 10485760

nssm set $svcName AppExit Default Restart
nssm set $svcName AppRestartDelay 60000
nssm set $svcName Start SERVICE_AUTO_START

# No service dependencies: the aggregator retries a backend that isn't up yet,
# and a dependency would stop it whenever one backend's service stops
# (mcp-aggregator#11). Older installs set some; clear them.
Remove-ItemProperty -Path "HKLM:\SYSTEM\CurrentControlSet\Services\$svcName" -Name DependOnService -ErrorAction SilentlyContinue

nssm start $svcName
Start-Sleep -Milliseconds 500
$status = (Get-Service -Name $svcName).Status
Write-Host "$svcName - $status" -ForegroundColor Green
Write-Host "Logs: $LogDir"
