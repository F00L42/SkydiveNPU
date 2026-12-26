$ErrorActionPreference = 'Stop'
Set-Location (Split-Path -Parent $PSScriptRoot)
if (Test-Path -LiteralPath "$HOME\.codex\windows-tools\Use-CodexWindows.ps1") { & "$HOME\.codex\windows-tools\Use-CodexWindows.ps1" }
Start-Process -FilePath '.\.venv\Scripts\pythonw.exe' -ArgumentList '-m','deploy.windows','--gui'
