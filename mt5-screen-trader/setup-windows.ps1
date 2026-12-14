# Install the Python environment and run offline tests. Execute from the extracted kit.
[CmdletBinding()]
param()
$ErrorActionPreference = 'Stop'
$runtime = Join-Path $env:LOCALAPPDATA 'MT5ScreenTrader'
$envDir = Join-Path $runtime 'venv'
$python = Join-Path $envDir 'Scripts\python.exe'
$requirements = Join-Path $PSScriptRoot 'requirements-windows.txt'

if (!(Test-Path -LiteralPath $python -PathType Leaf)) {
    $launcher = (Get-Command py.exe -ErrorAction Stop).Source
    & $launcher -3.14 -c "import sys,struct; sys.exit(0 if struct.calcsize('P') == 8 else 1)"
    if ($LASTEXITCODE) { throw 'Install 64-bit CPython 3.14 with the py launcher first.' }
    & $launcher -3.14 -m venv $envDir
    if ($LASTEXITCODE) { throw 'Could not create the Python virtual environment.' }
}
& $python -c "import sys,struct; sys.exit(0 if sys.version_info[:2] == (3,14) and struct.calcsize('P') == 8 else 1)"
if ($LASTEXITCODE) { throw 'This installation kit requires a 64-bit CPython 3.14 environment.' }
$wheels = Join-Path $PSScriptRoot 'wheels'
$packageSource = @()
if (Test-Path -LiteralPath $wheels -PathType Container) {
    $packageSource = @('--no-index', '--find-links', $wheels)
}
& $python -m pip install --disable-pip-version-check --only-binary=:all: @packageSource -r $requirements
if ($LASTEXITCODE) { throw 'Package installation failed. Check Python, network and pip output.' }
& $python -m pip check
if ($LASTEXITCODE) { throw 'Python dependency check failed.' }
Push-Location -LiteralPath $PSScriptRoot
$savedPreference = $ErrorActionPreference
try {
    # unittest writes progress to stderr even on success. In Windows PowerShell
    # 5.1 redirected native stderr can otherwise terminate a logged installation.
    $ErrorActionPreference = 'Continue'
    & $python -B -m unittest discover -v
    if ($LASTEXITCODE) { throw 'Project tests failed.' }
} finally {
    $ErrorActionPreference = $savedPreference
    Pop-Location
}
$targetPath = Join-Path $runtime 'demo-target.json'
if (!(Test-Path -LiteralPath $targetPath)) {
    [IO.File]::Copy((Join-Path $PSScriptRoot 'demo-target.example.json'), $targetPath, $false)
}
Write-Host 'Environment checked. After the owner signs in to one Castle demo, run first_run.py bind-open-demo.'
Write-Host 'Next: follow START-HERE.md. No receiver, tunnel or worker has been started by setup.'
