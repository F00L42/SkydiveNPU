# Local demo companion for an already running interactive client.
[CmdletBinding()]
param(
    [ValidateSet(1, 2, 3, 4)][int]$Peers = 1,
    [ValidateRange(1, 20)][int]$Rounds = 5,
    [string]$HomeDir,
    [switch]$KeepOpen
)
$ErrorActionPreference = 'Stop'
$children = @()
$exitCode = 0
try {
    if (-not $HomeDir) { $HomeDir = $PSScriptRoot }
    $root = (Resolve-Path -LiteralPath $HomeDir).Path
    $exe = (Resolve-Path -LiteralPath (Join-Path $root 'Skydive\Skydive.exe')).Path
    $voice = (Resolve-Path -LiteralPath (Join-Path $root 'speech')).Path
    # Never send an unknown test flag to an ordinary v2 launcher.
    $module = Join-Path $root 'Skydive\runtime\app\bench\parallel.py'
    if (-not (Test-Path -LiteralPath $module -PathType Leaf)) { throw '需要支持模拟桌面的并发开发版。' }
    $dest = Join-Path $root ('simulations\' + (Get-Date -Format 'yyyyMMdd-HHmmss-fff'))
    $null = New-Item -ItemType Directory -Path $dest
    $go = Join-Path $dest 'go.json'
    $utf8 = [System.Text.UTF8Encoding]::new($false)
    Write-Host "正在连接 $Peers 个模拟用户。请确认自己的悬浮条显示「录音中」，再切回要操作的应用。"
    Write-Host '请保留此窗口直到陪测结束。模拟用户只操作各自的测试画面。'
    foreach ($i in 1..$Peers) {
        $wav = (Resolve-Path -LiteralPath (Join-Path $voice "$i.wav")).Path
        $plan = Join-Path $dest "plan-$i.json"
        $params = @{slot=$i; out=(Join-Path $dest "$i"); go=$go; wav=$wav; rounds=$Rounds; timeout=90}
        [IO.File]::WriteAllText($plan, ($params | ConvertTo-Json), $utf8)
        $children += Start-Process -FilePath $exe -ArgumentList '--bench-plan', ('"' + $plan + '"') -WindowStyle Hidden -PassThru
    }
    $end = [DateTime]::UtcNow.AddSeconds(75)
    do {
        if (@($children | Where-Object { $_.HasExited }).Count) { throw '有模拟用户未能连接，请检查配置和网络。' }
        $connected = @(1..$Peers | Where-Object { Test-Path -LiteralPath (Join-Path $dest "$_\ready.json") }).Count
        if ([DateTime]::UtcNow -gt $end) { throw '等待超时，请确认服务器有足够的空闲席位。' }
        Start-Sleep -Milliseconds 100
    } until ($connected -eq $Peers)
    $at = ([DateTimeOffset]::UtcNow.ToUnixTimeMilliseconds() + 800) / 1000.0
    [IO.File]::WriteAllText("$go.tmp", (@{at=$at} | ConvertTo-Json), $utf8)
    [IO.File]::Move("$go.tmp", $go)
    Write-Host "$Peers 个模拟用户开始操作，每人 $Rounds 轮。现在可以对悬浮条说指令。"
    $end = [DateTime]::UtcNow.AddSeconds(95 * $Rounds + 10)
    while (@($children | Where-Object { -not $_.HasExited }).Count) {
        if ([DateTime]::UtcNow -gt $end) { throw '测试超时。' }
        Start-Sleep -Milliseconds 250
    }
    $ok = 0
    foreach ($i in 1..$Peers) {
        $report = Get-Content -LiteralPath (Join-Path $dest "$i\result.json") -Raw -Encoding UTF8 | ConvertFrom-Json
        $ok += @($report.rounds | Where-Object { $_.ok }).Count
        if (-not $report.ok) { $exitCode = 1 }
    }
    Write-Host "模拟操作结束。通过 $ok / $($Peers * $Rounds) 次。"
} catch {
    Write-Host $_.Exception.Message
    $exitCode = 1
} finally {
    foreach ($child in $children) {
        if (-not $child.HasExited) { $child.Kill() }
    }
}
if ($KeepOpen) { $null = Read-Host '按回车关闭陪测窗口' }
exit $exitCode
