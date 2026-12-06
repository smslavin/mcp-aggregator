# Preflight check for the services an installer is about to create: the same
# file in mes-mcp, graccess-mcp, agent-chat-ui and mcp-aggregator (mes-mcp#178,
# graccess-mcp#173, agent-chat-ui#98, mcp-aggregator#29). Dot-source it and
# call Get-ServiceConflicts. Nothing here changes anything.
#
# An install made with another -ServicePrefix (before the rename, "AVEVA Demo")
# keeps running on the same ports. A new install beside it can't bind them:
# NSSM restarts it every 60 s, and after a reboot whichever starts first wins.

# Problems, as sentences, for the services in $Ports (full name -> its port or ports):
# - the same service installed under another prefix, with the command that
#   removes it. $Uninstall maps a name's part after the prefix (such as
#   "McpAggregator") to that command, and "*" to the one for the rest; {0}
#   in a command stands for the other prefix.
# - a port held by anything but the service that will own it, which the
#   install stops and replaces. $PortHint ends each of these.
function Get-ServiceConflicts {
    param(
        [Parameter(Mandatory)] [System.Collections.IDictionary]$Ports,
        [Parameter(Mandatory)] [string]$ServicePrefix,
        [Parameter(Mandatory)] [hashtable]$Uninstall,
        [string]$PortHint = ""
    )
    $others = @()
    $othersRunning = @{}       # name -> whether another prefix's copy of it runs
    $removals = [ordered]@{}   # removal command -> the services it removes
    foreach ($name in $Ports.Keys) {
        if (-not $name.StartsWith("$ServicePrefix ")) { continue }   # a -ServiceName of the user's own
        $suffix = $name.Substring($ServicePrefix.Length + 1)
        foreach ($other in @(Get-Service -Name "* $suffix" -ErrorAction SilentlyContinue |
                Where-Object { $_.Name -ne $name -and $_.Name -like "* $suffix" })) {
            $others += $other.Name
            if ($other.Status -eq "Running") { $othersRunning[$name] = $true }
            $prefix = $other.Name.Substring(0, $other.Name.Length - $suffix.Length - 1)
            $template = if ($Uninstall.ContainsKey($suffix)) { $Uninstall[$suffix] } else { $Uninstall["*"] }
            $command = $template -f $prefix
            if (-not $removals.Contains($command)) { $removals[$command] = @() }
            $removals[$command] += "'$($other.Name)'"
        }
    }
    foreach ($command in $removals.Keys) {
        "Installed under another -ServicePrefix, on the same ports: $($removals[$command] -join ', '). " +
            "Remove first with: $command"
    }

    $parents = @{}; $exes = @{}; $services = @{}
    foreach ($p in @(Get-CimInstance Win32_Process -ErrorAction SilentlyContinue)) {
        $parents[[int]$p.ProcessId] = [int]$p.ParentProcessId
        $exes[[int]$p.ProcessId] = $p.Name
    }
    foreach ($s in @(Get-CimInstance Win32_Service -Filter "ProcessId<>0" -ErrorAction SilentlyContinue)) {
        $services[[int]$s.ProcessId] = $s.Name
    }
    foreach ($name in $Ports.Keys) {
        foreach ($port in @($Ports[$name] | ForEach-Object { [int]$_ })) {
            $holders = @(Get-NetTCPConnection -LocalPort $port -State Listen -ErrorAction SilentlyContinue |
                Select-Object -ExpandProperty OwningProcess -Unique)
            foreach ($holderId in $holders) {
                if ($holderId -eq 4) {
                    # HTTP.sys (the .NET bridges' HttpListener, IIS): the kernel holds
                    # the port, so it can't be traced to a process. Take it as the
                    # service's own while that service, or its copy reported above, runs.
                    $own = Get-Service -Name $name -ErrorAction SilentlyContinue
                    if (($own -and $own.Status -eq "Running") -or $othersRunning.ContainsKey($name)) { continue }
                    "${name}: port $port is in use through HTTP.sys (System, PID 4), by IIS or another HTTP listener." +
                        "$(if ($PortHint) { " $PortHint" })"
                    continue
                }
                $service = Get-ServiceOfProcess $holderId $parents $services
                if ($service -eq $name -or $others -contains $service) { continue }   # replaced, or reported above
                $what = "$(if ($exes.ContainsKey([int]$holderId)) { $exes[[int]$holderId] } else { 'a process' }) (PID $holderId)"
                if ($service) { $what += " of service '$service'" }
                "${name}: port $port is in use by $what.$(if ($PortHint) { " $PortHint" })"
            }
        }
    }
}

# The service a process runs under, or "" for none. NSSM starts the venv's
# python.exe, a launcher that starts the interpreter that opens the port, so
# this walks up a few parents.
function Get-ServiceOfProcess([int]$ProcessId, [hashtable]$Parents, [hashtable]$Services) {
    for ($i = 0; $i -lt 5 -and $ProcessId -gt 0; $i++) {
        if ($Services.ContainsKey($ProcessId)) { return $Services[$ProcessId] }
        if (-not $Parents.ContainsKey($ProcessId)) { break }
        $ProcessId = $Parents[$ProcessId]
    }
    return ""
}
