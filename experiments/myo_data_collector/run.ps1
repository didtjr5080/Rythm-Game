param(
    [string]$Port = '',
    [ValidateSet('oymotion', 'hardware', 'synthetic', 'replay')][string]$Mode = 'oymotion',
    [string]$ReplayZip = '',
    [switch]$Help
)

$ErrorActionPreference = 'Stop'
$repo = Resolve-Path (Join-Path $PSScriptRoot '../..')
$runtime = Join-Path $PSScriptRoot 'local/venv/Scripts/python.exe'
if (-not (Test-Path -LiteralPath $runtime)) {
    throw 'Create the collector virtual environment and install requirements first. See README.md.'
}
$arguments = @('-m', 'experiments.myo_data_collector', '--mode', $Mode)
if ($Help) { $arguments += '--help' }
if ($Port) { $arguments += @('--port', $Port) }
if ($ReplayZip) { $arguments += @('--replay-zip', (Resolve-Path -LiteralPath $ReplayZip).Path) }
Push-Location $repo
try {
    & $runtime @arguments
    exit $LASTEXITCODE
} finally {
    Pop-Location
}
