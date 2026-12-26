param([switch] $RuntimeOnly)
$ErrorActionPreference = 'Stop'
Set-Location $PSScriptRoot
if (Test-Path -LiteralPath "$HOME\.codex\windows-tools\Use-CodexWindows.ps1") { & "$HOME\.codex\windows-tools\Use-CodexWindows.ps1" }
function Invoke-CheckedTool($Tool, [string[]] $Arguments) {
    & $Tool @Arguments
    if ($LASTEXITCODE -ne 0) { throw "$Tool failed ($LASTEXITCODE)" }
}
function Initialize-ReferenceRepo($Repo, $Revision, $Tag) {
    $path = "upstream/" + $Repo.Split('/')[-1]
    if (!(Test-Path $path)) {
        $options = @('clone','--no-checkout')
        if ($Tag) { $options += @('--depth','1','--branch',$Tag) }
        Invoke-CheckedTool git ($options + @("https://github.com/$Repo.git",$path))
        Invoke-CheckedTool git @('-C',$path,'checkout','--detach',$Revision)
    }
    if (!(Test-Path "$path/.git") -or (git -C $path rev-parse HEAD) -ne $Revision) {
        throw "Unexpected revision at $path. Existing files left in place."
    }
    if (git -C $path status --porcelain) { Write-Warning "$path has local changes" }
}
Initialize-ReferenceRepo Pranjal2041/FlashCUA 963db43d376a270ca5e14d1bdd87da684d288d15
if (!$RuntimeOnly) {
    Initialize-ReferenceRepo vllm-project/vllm 4cc0dd4cb95e7cbe783e2532778520cfda95b914 v0.35.0
    Initialize-ReferenceRepo vllm-project/vllm-ascend 4ec488863837a0b4562a6217c302c3fa96652d9f v0.35.0rc1
}
if (!(Test-Path .venv)) { Invoke-CheckedTool uv @('venv','--python','3.12','.venv') }
$py = '.venv\Scripts\python.exe'
Invoke-CheckedTool uv @('pip','install','--python',$py,'-r','requirements-win.lock')
Invoke-CheckedTool uv @('pip','check','--python',$py)
# A shared Windows TEMP can contain a pytest directory owned by another identity.
# Use a new, private project path so pytest cannot clean another run's files.
$testRoot = Join-Path $PSScriptRoot 'runs'
New-Item -ItemType Directory -Force -Path $testRoot | Out-Null
$testTemp = Join-Path $testRoot ("pytest-" + [guid]::NewGuid().ToString('N'))
Invoke-CheckedTool $py @('-m','pytest','-q','-rs','--basetemp',$testTemp,'tests')
