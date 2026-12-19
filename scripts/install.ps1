# Installs everything OpenSkydive needs on Windows into this folder. Safe to run again.
# Downloads come from GitHub, PyPI, PyTorch and Hugging Face. Afterwards nothing needs the internet.
param([switch]$NoLocalPlanner, [switch]$NoVoice, [switch]$WithQ5)
. "$PSScriptRoot\common.ps1"

$LlamaRelease = 'https://github.com/ggml-org/llama.cpp/releases/download/b13523'
$Holo = 'https://huggingface.co/mradermacher/Holo-3.1-4B-GGUF/resolve/main'
$Archives = [ordered]@{
    'llama-b13523-bin-win-cuda-13.5-x64.zip' = 'b05769cd70530d0181522bca93443e9b4350940518566c101f8297ef23830ab1'
    'cudart-llama-bin-win-cuda-13.5-x64.zip' = 'c2bf4cc202bfbaaa7a0b75f5082457c3811326947bb216059b72839d844e9cba'
}
$Weights = [ordered]@{
    'Holo-3.1-4B.Q4_K_M.gguf' = 'cfdd26e8e9ee34de0c052ea68fb5c61dd8f34986fa3e1b631e2bab6ab1b44ac9'
    'Holo-3.1-4B.mmproj-f16.gguf' = '4eca6e6633c5384c4f6e220e1076fd6b96c53bc75baf421c553a8d8ba9649f5f'
}
if ($WithQ5) { $Weights['Holo-3.1-4B.Q5_K_M.gguf'] = '2d943b85707e971e9ca16410bf52b5187b599444f9b9d6ed86da2ca2a113dab4' }

function Invoke-Native([scriptblock]$Command) {
    & $Command
    if ($LASTEXITCODE -ne 0) { throw "Failed: $Command" }
}

function Get-Checked([string]$Url, [string]$Path, [string]$Hash) {
    if ((Test-Path $Path) -and (Get-FileHash $Path -Algorithm SHA256).Hash -eq $Hash) { return }
    Write-Output "downloading $(Split-Path $Path -Leaf)"
    New-Item -ItemType Directory -Force (Split-Path $Path) | Out-Null
    $part = "$Path.part"
    Invoke-Native { curl.exe --fail --location --silent --show-error --retry 3 --output $part $Url }
    $actual = (Get-FileHash $part -Algorithm SHA256).Hash
    if ($actual -ne $Hash) { Remove-Item $part -Confirm:$false; throw "Wrong checksum for ${Url}: $actual" }
    Move-Item $part $Path -Force
}

if (-not [Environment]::Is64BitOperatingSystem) { throw 'OpenSkydive needs 64-bit Windows.' }
foreach ($tool in 'git', 'uv') {
    if (-not (Get-Command $tool -ErrorAction SilentlyContinue)) { throw "$tool is missing. Install it with: winget install $(@{ git = 'Git.Git'; uv = 'astral-sh.uv' }[$tool])" }
}
if (-not (Get-Command nvidia-smi -ErrorAction SilentlyContinue)) { throw 'An NVIDIA GPU with a current driver is needed.' }

Push-Location $Root
try {
    Invoke-Native { git submodule update --init --recursive }
    Write-Output 'app and speech recognition'
    Invoke-Native { uv sync -p $Python }
    Write-Output 'Dexter server'
    Invoke-Native { uv sync -p $Python --project $DexterServer }
    if (-not $NoVoice) {
        Write-Output 'voice'
        Invoke-Native { uv sync -p $Python --project (Join-Path $Root 'tts') }
        Invoke-Native { & 'tts\.venv\Scripts\python.exe' -c "from huggingface_hub import snapshot_download as d; d('Qwen/Qwen3-TTS-12Hz-0.6B-CustomVoice', revision='85e237c12c027371202489a0ec509ded67b5e4b5')" }
    }
    if (-not $NoLocalPlanner) {
        foreach ($name in $Archives.Keys) {
            $zip = Join-Path $Llama $name
            Get-Checked "$LlamaRelease/$name" $zip $Archives[$name]
            Expand-Archive $zip $Llama -Force
        }
        foreach ($name in $Weights.Keys) { Get-Checked "$Holo/$name" (Join-Path $Models $name) $Weights[$name] }
    }
    Write-Output 'speech model'
    Invoke-Native { & '.venv\Scripts\python.exe' -c "import gigaam; gigaam.load_model('v4_rnnt', device='cpu')" }
    Write-Output 'Dexter weights'
    Invoke-Native { & "$DexterServer\.venv\Scripts\python.exe" -c "from huggingface_hub import snapshot_download as d; d('SteelmanLabs/Dexter-1-0.8B')" }
    if (-not (Test-Path '.env')) {
        Copy-Item '.env.windows.example' '.env'
        Write-Output 'wrote .env'
    }
} finally { Pop-Location }
Write-Output 'Done. Start with: powershell -ExecutionPolicy Bypass -File scripts\start.ps1'
