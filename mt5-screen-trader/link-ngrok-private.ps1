# Run in the owner's private terminal. Store only a current-user DPAPI ciphertext.
[CmdletBinding()]
param()
$ErrorActionPreference = 'Stop'
$Host.UI.RawUI.WindowTitle = 'MT5 Screen Trader - private ngrok setup'
Write-Host 'Paste only your ngrok authtoken from the dashboard, then press Enter. Close this window to cancel.'
$secret = Read-Host 'ngrok authtoken' -AsSecureString
try {
    if (!$secret.Length) { throw 'Empty token. Nothing was changed.' }
    $runtime = Join-Path $env:LOCALAPPDATA 'MT5ScreenTrader'
    [void][IO.Directory]::CreateDirectory($runtime)
    $target = Join-Path $runtime 'ngrok-token.dpapi'
    $temp = Join-Path $runtime ([IO.Path]::GetRandomFileName())
    try {
        [IO.File]::WriteAllText($temp, (ConvertFrom-SecureString $secret))
        if ([IO.File]::Exists($target)) { [IO.File]::Replace($temp, $target, [NullString]::Value) }
        else { [IO.File]::Move($temp, $target) }
    } finally {
        if ([IO.File]::Exists($temp)) { [IO.File]::Delete($temp) }
    }
} finally { $secret.Dispose() }
Write-Host 'Saved for this Windows user. Return to your installation agent.'
