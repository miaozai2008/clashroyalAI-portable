param([ValidateSet('x86_64','arm64-v8a')][string]$TargetAbi = 'x86_64', [string]$Config = '',
      [string]$OutputDirectory = '')
$ErrorActionPreference = 'Stop'
# A parent shell can pass a module path for a different PowerShell edition.
if (-not (Get-Command Get-FileHash -ErrorAction SilentlyContinue)) {
    Import-Module (Join-Path $PSHOME 'Modules/Microsoft.PowerShell.Utility/Microsoft.PowerShell.Utility.psd1') -ErrorAction Stop
}
$root = Split-Path $PSScriptRoot -Parent
if (-not $Config) { $Config = Join-Path $root 'config.json' }
$settings = Get-Content -LiteralPath $Config -Raw -Encoding UTF8 | ConvertFrom-Json
$ndk = [Environment]::ExpandEnvironmentVariables($settings.build.ndk)
if (-not $ndk) { throw 'Set build.ndk in config.json to the extracted Android NDK r27d directory' }
if (-not [IO.Path]::IsPathRooted($ndk)) { $ndk = Join-Path $root $ndk }
$triple = 'x86_64-linux-android31'
if ($TargetAbi -eq 'arm64-v8a') { $triple = 'aarch64-linux-android31' }
$clang = Join-Path $ndk "toolchains/llvm/prebuilt/windows-x86_64/bin/$triple-clang.cmd"
if (-not (Test-Path -LiteralPath $clang)) { throw "Compiler missing: $clang" }
if (-not $OutputDirectory) { $OutputDirectory = Join-Path $root "build/reader-$TargetAbi" }
$output = [IO.Path]::GetFullPath($OutputDirectory)
New-Item -ItemType Directory -Force $output | Out-Null
$binary = Join-Path $output 'cr-state-reader'
& (Join-Path $root $settings.paths.python) (Join-Path $root 'tools/generate_hero_registry.py') --check
if ($LASTEXITCODE -ne 0) { throw 'Hero registry check failed' }
& $clang -std=c11 -D_DEFAULT_SOURCE -O2 -Wall -Wextra -Werror -fPIE -pie (Join-Path $root 'reader/tower_reader.c') -o $binary
if ($LASTEXITCODE -ne 0) { throw 'Reader compilation failed' }
$profile = Get-Content -LiteralPath (Join-Path $root 'profiles/nulls-16.635.1.json') -Raw | ConvertFrom-Json
$report = [ordered]@{
    schema = 'firstlight-tower-reader-build/1'
    source_sha256 = (Get-FileHash -Algorithm SHA256 (Join-Path $root 'reader/tower_reader.c')).Hash.ToLowerInvariant()
    fast_state_include_sha256 = (Get-FileHash -Algorithm SHA256 (Join-Path $root 'reader/fast_state.inc')).Hash.ToLowerInvariant()
    public_motion_include_sha256 = (Get-FileHash -Algorithm SHA256 (Join-Path $root 'reader/public_motion.inc')).Hash.ToLowerInvariant()
    clashmaster_public_include_sha256 = (Get-FileHash -Algorithm SHA256 (Join-Path $root 'reader/clashmaster_public.inc')).Hash.ToLowerInvariant()
    clashmaster_evolution_include_sha256 = (Get-FileHash -Algorithm SHA256 (Join-Path $root 'reader/clashmaster_evolution.inc')).Hash.ToLowerInvariant()
    clashmaster_result_include_sha256 = (Get-FileHash -Algorithm SHA256 (Join-Path $root 'reader/clashmaster_result.inc')).Hash.ToLowerInvariant()
    evolution_schema = 'firstlight-evolution/1'
    hero_loadout_schema = 'firstlight-hero-loadout/1'
    terminal_schema = 'firstlight-terminal/1'
    hero_registry_include_sha256 = (Get-FileHash -Algorithm SHA256 (Join-Path $root 'reader/hero_registry.h')).Hash.ToLowerInvariant()
    hero_membership_include_sha256 = (Get-FileHash -Algorithm SHA256 (Join-Path $root 'reader/hero_membership.inc')).Hash.ToLowerInvariant()
    binary_sha256 = (Get-FileHash -Algorithm SHA256 $binary).Hash.ToLowerInvariant()
    abi = $triple
    target_libg_sha256 = $profile.engine_sha256
    target_build_id = '179ac4bd38c205bc5041d372a79f1c2f929b1c30'
    runtime_validated = $false
}
$report | ConvertTo-Json | Set-Content -LiteralPath (Join-Path $output 'manifest.json') -Encoding UTF8
Write-Host "Built $binary. This does not replace the shipped validated reader. ARM64 still requires runtime validation."
