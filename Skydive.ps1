$ErrorActionPreference = "Stop"
Set-Location $PSScriptRoot
if (Test-Path -LiteralPath "$HOME\.codex\windows-tools\Use-CodexWindows.ps1") { & "$HOME\.codex\windows-tools\Use-CodexWindows.ps1" }
& ".\.venv\Scripts\python.exe" -m deploy.windows @args
exit $LASTEXITCODE
