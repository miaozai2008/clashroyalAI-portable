param([Parameter(Mandatory=$true)][string]$Destination)
$ErrorActionPreference = 'Stop'
# A parent shell can pass a module path for a different PowerShell edition.
if (-not (Get-Command Get-FileHash -ErrorAction SilentlyContinue)) {
    Import-Module (Join-Path $PSHOME 'Modules/Microsoft.PowerShell.Utility/Microsoft.PowerShell.Utility.psd1') -ErrorAction Stop
}
$root = Split-Path $PSScriptRoot -Parent
$target = [IO.Path]::GetFullPath($Destination)
if (Test-Path -LiteralPath $target) { throw 'Destination must be a new directory' }
if ($target.StartsWith($root + [IO.Path]::DirectorySeparatorChar, [StringComparison]::OrdinalIgnoreCase) -or $target -eq $root) {
    throw 'Export outside the source bundle'
}
$manifestPath = Join-Path $root 'bundle-manifest.json'
$manifest = Get-Content -LiteralPath $manifestPath -Raw -Encoding UTF8 | ConvertFrom-Json
foreach ($entry in $manifest.files.PSObject.Properties) {
    $source = [IO.Path]::GetFullPath((Join-Path $root $entry.Name))
    if (-not $source.StartsWith($root + [IO.Path]::DirectorySeparatorChar, [StringComparison]::OrdinalIgnoreCase)) { throw 'Invalid manifest path' }
    if ((Get-FileHash -LiteralPath $source -Algorithm SHA256).Hash.ToLowerInvariant() -ne $entry.Value) { throw "Hash mismatch: $($entry.Name)" }
    $output = Join-Path $target $entry.Name
    New-Item -ItemType Directory -Force (Split-Path $output -Parent) | Out-Null
    Copy-Item -LiteralPath $source -Destination $output
}
Copy-Item -LiteralPath $manifestPath -Destination (Join-Path $target 'bundle-manifest.json')
Copy-Item -LiteralPath (Join-Path $root 'config.example.json') -Destination (Join-Path $target 'config.json')
Write-Host "Exported $target without .venv, logs, caches, account data or signing keys. Edit config.json on the destination."
