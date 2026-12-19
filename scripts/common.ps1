# Shared by the other scripts. Paths, pins and the processes this project starts.
$ErrorActionPreference = 'Stop'
$Root = Split-Path $PSScriptRoot -Parent
$Runtime = Join-Path $Root 'runtime'
$Logs = Join-Path $Runtime 'logs'
$Pids = Join-Path $Runtime 'run'
$Models = Join-Path $Runtime 'models'
$Llama = Join-Path $Runtime 'llama'
$DexterServer = Join-Path $Root 'dexter\src\server'
$Python = 'cpython-3.13-windows-x86_64-none'
$PlannerPort = 8091
$DexterPort = 8765
$VoicePort = 8092

function Get-Setting([string]$Name) {
    $file = Join-Path $Root '.env'
    if (-not (Test-Path $file)) { return '' }
    $line = Get-Content $file -Encoding UTF8 | Where-Object { $_ -match "^$Name=" } | Select-Object -Last 1
    if ($line) { return $line.Substring($Name.Length + 1).Trim() }
    return ''
}

function Test-Port([int]$Port) {
    $client = New-Object Net.Sockets.TcpClient
    try { return $client.ConnectAsync('127.0.0.1', $Port).Wait(300) } catch { return $false } finally { $client.Dispose() }
}

# A pid file counts only while the same executable still runs under that id.
function Get-Started([string]$Name) {
    $file = Join-Path $Pids "$Name.json"
    if (-not (Test-Path $file)) { return $null }
    $saved = Get-Content $file -Raw | ConvertFrom-Json
    $process = Get-Process -Id $saved.id -ErrorAction SilentlyContinue
    if ($process -and $process.Path -eq $saved.path -and $process.StartTime.Ticks -eq $saved.started) { return $process }
    Remove-Item $file -Confirm:$false
    return $null
}

function Start-Owned([string]$Name, [string]$Path, [string[]]$Arguments, [string]$Folder) {
    New-Item -ItemType Directory -Force $Logs, $Pids | Out-Null
    $extra = @{}
    if ($Arguments) { $extra.ArgumentList = $Arguments }
    $process = Start-Process $Path @extra -WorkingDirectory $Folder -WindowStyle Hidden -PassThru `
        -RedirectStandardOutput (Join-Path $Logs "$Name.out.log") -RedirectStandardError (Join-Path $Logs "$Name.log")
    # A process this young may not know its own path yet.
    @{ id = $process.Id; path = (Resolve-Path $Path).Path; started = $process.StartTime.Ticks } | ConvertTo-Json |
        Set-Content (Join-Path $Pids "$Name.json") -Encoding ascii
    return $process
}

function Stop-Owned([string]$Name) {
    $process = Get-Started $Name
    if (-not $process) { return $false }
    # The Python launchers run the server in a child process.
    Get-CimInstance Win32_Process -Filter "ParentProcessId=$($process.Id)" |
        ForEach-Object { Stop-Process -Id $_.ProcessId -Force -Confirm:$false -ErrorAction SilentlyContinue }
    Stop-Process -Id $process.Id -Force -Confirm:$false -ErrorAction SilentlyContinue
    Remove-Item (Join-Path $Pids "$Name.json") -Confirm:$false
    return $true
}

function Wait-Port([string]$Name, [int]$Port, $Process, [int]$Seconds) {
    $until = (Get-Date).AddSeconds($Seconds)
    while (-not (Test-Port $Port)) {
        if ($Process.HasExited) { throw "$Name stopped while starting. See $Logs\$Name.log" }
        if ((Get-Date) -gt $until) { throw "$Name did not open port $Port within $Seconds s. See $Logs\$Name.log" }
        Start-Sleep -Milliseconds 300
    }
}
