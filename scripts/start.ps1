# Starts the local model servers and OpenSkydive. Running it twice starts nothing twice.
param([switch]$ServersOnly, [ValidateSet('Q4_K_M', 'Q5_K_M')][string]$Quant = 'Q4_K_M')
. "$PSScriptRoot\common.ps1"

if (-not (Test-Path (Join-Path $Root '.env'))) { throw 'There is no .env yet. Run scripts\install.ps1 first.' }

$planner = [uri](Get-Setting 'OPENAI_BASE_URL')
if ($planner.Host -eq '127.0.0.1' -and $planner.Port -eq $PlannerPort) {
    if (Get-Started 'planner') { Write-Output 'planner: already running' }
    elseif (Test-Port $PlannerPort) { Write-Output "planner: port $PlannerPort is served by another program, using that" }
    else {
        $arguments = @(
            '-m', "`"$Models\Holo-3.1-4B.$Quant.gguf`"", '--mmproj', "`"$Models\Holo-3.1-4B.mmproj-f16.gguf`"",
            '--alias', 'holo3.1-4b', '--host', '127.0.0.1', '--port', $PlannerPort, '-ngl', '99', '-fa', 'on',
            '-c', '16384', '--parallel', '2', '--kv-unified', '-b', '2048', '-ub', '1024', '--image-max-tokens', '1024',
            '--reasoning', 'off', '--jinja', '--no-ui', '--offline')
        $process = Start-Owned 'planner' (Join-Path $Llama 'llama-server.exe') $arguments $Runtime
        Wait-Port 'planner' $PlannerPort $process 120
        Write-Output "planner: Holo3.1-4B $Quant on 127.0.0.1:$PlannerPort"
    }
} else { Write-Output "planner: $($planner.Scheme)://$($planner.Authority) from .env. Screenshots and commands go there." }

if ((Get-Setting 'DEXTER_SERVER_URL') -eq "ws://127.0.0.1:$DexterPort/ws") {
    if (Get-Started 'dexter') { Write-Output 'dexter: already running' }
    elseif (Test-Port $DexterPort) { Write-Output "dexter: port $DexterPort is served by another program, using that" }
    else {
        $env:HF_HUB_OFFLINE = '1'
        $arguments = @('serve', '--host', '127.0.0.1', '--port', $DexterPort, '--device', 'cuda:0', '--keep-running')
        $process = Start-Owned 'dexter' (Join-Path $DexterServer '.venv\Scripts\dexter-server.exe') $arguments $DexterServer
        Wait-Port 'dexter' $DexterPort $process 180
        Write-Output "dexter: Dexter-1-0.8B on 127.0.0.1:$DexterPort"
    }
}

$voice = Get-Setting 'VOICE_URL'
if ((Get-Setting 'ASSISTANT') -eq 'true' -and $voice -eq "http://127.0.0.1:$VoicePort") {
    if (Get-Started 'voice') { Write-Output 'voice: already running' }
    elseif (Test-Port $VoicePort) { Write-Output "voice: port $VoicePort is served by another program, using that" }
    else {
        $env:HF_HUB_OFFLINE = '1'
        $folder = Join-Path $Root 'tts'
        $process = Start-Owned 'voice' (Join-Path $folder '.venv\Scripts\python.exe') @('-X', 'utf8', 'server.py', '--port', $VoicePort) $folder
        Wait-Port 'voice' $VoicePort $process 180
        Write-Output "voice: Qwen3-TTS 0.6B on 127.0.0.1:$VoicePort"
    }
}

if ($ServersOnly) { return }
if (Get-Started 'app') { Write-Output 'app: already running'; return }
$env:HF_HUB_OFFLINE = '1'
$process = Start-Owned 'app' (Join-Path $Root '.venv\Scripts\open-skydive.exe') @() $Root
Start-Sleep -Seconds 4
if ($process.HasExited) { Get-Content (Join-Path $Logs 'app.log') -Tail 15; throw 'OpenSkydive stopped while starting.' }
Write-Output "app: running. Press $(Get-Setting 'LISTEN_SHORTCUT') to talk, Escape twice to stop."
