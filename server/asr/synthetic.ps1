# Windows-only test data. SAPI is routed directly to WAV files before Speak.
[CmdletBinding()]
param([string]$OutRoot)
$ErrorActionPreference = "Stop"
$root = (Resolve-Path (Join-Path $PSScriptRoot "../..")).Path
Push-Location -LiteralPath $root
try {
    if (Test-Path -LiteralPath "$HOME\.codex\windows-tools\Use-CodexWindows.ps1") { & "$HOME\.codex\windows-tools\Use-CodexWindows.ps1" }
    if ($OutRoot) {
        $destination = (New-Item -ItemType Directory -Path $OutRoot).FullName
    } else {
        $destination = Join-Path $root "runs"
    }
    $raw = Join-Path $destination "asr-synthetic-source"
    $null = New-Item -ItemType Directory -Force -Path $raw
    $voice = New-Object -ComObject SAPI.SpVoice
    $desktop = $voice.GetVoices() | Where-Object { $_.GetDescription() -match "Huihui" } | Select-Object -First 1
    $category = New-Object -ComObject SAPI.SpObjectTokenCategory
    $category.SetId("HKEY_LOCAL_MACHINE\SOFTWARE\Microsoft\Speech_OneCore\Voices", $false)
    $names = @("Kangkang", "Yaoyao", "Huihui")
    $speakers = @($desktop)
    foreach ($name in $names) {
        $token = $category.EnumerateTokens() | Where-Object { $_.GetDescription() -match $name } | Select-Object -First 1
        if (-not $token) { throw "Missing local voice $name" }
        $speakers += $token
    }
    if (-not $desktop) { throw "Missing local desktop Huihui voice" }
    $rates = @(0, 1, 0, -1)
    $cases = Import-Csv -LiteralPath (Join-Path $PSScriptRoot "commands.tsv") -Delimiter ([char]9) -Encoding UTF8
    $rows = foreach ($case in $cases) {
        if ($case.id -notmatch '^[0-9]{3}$') { throw "Invalid sample identifier" }
        $profile = ([int]$case.id - 1) % 4
        $file = Join-Path $raw ($case.id + ".wav")
        $stream = New-Object -ComObject SAPI.SpFileStream
        $stream.Format.Type = 18 # SAFT16kHz16BitMono
        $stream.Open($file, 3, $false)
        try {
            $voice.Voice = $speakers[$profile]
            $voice.Rate = $rates[$profile]
            $voice.AllowAudioOutputFormatChangesOnNextSet = $false
            $voice.AudioOutputStream = $stream
            if (-not $voice.AudioOutputStream) { throw "No file output stream" }
            $text = $case.reference
            if ($case.scenario -eq "short_pause") {
                $split = @{"066"=1; "067"=3; "068"=2; "069"=6; "070"=10}[$case.id]
                $text = $text.Insert($split, '<silence msec="100"/>')
                $null = $voice.Speak($text, 8)
            } else {
                $null = $voice.Speak($text, 16)
            }
            [PSCustomObject]@{id=$case.id; voice=$voice.Voice.GetDescription(); rate=$voice.Rate}
        } finally {
            $stream.Close()
        }
    }
    $rows | ConvertTo-Json -Depth 3 | Set-Content -LiteralPath (Join-Path $raw "voices.json") -Encoding UTF8
    & ".\.venv\Scripts\python.exe" -m server.asr.synthetic --root $destination
    if ($LASTEXITCODE) { throw "Synthetic clip packaging failed" }
} finally {
    Pop-Location
}
