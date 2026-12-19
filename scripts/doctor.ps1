# Checks the installation and the running parts. Changes nothing.
. "$PSScriptRoot\common.ps1"
$script:Failures = 0
function Show-Check([string]$Name, [bool]$Good, [string]$Detail) {
    if (-not $Good) { $script:Failures++ }
    Write-Output ("{0,-5}{1,-22}{2}" -f $(if ($Good) { 'ok' } else { 'FAIL' }), $Name, $Detail)
}

$build = [Environment]::OSVersion.Version.Build
Show-Check 'Windows' ($build -ge 22000) "build $build"
$gpu = (nvidia-smi --query-gpu=name,driver_version,memory.used,memory.total --format=csv,noheader) -join '; '
Show-Check 'GPU' ([bool]$gpu) $gpu
$app = Join-Path $Root '.venv\Scripts\python.exe'
Show-Check 'app environment' (Test-Path $app) $app
Show-Check 'Dexter environment' (Test-Path "$DexterServer\.venv\Scripts\dexter-server.exe") $DexterServer
Show-Check '.env' (Test-Path "$Root\.env") "$Root\.env"

$planner = [uri](Get-Setting 'OPENAI_BASE_URL')
$local = $planner.Host -in '127.0.0.1', 'localhost'
Show-Check 'planner place' $true $(if ($local) { 'this computer' } else { "$($planner.Host): screenshots and words go there" })
if ($local) {
    Show-Check 'planner weights' (Test-Path "$Models\Holo-3.1-4B.Q4_K_M.gguf") $Models
}
try {
    $models = Invoke-RestMethod "$($planner.AbsoluteUri.TrimEnd('/'))/models" -TimeoutSec 4
    $wanted = Get-Setting 'OPENAI_MODEL'
    Show-Check 'planner answers' ($models.data.id -contains $wanted) "serves $($models.data.id -join ', '), .env wants $wanted"
} catch { Show-Check 'planner answers' $false $_.Exception.Message }
Show-Check 'Dexter answers' (Test-Port $DexterPort) "127.0.0.1:$DexterPort"
if (Get-Setting 'VOICE_URL') {
    try {
        $voice = Invoke-RestMethod (Get-Setting 'VOICE_URL') -TimeoutSec 4
        Show-Check 'voice answers' ($voice.voices -contains (Get-Setting 'VOICE')) $voice.model
    } catch { Show-Check 'voice answers' $false $_.Exception.Message }
}
$open = Get-NetTCPConnection -State Listen -LocalPort $PlannerPort, $DexterPort, $VoicePort -ErrorAction SilentlyContinue |
    Where-Object { $_.LocalAddress -notin '127.0.0.1', '::1' }
Show-Check 'ports are local' (-not $open) $(if ($open) { "$($open.LocalAddress):$($open.LocalPort) is open to the network" } else { 'only this computer can connect' })
if (Test-Path $app) {
    $microphones = & $app -X utf8 -c "from PySide6.QtWidgets import QApplication; a = QApplication([]); from open_skydive.voice.microphone import Microphone; print('; '.join(Microphone.device_names()))"
    Show-Check 'microphones' ([bool]$microphones) "$microphones"
}
$memory = (Get-Setting 'MEMORY_DIR') -replace '^~', $HOME
if ($memory) { Write-Output "     notes                 $memory" }
Write-Output "     app                   $(if (Get-Started 'app') { 'running' } else { 'not running' })"
if ($script:Failures) { Write-Output "$script:Failures checks failed."; exit 1 }
