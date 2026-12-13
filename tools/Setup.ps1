param([string]$Python = 'py', [switch]$Dev, [string]$Wheelhouse = '')
$ErrorActionPreference = 'Stop'
$root = Split-Path $PSScriptRoot -Parent
$venv = Join-Path $root '.venv'
if ($Python -eq 'py' -and -not (Get-Command py -ErrorAction SilentlyContinue)) {
    $candidates = @((Join-Path $venv 'Scripts/python.exe'),
        (Join-Path $env:LOCALAPPDATA 'Programs/FirstLight-Python312/python.exe'))
    foreach ($candidate in $candidates) {
        if (Test-Path -LiteralPath $candidate) { $Python = $candidate; break }
    }
}
if ($Python -eq 'py') { $versionArgs = @('-3.12') } else { $versionArgs = @() }
& $Python @versionArgs -c "import sys,struct; assert sys.version_info[:2]==(3,12) and struct.calcsize('P')==8, 'Use 64-bit Python 3.12'"
if ($LASTEXITCODE -ne 0) { throw 'Install 64-bit Python 3.12 or pass -Python C:/Python312/python.exe' }
if (-not (Test-Path -LiteralPath (Join-Path $venv 'Scripts/python.exe'))) {
    & $Python @versionArgs -m venv $venv
    if ($LASTEXITCODE -ne 0) { throw 'Failed to create .venv' }
}
$runtime = Join-Path $venv 'Scripts/python.exe'
$requirements = Join-Path $root 'requirements.txt'
if ($Dev) { $requirements = Join-Path $root 'requirements-dev.txt' }
$pipArgs = @()
if ($Wheelhouse) { $pipArgs = @('--no-index', '--find-links', $Wheelhouse) }
& $runtime -m pip install @pipArgs -r $requirements
if ($LASTEXITCODE -ne 0) { throw 'Dependency installation failed; check network/proxy or use -Wheelhouse' }
if (-not (Test-Path -LiteralPath (Join-Path $root 'config.json'))) {
    Copy-Item -LiteralPath (Join-Path $root 'config.example.json') -Destination (Join-Path $root 'config.json')
}
& $runtime -X utf8 (Join-Path $root 'run.py') --check
if ($LASTEXITCODE -ne 0) { throw 'Offline check failed' }
Write-Host 'Setup complete. Edit config.json, open the prepared game, then run Check-Device.cmd.'
