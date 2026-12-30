# Synthesize the local pilot scripts into PCM files only. Never use speakers.
[CmdletBinding()]
param([Parameter(Mandatory)][string]$Manifest)
$ErrorActionPreference = 'Stop'
$root = Split-Path -Path (Resolve-Path -LiteralPath $Manifest).Path
$rows = Get-Content -LiteralPath $Manifest -Encoding UTF8 -Raw | ConvertFrom-Json
$category = New-Object -ComObject SAPI.SpObjectTokenCategory
$category.SetId('HKEY_LOCAL_MACHINE\SOFTWARE\Microsoft\Speech_OneCore\Voices', $false)
$voice = New-Object -ComObject SAPI.SpVoice
$voices = @{}
foreach ($name in 'Huihui','Kangkang','Yaoyao') {
    $token = $category.EnumerateTokens() | Where-Object { $_.GetDescription() -match $name } | Select-Object -First 1
    if (-not $token) { throw "Missing local voice $name" }
    $voices[$name] = $token
}
foreach ($row in $rows) {
    if ($row.id -notmatch '^[A-Z][0-9][.a-z_0-9]+$' -or -not $voices.ContainsKey($row.voice)) {
        throw 'Unknown sample or voice'
    }
    $path = Join-Path -Path $root -ChildPath ($row.id + '.wav')
    if (Test-Path -LiteralPath $path) { throw 'Existing sample' }
    $voice.Voice = $voices[$row.voice]
    $stream = New-Object -ComObject SAPI.SpFileStream
    $stream.Format.Type = 18
    $stream.Open($path, 3, $false)
    try {
        $voice.AllowAudioOutputFormatChangesOnNextSet = $false
        $voice.AudioOutputStream = $stream
        if (-not $voice.AudioOutputStream) { throw 'No file output stream' }
        $null = $voice.Speak([string]$row.text, 16)
    } finally {
        $stream.Close()
    }
}
