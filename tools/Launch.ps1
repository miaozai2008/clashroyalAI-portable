param([ValidateSet('play','observe','stop','check','device')][string]$Mode = 'play',
      [switch]$Once, [string]$Config = '')
$ErrorActionPreference = 'Stop'
$root = Split-Path $PSScriptRoot -Parent
if (-not $Config) { $Config = Join-Path $root 'config.json' }
$settings = Get-Content -LiteralPath $Config -Raw -Encoding UTF8 | ConvertFrom-Json
$python = [Environment]::ExpandEnvironmentVariables($settings.paths.python)
if (-not [IO.Path]::IsPathRooted($python)) { $python = Join-Path $root $python }
if (-not (Test-Path -LiteralPath $python)) { throw 'Python environment missing. Run Setup.cmd first.' }
$runArgs = @('--config', $Config)
switch ($Mode) {
    'play' { $runArgs += '--play' }
    'observe' { $runArgs += '--observe' }
    'stop' { $runArgs += '--stop' }
    'check' { $runArgs += '--check' }
    'device' { $runArgs += '--check-device' }
}
if ($Once) { $runArgs += '--once' }
& $python -X utf8 (Join-Path $root 'run.py') @runArgs
exit $LASTEXITCODE
