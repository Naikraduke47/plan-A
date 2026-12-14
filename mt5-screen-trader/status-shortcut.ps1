$ErrorActionPreference = 'Stop'
$desktop = [Environment]::GetFolderPath('DesktopDirectory')
$exe = Join-Path $env:LOCALAPPDATA 'MT5ScreenTrader\venv\Scripts\pythonw.exe'
$path = Join-Path $desktop 'Bot Status.lnk'
if (!(Test-Path -LiteralPath $exe)) { throw 'Run Prepare first' }
$link = (New-Object -ComObject WScript.Shell).CreateShortcut($path)
if ((Test-Path -LiteralPath $path) -and ($link.TargetPath -ne $exe -or $link.Arguments -notlike '*\bot_status.py"')) {
    throw 'Bot Status shortcut belongs to another application'
}
$link.TargetPath = $exe
$link.Arguments = '-B "{0}"' -f (Join-Path $PSScriptRoot 'bot_status.py')
$link.WorkingDirectory = $PSScriptRoot
$link.IconLocation = "$env:SystemRoot\System32\shell32.dll,221"
$link.Save()
