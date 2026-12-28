<#
.\transport\build.ps1 -Bootstrap -LinuxArm64
.\transport\build.ps1 -Offline
No PATH/registry changes outside this process. The Linux build uses the
unmodified upstream source. The Windows build uses a patched git archive.
#>
param(
    [switch] $Bootstrap,
    [switch] $LinuxArm64,
    [switch] $Offline,
    [switch] $NoInstall,
    [switch] $RustMirror
)
$ErrorActionPreference = 'Stop'
if ($Bootstrap -and $Offline) { throw 'Use either -Bootstrap or -Offline.' }
if (![Environment]::Is64BitProcess) { throw 'Please run x64 PowerShell.' }
$root = Split-Path -Parent $PSScriptRoot
$tools = Join-Path $root 'upstream\rust-tools'
$repo = Join-Path $root 'upstream\FlashCUA'
$revision = '963db43d376a270ca5e14d1bdd87da684d288d15'
$saved = @{}
function Set-BuildEnv($Name, $Value) {
    if (!$saved.ContainsKey($Name)) {
        $saved[$Name] = [Environment]::GetEnvironmentVariable($Name)
    }
    [Environment]::SetEnvironmentVariable($Name, $Value)
}
function Invoke-CheckedBuild($Tool, [string[]] $Arguments) {
    & $Tool @Arguments
    if ($LASTEXITCODE -ne 0) { throw "$Tool failed ($LASTEXITCODE)" }
}
Push-Location -LiteralPath $root
try {
    Set-BuildEnv PATH $env:Path
    if (Test-Path -LiteralPath "$HOME\.codex\windows-tools\Use-CodexWindows.ps1") { & "$HOME\.codex\windows-tools\Use-CodexWindows.ps1" }
    if ((git.exe -C $repo rev-parse HEAD) -ne $revision) {
        throw 'Run setup.ps1 to obtain the pinned FlashCUA checkout first.'
    }
    $src = 'upstream/rust-tools/win-src'
    New-Item -ItemType Directory -Path $src -Force | Out-Null
    Set-BuildEnv CARGO_HOME "$tools\cargo"
    Set-BuildEnv RUSTUP_HOME "$tools\rustup"
    Set-BuildEnv SKYDIVE_ZIG "$tools\zig\ziglang\zig.exe"
    Set-BuildEnv ZIG_GLOBAL_CACHE_DIR "$tools\zig-cache"
    Set-BuildEnv PATH "$tools;$env:CARGO_HOME\bin;$env:PATH"
    if ($RustMirror) {
        Set-BuildEnv RUSTUP_DIST_SERVER 'https://rsproxy.cn'
        Set-BuildEnv RUSTUP_UPDATE_ROOT 'https://rsproxy.cn/rustup'
    }
    if ($Bootstrap) {
        if (!(Test-Path "$env:CARGO_HOME\bin\rustup.exe")) {
            $dist = if ($RustMirror) { 'https://rsproxy.cn' } else { 'https://static.rust-lang.org' }
            $url = "$dist/rustup/archive/1.29.4/x86_64-pc-windows-gnu/rustup-init.exe"
            $init = "$tools\rustup-init.exe"
            Invoke-CheckedBuild curl.exe @('-fLsS','--retry','2','--max-time','300','-o',$init,$url)
            if ((Get-FileHash $init).Hash -ne '3363F8D4543CB7FC4FCCD01ACFD3CAB48D17D6C2243E4FD8E8CC82DB71AD5DEF') {
                throw 'Rustup checksum mismatch'
            }
            Invoke-CheckedBuild $init @('-y','--no-modify-path','--profile','minimal',
                                         '--default-host','x86_64-pc-windows-gnu','--default-toolchain','1.101.0')
        }
        if (!(Test-Path $env:SKYDIVE_ZIG)) {
            Invoke-CheckedBuild uv.exe @('pip','install','--python','.venv\Scripts\python.exe',
                                        '--target',"$tools\zig",'--require-hashes','-r','transport/zig.lock')
        }
        if ($LinuxArm64) { Invoke-CheckedBuild rustup.exe @('target','add','aarch64-unknown-linux-gnu') }
    }
    if (!(Test-Path "$env:CARGO_HOME\bin\rustc.exe") -or !(Test-Path $env:SKYDIVE_ZIG)) {
        throw 'Run .\transport\build.ps1 -Bootstrap first.'
    }
    Invoke-CheckedBuild rustc.exe @('--version')
    Invoke-CheckedBuild $env:SKYDIVE_ZIG @('version')
    Invoke-CheckedBuild rustc.exe @('--edition=2021','transport/zig.rs','-o',"$tools\dlltool.exe")
    foreach ($name in 'arm64-cc','arm64-ar','win64-cc','win64-ar') {
        Copy-Item -LiteralPath "$tools\dlltool.exe" -Destination "$tools\$name.exe" -Force
    }
    Set-BuildEnv CC_x86_64_pc_windows_gnu "$tools\win64-cc.exe"
    Set-BuildEnv AR_x86_64_pc_windows_gnu "$tools\win64-ar.exe"
    Set-BuildEnv CC_aarch64_unknown_linux_gnu "$tools\arm64-cc.exe"
    Set-BuildEnv AR_aarch64_unknown_linux_gnu "$tools\arm64-ar.exe"
    Set-BuildEnv CARGO_TARGET_AARCH64_UNKNOWN_LINUX_GNU_LINKER "$tools\arm64-cc.exe"

    Invoke-CheckedBuild git.exe @('-C',$repo,'-c','core.autocrlf=false','archive','--format=tar','-o',"$tools\vanilla.tar",'HEAD:live/net')
    Invoke-CheckedBuild tar.exe @('-C',$src,'-xf',"$tools\vanilla.tar")
    Invoke-CheckedBuild git.exe @('apply','--no-index',"--directory=$src",'--whitespace=nowarn','transport/windows.patch')
    $flags = @('--locked','--release')
    if ($Offline) { $flags += '--offline' }
    Set-BuildEnv CARGO_TARGET_DIR "$tools\win-target"
    # Rust panic locations can include the developer's absolute Cargo cache path.
    # Use Cargo's encoded flag so workspaces with spaces remain one argument.
    $savedFlags = $env:CARGO_ENCODED_RUSTFLAGS
    $flagsPrefix = if ($savedFlags) { $savedFlags + [char]31 }
                   elseif ($env:RUSTFLAGS) { ($env:RUSTFLAGS.Trim() -replace '\s+', [char]31) + [char]31 }
                   else { '' }
    Set-BuildEnv CARGO_ENCODED_RUSTFLAGS "${flagsPrefix}--remap-path-prefix=$tools=toolchain"
    $winFlags = $flags + @('--manifest-path',"$src/Cargo.toml")
    Invoke-CheckedBuild cargo.exe (@('build','--lib') + $winFlags)
    Invoke-CheckedBuild cargo.exe (@('test','--test','loopback') + $winFlags)
    $built = "$tools\win-target\release\livenet.dll"
    $dll = $built
    if (!$NoInstall) {
        $dll = "$repo\live\net\target\release\livenet.dll"
        New-Item -ItemType Directory -Path (Split-Path $dll) -Force | Out-Null
        if (!(Test-Path $dll) -or (Get-FileHash $dll).Hash -ne (Get-FileHash $built).Hash) {
            Copy-Item -LiteralPath $built -Destination $dll -Force
        }
    }
    Get-FileHash $dll
    if ($LinuxArm64) {
        Set-BuildEnv CARGO_TARGET_DIR "$tools\linux-target"
        Invoke-CheckedBuild cargo.exe (@('build','--lib','--target','aarch64-unknown-linux-gnu',
            '--manifest-path',"$repo\live\net\Cargo.toml") + $flags)
        Get-FileHash "$tools\linux-target\aarch64-unknown-linux-gnu\release\liblivenet.so"
    }
} finally {
    foreach ($name in $saved.Keys) { [Environment]::SetEnvironmentVariable($name, $saved[$name]) }
    Pop-Location
}
