# Generate eight fixed test commands directly to files. No speaker or microphone.
[CmdletBinding()]
param([string]$OutDir = 'runs/parallel-voice')
$ErrorActionPreference = 'Stop'
$root = (Resolve-Path (Join-Path $PSScriptRoot '..')).Path
Push-Location -LiteralPath $root
try {
    $folder = New-Item -ItemType Directory -Path $OutDir
    $voice = New-Object -ComObject SAPI.SpVoice
    $category = New-Object -ComObject SAPI.SpObjectTokenCategory
    $category.SetId('HKEY_LOCAL_MACHINE\SOFTWARE\Microsoft\Speech_OneCore\Voices', $false)
    $names = 'Huihui', 'Kangkang', 'Yaoyao', 'Huihui', 'Kangkang', 'Yaoyao', 'Huihui', 'Kangkang'
    $rates = 0, 0, 0, 1, 1, 1, 0, 0
    $labels = '苹果', '香蕉', '西瓜', '蓝莓', '葡萄', '草莓', '柠檬', '芒果'
    for ($i = 0; $i -lt $labels.Count; $i++) {
        $token = $category.EnumerateTokens() | Where-Object { $_.GetDescription() -match $names[$i] } | Select-Object -First 1
        if (-not $token) { throw "Missing local voice $($names[$i])" }
        $voice.Voice = $token
        $voice.Rate = $rates[$i]
        $wave = Join-Path $folder.FullName ("{0}.wav" -f ($i+1))
        $stream = New-Object -ComObject SAPI.SpFileStream
        $stream.Format.Type = 18
        $stream.Open($wave, 3, $false)
        try {
            $voice.AllowAudioOutputFormatChangesOnNextSet = $false
            $voice.AudioOutputStream = $stream
            if (-not $voice.AudioOutputStream) { throw "No file output stream" }
            $null = $voice.Speak("请点击$($labels[$i])按钮。", 16)
        } finally {
            $stream.Close()
        }
        Get-Item -LiteralPath $wave | Select-Object Name, Length
    }
} finally {
    Pop-Location
}
