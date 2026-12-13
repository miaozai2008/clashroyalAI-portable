param([string]$Config = '')
$ErrorActionPreference = 'Stop'
# A parent shell can pass a module path for a different PowerShell edition.
if (-not (Get-Command Get-FileHash -ErrorAction SilentlyContinue)) {
    Import-Module (Join-Path $PSHOME 'Modules/Microsoft.PowerShell.Utility/Microsoft.PowerShell.Utility.psd1') -ErrorAction Stop
}
$root = Split-Path $PSScriptRoot -Parent
if (-not $Config) { $Config = Join-Path $root 'config.json' }
$settings = Get-Content -LiteralPath $Config -Raw -Encoding UTF8 | ConvertFrom-Json
$profile = Get-Content -LiteralPath (Join-Path $root 'profiles/nulls-16.635.1.json') -Raw | ConvertFrom-Json
$adb = [Environment]::ExpandEnvironmentVariables($settings.paths.adb)
if (-not [IO.Path]::IsPathRooted($adb)) { $adb = Join-Path $root $adb }
$apk = Join-Path $root $profile.prepared_apk
if ((Get-FileHash -Algorithm SHA256 -LiteralPath $apk).Hash.ToLowerInvariant() -ne $profile.prepared_apk_sha256) {
    throw 'Prepared APK hash mismatch'
}
$serial = $settings.device.serial
if (!$serial -or $serial -notmatch '^[A-Za-z0-9_.:-]+$') {throw 'Invalid configured serial'}
$target = @('-P',[string]$settings.device.adb_server_port,'-s',$serial)
if ($serial.Contains(':')) {
    & $adb @target connect $serial
    if ($LASTEXITCODE) {throw 'ADB connection failed'}
}
$store = & $adb @target shell pm list packages com.android.vending
if ($LASTEXITCODE -ne 0 -or $store -match 'package:') {throw 'This build requires a device without Play Store'}
Write-Host "Target $serial | $apk | replace only"
& $adb @target install -r $apk
if ($LASTEXITCODE) {throw 'Install failed; no uninstall or reset was attempted'}
Write-Host 'Open the game manually and stay in the lobby.'
