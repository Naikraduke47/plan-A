# Entry points for a local installation agent, run from the checked-out project.
[CmdletBinding()]
param([ValidateSet('Prepare','Signup','LinkNgrok','Receive')][string]$Step = 'Prepare')

$ErrorActionPreference = 'Stop'
if ($env:OS -ne 'Windows_NT' -or [Runtime.InteropServices.RuntimeInformation]::OSArchitecture -ne 'X64') {
    throw 'Use Windows PowerShell on the x64 Windows machine that will run MT5.'
}
$runtime = Join-Path $env:LOCALAPPDATA 'MT5ScreenTrader'

function Test-ProjectPython {
    $py = Get-Command py.exe -ErrorAction SilentlyContinue
    if (!$py) { return $false }
    $autoInstall = $env:PYTHON_MANAGER_AUTOMATIC_INSTALL
    try {
        $env:PYTHON_MANAGER_AUTOMATIC_INSTALL = 'false'
        $ErrorActionPreference = 'Continue'
        & $py.Source -3.14 -c "import sys,sysconfig; sys.exit(0 if sys.implementation.name=='cpython' and sys.version_info[:2]==(3,14) and sysconfig.get_platform()=='win-amd64' and not sysconfig.get_config_var('Py_GIL_DISABLED') else 1)" *> $null
        return $LASTEXITCODE -eq 0
    } finally { $env:PYTHON_MANAGER_AUTOMATIC_INSTALL = $autoInstall }
}

function Install-Dependency($id, $source) {
    $winget = Get-Command winget.exe -ErrorAction SilentlyContinue
    if (!$winget) { throw 'WinGet is unavailable. Use the publisher download in INSTALL-FROM-LINK.md, then repeat Prepare.' }
    $arch = @()
    if ($source -eq 'winget') { $arch = @('--architecture','x64') }
    & $winget.Source install --id $id --exact --source $source @arch
    if ($LASTEXITCODE) { throw "WinGet could not install $id. Use the publisher instructions, then repeat Prepare." }
    $paths = @($env:Path, [Environment]::GetEnvironmentVariable('Path','User'), [Environment]::GetEnvironmentVariable('Path','Machine'))
    $env:Path = ($paths | Where-Object { $_ }) -join ';'
}

switch ($Step) {
    'Prepare' {
        if (Get-NetTCPConnection -State Listen -LocalPort 8765 -ErrorAction SilentlyContinue) {
            throw 'Port 8765 is in use. Check the existing installation before changing its environment. See INSTALL-FROM-LINK.md.'
        }
        if (!(Test-ProjectPython)) {
            $manager = Get-Command pymanager.exe -ErrorAction SilentlyContinue
            if ($manager) {
                & $manager.Source install 3.14-64
                if ($LASTEXITCODE) { throw 'Python Install Manager could not install CPython 3.14 x64.' }
            } else {
                Install-Dependency 'Python.Python.3.14' 'winget'
            }
            if (!(Test-ProjectPython)) { throw 'Install the standard CPython 3.14 x64 runtime with the py launcher and retry in a fresh Windows PowerShell.' }
        }
        & (Join-Path $PSScriptRoot 'setup-windows.ps1')
        if (!(Get-Command ngrok.exe -ErrorAction SilentlyContinue)) {
            Install-Dependency '9MVS1J51GMK6' 'msstore'
        }
        $ng = Get-Command ngrok.exe -ErrorAction Stop
        & $ng.Source version
        if ($LASTEXITCODE) { throw 'ngrok could not run. Check the Windows installation, then repeat Prepare.' }
        Write-Output 'Packages checked. Continue to MT5 and ngrok onboarding in INSTALL-FROM-LINK.md.'
    }
    'Signup' {
        Start-Process 'https://dashboard.ngrok.com/signup'
        Write-Output 'Waiting for the account owner to finish signup or sign in. Continue with LinkNgrok.'
    }
    'LinkNgrok' {
        if (!(Test-Path -LiteralPath (Join-Path $runtime 'venv\Scripts\python.exe') -PathType Leaf)) { throw 'Run Prepare first.' }
        Start-Process 'https://dashboard.ngrok.com/get-started/your-authtoken'
        $hostExe = Join-Path $env:SystemRoot 'System32\WindowsPowerShell\v1.0\powershell.exe'
        $prompt = Join-Path $PSScriptRoot 'link-ngrok-private.ps1'
        Write-Output 'Waiting for the account owner in the private ngrok setup window.'
        $inputWindow = Start-Process -FilePath $hostExe -ArgumentList ('-NoProfile -File "{0}"' -f $prompt) -Wait -PassThru
        if ($inputWindow.ExitCode -ne 0 -or !(Test-Path -LiteralPath (Join-Path $runtime 'ngrok-token.dpapi') -PathType Leaf)) {
            throw 'Account linking did not finish. Return to LinkNgrok when the owner is ready.'
        }
        Write-Output 'Token saved. Continue with Receive to verify the ngrok connection.'
    }
    'Receive' {
        & (Join-Path $PSScriptRoot 'start-receiver.ps1') -RecordOnly
        $health = Invoke-RestMethod 'http://127.0.0.1:8765/healthz' -TimeoutSec 5
        if ($health.service -ne 'mt5-demo-receiver' -or $health.mode -ne 'record-only' -or $health.planb_text -ne 'observe') {
            throw 'Receiver did not pass the installation checks.'
        }
        Write-Output 'Receiver and HTTPS tunnel ready. Match a new TradingView TEST with the local journal.'
    }
}
