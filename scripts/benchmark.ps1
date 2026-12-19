# Measures the running servers. Results go to runtime\bench.
# -Live also plays spoken commands into the app: windows open and the mouse moves for minutes.
param([switch]$Live, [int]$Repeat = 1)
. "$PSScriptRoot\common.ps1"
& "$PSScriptRoot\start.ps1" -ServersOnly
$app = Join-Path $Root '.venv\Scripts\python.exe'
$env:PYTHONIOENCODING = 'utf-8'
Push-Location $Root
try {
    & $app -X utf8 bench\system.py
    & $app -X utf8 bench\voices.py
    & $app -X utf8 bench\assistant.py --out runtime\bench\assistant.json
    if ($Live) { & $app -X utf8 bench\e2e.py --repeat $Repeat }
} finally { Pop-Location }
