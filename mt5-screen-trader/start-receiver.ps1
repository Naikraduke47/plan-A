# Start or reconnect the receiver and its HTTPS tunnel.
[CmdletBinding()]
param([switch]$RecordOnly)
$ErrorActionPreference = 'Stop'
$runtime = Join-Path $env:LOCALAPPDATA 'MT5ScreenTrader'
$python = Join-Path $runtime 'venv\Scripts\python.exe'
$stateDir = Join-Path $runtime 'receiver'
if (!(Test-Path -LiteralPath $python)) { throw 'Missing local MT5ScreenTrader Python environment. See README.' }
$ng = (Get-Command ngrok.exe -ErrorAction Stop).Source
[IO.Directory]::CreateDirectory($stateDir) | Out-Null

function Get-ReceiverHealth {
    try { Invoke-RestMethod 'http://127.0.0.1:8765/healthz' -TimeoutSec 2 } catch { $null }
}
function Get-AgentInfo {
    try { Invoke-RestMethod 'http://127.0.0.1:4040/api/tunnels' -TimeoutSec 2 } catch { $null }
}
function Find-ReceiverTunnel($info) {
    $info.tunnels | Where-Object {
        $_.proto -eq 'https' -and $_.config.addr -in @('http://127.0.0.1:8765','127.0.0.1:8765')
    }
}

$health = Get-ReceiverHealth
if (!$health -and !(Get-NetTCPConnection -State Listen -LocalPort 8765 -ErrorAction SilentlyContinue)) {
    Start-Process -FilePath $python -ArgumentList @('-B','receiver.py','serve') -WorkingDirectory $PSScriptRoot -WindowStyle Hidden
    for ($i=0; $i -lt 15 -and !$health; $i++) {
        Start-Sleep -Milliseconds 300
        $health = Get-ReceiverHealth
    }
}
if ($health.service -ne 'mt5-demo-receiver' -or $health.mode -notin @('record-only','preview','demo')) {
    throw 'The receiver is unavailable on port 8765.'
}
if ($RecordOnly -and ($health.result -ne 'online' -or $health.mode -ne 'record-only' -or $health.planb_text -ne 'observe')) {
    throw 'Installation requires a record-only receiver. Check the existing worker before connecting.'
}
$info = Get-AgentInfo
if (!(Find-ReceiverTunnel $info)) {
    if ($info -or (Get-NetTCPConnection -State Listen -LocalPort 4040 -ErrorAction SilentlyContinue)) {
        throw 'Another ngrok agent owns port 4040. It has been left running.'
    }
    $launch = [Diagnostics.ProcessStartInfo]::new()
    $launch.FileName = $ng
    $launch.Arguments = 'http http://127.0.0.1:8765 --inspect=false'
    $launch.UseShellExecute = $false
    $launch.CreateNoWindow = $true
    $savedToken = Join-Path $runtime 'ngrok-token.dpapi'
    if (Test-Path -LiteralPath $savedToken -PathType Leaf) {
        $secret = ConvertTo-SecureString ([IO.File]::ReadAllText($savedToken))
        try {
            $launch.EnvironmentVariables['NGROK_AUTHTOKEN'] = [Net.NetworkCredential]::new('', $secret).Password
        } finally { $secret.Dispose() }
    }
    try { $agent = [Diagnostics.Process]::Start($launch) }
    finally { $launch.EnvironmentVariables.Remove('NGROK_AUTHTOKEN') }
    for ($i=0; $i -lt 40; $i++) {
        Start-Sleep -Milliseconds 350
        $info = Get-AgentInfo
        if ((Find-ReceiverTunnel $info) -or $agent.HasExited) { break }
    }
}
if (!(Find-ReceiverTunnel $info)) { throw 'ngrok did not publish the receiver.' }
$urlArguments = @('url')
if ($RecordOnly) { $urlArguments += '--verify-https' }
& $python -B (Join-Path $PSScriptRoot 'receiver.py') @urlArguments
if ($LASTEXITCODE -ne 0) { throw 'Cannot prepare the webhook URL. Check the receiver and ngrok before reconnecting.' }

