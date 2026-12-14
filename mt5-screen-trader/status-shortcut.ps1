function Write-BotIcon($path) {
    Add-Type -AssemblyName System.Drawing
    $bitmap = [Drawing.Bitmap]::new(64,64)
    $graphics = [Drawing.Graphics]::FromImage($bitmap)
    $memory = [IO.MemoryStream]::new()
    $stream = $null
    try {
        $graphics.SmoothingMode = 'AntiAlias'
        $brush = [Drawing.SolidBrush]::new([Drawing.Color]::FromArgb(13,63,82))
        $pen = [Drawing.Pen]::new([Drawing.Color]::White,7)
        $pen.LineJoin = 'Round'
        $graphics.FillEllipse($brush,0,0,64,64)
        $graphics.DrawLines($pen,[Drawing.Point[]]@([Drawing.Point]::new(17,46),[Drawing.Point]::new(17,18),
            [Drawing.Point]::new(39,46),[Drawing.Point]::new(39,18)))
        $graphics.FillEllipse([Drawing.Brushes]::Aquamarine,46,39,10,10)
        $bitmap.Save($memory,[Drawing.Imaging.ImageFormat]::Png)
        $stream = [IO.BinaryWriter]::new([IO.File]::Create($path))
        # ICONDIR and one ICONDIRENTRY for a 64px RGBA PNG.
        $stream.Write([byte[]]@(0,0,1,0,1,0,64,64,0,0,1,0,32,0))
        $stream.Write([int]$memory.Length)
        $stream.Write([int]22)
        $stream.Write($memory.ToArray())
    } finally {
        if ($stream) { $stream.Dispose() }
        if ($brush) { $brush.Dispose() }
        if ($pen) { $pen.Dispose() }
        $memory.Dispose()
        $graphics.Dispose()
        $bitmap.Dispose()
    }
}

$ErrorActionPreference = 'Stop'
$desktop = [Environment]::GetFolderPath('DesktopDirectory')
$runtime = Join-Path $env:LOCALAPPDATA 'MT5ScreenTrader'
$exe = Join-Path $runtime 'venv\Scripts\pythonw.exe'
$engine = Join-Path $env:SystemRoot 'System32\WindowsPowerShell\v1.0\powershell.exe'
$panel = Join-Path $PSScriptRoot 'bot_status.py'
if (!$desktop -or ![IO.Directory]::Exists($desktop) -or ![IO.File]::Exists($exe) -or ![IO.File]::Exists($panel)) {
    throw 'Check Desktop, the project directory and the installed Python runtime'
}
# Windows hides .lnk. The other period belongs to the brand.
$shell = New-Object -ComObject WScript.Shell
$path = Join-Path $desktop 'NONG ZUUS..lnk'
$link = $shell.CreateShortcut($path)
if ([IO.File]::Exists($path) -and ($link.TargetPath -ne $exe -or
        $link.Arguments -ne ('-B "{0}"' -f (Join-Path $link.WorkingDirectory 'bot_status.py')))) {
    throw 'NONG ZUUS. shortcut belongs to another application'
}
$legacy = foreach ($name in @('Start Bot','Stop Bot','Bot Status')) {
    $old = Join-Path $desktop "$name.lnk"
    if (![IO.File]::Exists($old)) { continue }
    $item = $shell.CreateShortcut($old)
    if (!$item.WorkingDirectory) { continue }
    if ($name -eq 'Bot Status') {
        $expected = '-B "{0}"' -f (Join-Path $item.WorkingDirectory 'bot_status.py')
        if ($item.TargetPath -eq $exe -and $item.Arguments -eq $expected) { $old }
    } else {
        $action = $name.Split(' ')[0]
        $expected = '-NoProfile -NonInteractive -WindowStyle Hidden -ExecutionPolicy RemoteSigned -File "{0}" -Action {1}' -f (Join-Path $item.WorkingDirectory 'bot-control.ps1'),$action
        if ($item.TargetPath -eq $engine -and $item.Arguments -eq $expected -and
            $item.IconLocation.Replace(', ', ',') -eq ((Join-Path $runtime "$action.ico") + ',0')) { $old }
    }
}
$icon = Join-Path $runtime 'NongZuus.ico'
Write-BotIcon $icon
$link.TargetPath = $exe
$link.Arguments = '-B "{0}"' -f $panel
$link.WorkingDirectory = $PSScriptRoot
$link.Description = 'NONG ZUUS.'
$link.IconLocation = "$icon,0"
$link.Save()
$check = $shell.CreateShortcut($path)
if (![IO.File]::Exists($path) -or $check.TargetPath -ne $exe -or $check.Arguments -ne ('-B "{0}"' -f $panel)) {
    throw 'Could not verify NONG ZUUS. shortcut'
}
if ($legacy) {
    $backup = Join-Path $runtime ('legacy-links\' + [guid]::NewGuid().ToString('N'))
    [void][IO.Directory]::CreateDirectory($backup)
    foreach ($old in $legacy) { Move-Item -LiteralPath $old -Destination $backup -ErrorAction Stop }
}
