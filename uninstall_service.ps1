#Requires -RunAsAdministrator
<#
.SYNOPSIS
    Remove the service install_service.ps1 installed.

.PARAMETER ServicePrefix
    The service name's prefix. Default: "AVEVA Agent Recon"; "AVEVA Demo" for
    an install from before #22.
#>
param([string]$ServicePrefix = "AVEVA Agent Recon")

$svcName = "$ServicePrefix McpAggregator"
$svc = Get-Service -Name $svcName -ErrorAction SilentlyContinue
if (-not $svc) { Write-Host "$svcName not installed."; exit 0 }
if ($svc.Status -eq "Running") { nssm stop $svcName confirm }
nssm remove $svcName confirm
Write-Host "$svcName removed."
