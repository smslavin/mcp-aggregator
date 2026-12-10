#Requires -RunAsAdministrator
<#
.SYNOPSIS
    Remove the service install_service.ps1 installed.

.PARAMETER ServicePrefix
    The service name's prefix. Default: the AGENT_RECON_SERVICE_PREFIX environment variable, else "AVEVA Agent Recon"; "AVEVA Demo" for
    an install from before #22.
#>
param([string]$ServicePrefix = $(if ($env:AGENT_RECON_SERVICE_PREFIX) { $env:AGENT_RECON_SERVICE_PREFIX } else { "AVEVA Agent Recon" }))

$svcName = "$ServicePrefix McpAggregator"
$svc = Get-Service -Name $svcName -ErrorAction SilentlyContinue
if (-not $svc) { Write-Host "$svcName not installed."; exit 0 }
if ($svc.Status -eq "Running") { nssm stop $svcName confirm }
nssm remove $svcName confirm
Write-Host "$svcName removed."
