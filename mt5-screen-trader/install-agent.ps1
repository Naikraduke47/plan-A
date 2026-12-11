# Entry points for a local installation agent, run from the checked-out project.
[CmdletBinding()]
param([ValidateSet('Prepare','Signup','LinkNgrok','Receive','Status','DesktopControls','EnableStartup','DisableStartup')][string]$Step = 'Prepare')

$ErrorActionPreference = 'Stop'
if ($env:OS -ne 'Windows_NT' -or [Runtime.InteropServices.RuntimeInformation]::OSArchitecture -ne 'X64') {
    throw 'Use Windows PowerShell on the x64 Windows machine that will run MT5.'
}
$runtime = Join-Path $env:LOCALAPPDATA 'MT5ScreenTrader'
$windowsPowerShell = Join-Path $env:SystemRoot 'System32\WindowsPowerShell\v1.0\powershell.exe'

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

function Start-RecordOnlyReceiver {
    & (Join-Path $PSScriptRoot 'start-receiver.ps1') -RecordOnly
    $health = Invoke-RestMethod 'http://127.0.0.1:8765/healthz' -TimeoutSec 5
    if ($health.service -ne 'mt5-demo-receiver' -or $health.mode -ne 'record-only' -or $health.planb_text -ne 'observe') {
        throw 'Receiver did not pass the installation checks.'
    }
    Write-Output 'Receiver and HTTPS tunnel ready. Match a new TradingView TEST with the local journal.'
}

function Get-ReceiverTaskName {
    $identity = [Security.Principal.WindowsIdentity]::GetCurrent()
    "MT5 Screen Trader Receiver ($($identity.User.Value))"
}

function Get-ReceiverTaskArguments {
    '-NoProfile -NonInteractive -WindowStyle Hidden -File "{0}" -Step Receive' -f $PSCommandPath
}

function Get-InstallationStatus {
    $python = Join-Path $runtime 'venv\Scripts\python.exe'
    $installed = Test-Path -LiteralPath $python -PathType Leaf
    $taskName = Get-ReceiverTaskName
    $tasks = @(Get-ScheduledTask -TaskPath '\')
    $task = $tasks | Where-Object TaskName -EQ $taskName
    $checkName = 'MT5 Screen Trader PlanB Check ({0})' -f [Security.Principal.WindowsIdentity]::GetCurrent().User.Value
    $checkTask = $tasks | Where-Object TaskName -EQ $checkName
    $checkStartup = if (!$checkTask) { 'not-configured' } elseif ($checkTask.State -eq 'Disabled') { 'disabled' } else { 'enabled' }
    $taskInfo = $null
    $startup = 'not-configured'
    if ($task) {
        $taskInfo = $task | Get-ScheduledTaskInfo
        if ($task.State -eq 'Disabled') {
            $startup = 'disabled'
        } elseif (@($task.Actions).Count -ne 1 -or $task.Actions[0].Execute -ne $windowsPowerShell -or
            $task.Actions[0].Arguments -ne (Get-ReceiverTaskArguments)) {
            $startup = 'source-mismatch'
        } else {
            $identity = [Security.Principal.WindowsIdentity]::GetCurrent()
            $triggers = @($task.Triggers | Where-Object {
                $_.CimClass.CimClassName -eq 'MSFT_TaskLogonTrigger' -and $_.Enabled -and
                    $_.UserId -in @($identity.Name, $identity.User.Value)
            })
            $startup = if ($triggers.Count -eq 1) { 'enabled' } else { 'trigger-mismatch' }
        }
    }

    $mode = 'offline'
    $tunnel = 'not-checked'
    try {
        $health = Invoke-RestMethod 'http://127.0.0.1:8765/healthz' -TimeoutSec 3 -MaximumRedirection 0
        if ($health.service -eq 'mt5-demo-receiver' -and $health.result -eq 'online' -and
            $health.mode -in @('record-only','preview','demo','live')) {
            $mode = $health.mode
        } else {
            $mode = 'unexpected-response'
        }
    } catch {
        # A stopped receiver is an expected status, especially before first setup.
    }
    if ($mode -in @('record-only','demo','live') -and $installed) {
        $tunnel = & $python -B (Join-Path $PSScriptRoot 'receiver.py') check-tunnel --mode $mode
        if ($LASTEXITCODE -ne 0) { $tunnel = 'unavailable' }
    }
    $sessionPath = Join-Path $runtime 'receiver\desktop-session.txt'
    $desktopState = 'stopped'
    $desktopDetails = $null
    if ($installed -and (Test-Path -LiteralPath $sessionPath -PathType Leaf)) {
        $session = [IO.File]::ReadAllText($sessionPath).Trim()
        $desktopState = 'unknown'
        if ($session -match '^[0-9a-f]{32}$') {
            $result = & $python -B (Join-Path $PSScriptRoot 'mt5_worker.py') desktop-status --session $session
            if ($LASTEXITCODE -eq 0) {
                $desktopDetails = $result | ConvertFrom-Json
                $desktopState = $desktopDetails.state
            }
        }
    }

    [pscustomobject]@{
        PythonEnvironment = $installed
        Startup = $startup
        CheckStartup = $checkStartup
        DesktopBotState = $desktopState
        PreventingIdleSleep = ($desktopState -in @('running','clock-paused') -and $desktopDetails.idle_sleep_request -eq $true)
        ClockOffsetSeconds = $desktopDetails.clock_offset_s
        LastClockFault = $desktopDetails.last_clock_fault
        WorkerReason = $desktopDetails.reason
        LastStartupRun = $taskInfo.LastRunTime
        LastStartupResult = $taskInfo.LastTaskResult
        ReceiverMode = $mode
        HttpsTunnel = $tunnel
    }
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
        $prompt = Join-Path $PSScriptRoot 'link-ngrok-private.ps1'
        Write-Output 'Waiting for the account owner in the private ngrok setup window.'
        $inputWindow = Start-Process -FilePath $windowsPowerShell -ArgumentList ('-NoProfile -File "{0}"' -f $prompt) -Wait -PassThru
        if ($inputWindow.ExitCode -ne 0 -or !(Test-Path -LiteralPath (Join-Path $runtime 'ngrok-token.dpapi') -PathType Leaf)) {
            throw 'Account linking did not finish. Return to LinkNgrok when the owner is ready.'
        }
        Write-Output 'Token saved. Continue with Receive to verify the ngrok connection.'
    }
    'Receive' {
        Start-RecordOnlyReceiver
    }
    'Status' {
        Get-InstallationStatus
    }
    'DesktopControls' {
        & (Join-Path $PSScriptRoot 'bot-control.ps1') -Action Install -Quiet
    }
    'EnableStartup' {
        throw 'This version uses desktop buttons. Run -Step DesktopControls after setup and testing.'
    }
    'DisableStartup' {
        & (Join-Path $PSScriptRoot 'bot-control.ps1') -Action DisableStartup -Quiet
    }
}
