param([Parameter(Mandatory)][ValidateSet('validate','one','skill','play','offline','diagnose')][string]$Mode)
$ErrorActionPreference = 'Stop'
$root = Split-Path $PSScriptRoot -Parent
$env:CLASHROYAL_AI_CONFIG = Join-Path $root 'config.json'
$settings = Get-Content -LiteralPath $env:CLASHROYAL_AI_CONFIG -Raw -Encoding UTF8 | ConvertFrom-Json
$python = [Environment]::ExpandEnvironmentVariables($settings.paths.python)
if (-not [IO.Path]::IsPathRooted($python)) { $python = Join-Path $root $python }
$arguments = @('-B','-I','-u','-X','utf8',(Join-Path $PSScriptRoot 'training.py'))
switch ($Mode) {
    'diagnose' { $arguments[-1] = Join-Path $PSScriptRoot 'Diagnose.py' }
    'offline' { $arguments += '--check' }
    'one' { $arguments += '--send-one' }
    'skill' { $arguments += '--skill-one' }
    'play' { $arguments += '--play' }
}
& $python @arguments
exit $LASTEXITCODE
