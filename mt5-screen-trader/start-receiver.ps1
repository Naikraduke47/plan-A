# Start or reconnect the receiver and its HTTPS tunnel.
[CmdletBinding()]
param([switch]$RecordOnly, [switch]$ExistingWebhook)
$ErrorActionPreference = 'Stop'
$runtime = Join-Path $env:LOCALAPPDATA 'MT5ScreenTrader'
$python = Join-Path $runtime 'venv\Scripts\python.exe'
$stateDir = Join-Path $runtime 'receiver'
if (!(Test-Path -LiteralPath $python)) { throw 'Missing local MT5ScreenTrader Python environment. See README.' }
[IO.Directory]::CreateDirectory($stateDir) | Out-Null
$cliDomainFile = Join-Path $runtime 'ngrok-cli-domain.txt'
$cliDomain = if (Test-Path -LiteralPath $cliDomainFile -PathType Leaf) {
    $hostname = [IO.File]::ReadAllText($cliDomainFile).Trim()
    if ([Uri]::CheckHostName($hostname) -ne [UriHostNameType]::Dns) { throw 'Invalid ngrok CLI domain.' }
    $hostname
}

# Enumerate listeners only. Closed connections can remain in TIME_WAIT for minutes.
function Test-ListeningPort([int]$Port) {
    $tcp = [Net.NetworkInformation.IPGlobalProperties]::GetIPGlobalProperties()
    foreach ($endpoint in $tcp.GetActiveTcpListeners()) {
        if ($endpoint.Port -eq $Port) { return $true }
    }
    return $false
}

function Get-ReceiverHealth {
    if (!(Test-ListeningPort 8765)) { return $null }
    try { Invoke-RestMethod 'http://127.0.0.1:8765/healthz' -TimeoutSec 2 } catch { $null }
}
function Get-AgentInfo {
    if (!(Test-ListeningPort 4040)) { return $null }
    try { Invoke-RestMethod 'http://127.0.0.1:4040/api/tunnels' -TimeoutSec 2 } catch { $null }
}
function Find-ReceiverTunnel($info) {
    $info.tunnels | Where-Object {
        $_.proto -eq 'https' -and $_.config.addr -in @('http://127.0.0.1:8765','127.0.0.1:8765') -and
            (!$cliDomain -or $_.public_url -eq "https://$cliDomain")
    }
}

$health = Get-ReceiverHealth
if (!$health -and !(Test-ListeningPort 8765)) {
    $arguments = '-B "{0}" serve' -f (Join-Path $PSScriptRoot 'receiver.py')
    Start-Process -FilePath $python -ArgumentList $arguments -WorkingDirectory $PSScriptRoot -WindowStyle Hidden
    $timer = [Diagnostics.Stopwatch]::StartNew()
    while (!$health -and $timer.ElapsedMilliseconds -lt 4500) {
        Start-Sleep -Milliseconds 100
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
    if ($info -or (Test-ListeningPort 4040)) {
        throw 'Another ngrok agent owns port 4040. It has been left running.'
    }
    $launch = [Diagnostics.ProcessStartInfo]::new()
    $launch.FileName = (Get-Command ngrok.exe -ErrorAction Stop).Source
    $launch.Arguments = 'http http://127.0.0.1:8765 --inspect=false'
    $launch.UseShellExecute = $false
    $launch.CreateNoWindow = $true
    $savedToken = Join-Path $runtime 'ngrok-token.dpapi'
    if ($cliDomain) {
        $launch.Arguments += " --url=https://$cliDomain"
    } elseif (Test-Path -LiteralPath $savedToken -PathType Leaf) {
        # Keep the dedicated agent independent of other ngrok configurations on this PC.
        $agentConfig = Join-Path $PSScriptRoot 'ngrok-record-only.yml'
        $launch.Arguments += ' --config "{0}"' -f $agentConfig
        $secret = ConvertTo-SecureString ([IO.File]::ReadAllText($savedToken))
        try {
            $launch.EnvironmentVariables['NGROK_AUTHTOKEN'] = [Net.NetworkCredential]::new('', $secret).Password
        } finally { $secret.Dispose() }
    }
    try { $agent = [Diagnostics.Process]::Start($launch) }
    finally { $launch.EnvironmentVariables.Remove('NGROK_AUTHTOKEN') }
    if (!$agent.HasExited) {
        $agentFile = Join-Path $stateDir 'owned-ngrok.json'
        [IO.File]::WriteAllText($agentFile, (@{ id=$agent.Id; started=$agent.StartTime.ToUniversalTime().Ticks.ToString() } | ConvertTo-Json))
    }
    $timer = [Diagnostics.Stopwatch]::StartNew()
    while (!$agent.HasExited -and $timer.ElapsedMilliseconds -lt 14000) {
        Start-Sleep -Milliseconds 150
        $info = Get-AgentInfo
        if ((Find-ReceiverTunnel $info) -or $agent.HasExited) { break }
    }
}
if (!(Find-ReceiverTunnel $info)) { throw 'ngrok did not publish the receiver.' }
if ($ExistingWebhook) {
    $tunnel = & $python -B (Join-Path $PSScriptRoot 'receiver.py') check-tunnel
    if ($LASTEXITCODE -ne 0 -or $tunnel -ne 'ready') {
        throw 'The HTTPS tunnel does not match the saved TradingView webhook or failed its health check.'
    }
    return
}
$urlArguments = @('url')
if ($RecordOnly) { $urlArguments += '--verify-https' }
& $python -B (Join-Path $PSScriptRoot 'receiver.py') @urlArguments
if ($LASTEXITCODE -ne 0) { throw 'Cannot prepare the webhook URL. Check the receiver and ngrok before reconnecting.' }

