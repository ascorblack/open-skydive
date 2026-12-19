# Stops only the processes start.ps1 started.
. "$PSScriptRoot\common.ps1"
foreach ($name in 'app', 'voice', 'dexter', 'planner') {
    if (Stop-Owned $name) { Write-Output "${name}: stopped" } else { Write-Output "${name}: not running" }
}
