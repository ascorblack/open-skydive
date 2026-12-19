# Speaks bench/phrases.json with the installed Windows voices into 16 kHz mono WAV files.
param([string]$Out = "$PSScriptRoot\..\runtime\bench\audio")
$ErrorActionPreference = 'Stop'
Add-Type -AssemblyName System.Speech
New-Item -ItemType Directory -Force $Out | Out-Null
$format = New-Object System.Speech.AudioFormat.SpeechAudioFormatInfo(16000, 'Sixteen', 'Mono')
$voices = @{ ru = 'ru-RU'; en = 'en-US' }
$phrases = Get-Content -Raw -Encoding UTF8 "$PSScriptRoot\phrases.json" | ConvertFrom-Json
foreach ($phrase in $phrases) {
    $speaker = New-Object System.Speech.Synthesis.SpeechSynthesizer
    $speaker.SelectVoiceByHints('NotSet', 'NotSet', 0, [Globalization.CultureInfo]$voices[$phrase.lang])
    $speaker.SetOutputToWaveFile((Join-Path $Out "$($phrase.id).wav"), $format)
    $speaker.Speak($phrase.text)
    $speaker.Dispose()
}
Write-Output "$($phrases.Count) phrases in $Out"
