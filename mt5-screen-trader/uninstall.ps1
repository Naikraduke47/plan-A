[CmdletBinding()]
param([switch]$Register)
$ErrorActionPreference = 'Stop'
$env:PSModulePath = Join-Path $PSHOME 'Modules'
$homeDir = [IO.Path]::GetFullPath((Join-Path $env:LOCALAPPDATA 'MT5ScreenTrader'))
$versions = Join-Path $homeDir 'versions'
$key = 'HKCU:\Software\Microsoft\Windows\CurrentVersion\Uninstall\NongZuus'
$exe = Join-Path $homeDir 'venv\Scripts\pythonw.exe'
$ps = Join-Path $env:SystemRoot 'System32\WindowsPowerShell\v1.0\powershell.exe'
$desktop = [Environment]::GetFolderPath('DesktopDirectory')
$shortcut = Join-Path $desktop 'NONG ZUUS..lnk'

function Assert-PlainPath($path) {
    if ((Get-Item -Force -LiteralPath $path).Attributes -band [IO.FileAttributes]::ReparsePoint) {
        throw 'ตำแหน่งโปรแกรมเป็นลิงก์ กรุณาตรวจสอบก่อน'
    }
}

function Test-PackagePath($path) {
    return $path -and [IO.Path]::GetDirectoryName($path) -eq $versions -and
        [IO.Path]::GetFileName($path) -match '^\d+\.\d+\.\d+-[a-f0-9]{10}$'
}

function Confirm-Uninstall {
    Add-Type -AssemblyName System.Windows.Forms
    $text = 'ถอน NONG ZUUS. และไอคอนของโปรแกรมบนเครื่องนี้หรือไม่? เก็บการตั้งค่า บัญชี โทเคน ประวัติและสภาพแวดล้อม Python ไว้ ไม่เปลี่ยน MT5, Chrome, ngrok หรือ Alert ใน TradingView'
    return [Windows.Forms.MessageBox]::Show($text,'NONG ZUUS.','OKCancel','Question','Button2') -eq 'OK'
}

if ($Register) {
    # Only a staged installer owns its application files. Never register a checkout.
    if (!(Test-PackagePath $PSScriptRoot)) { return }
    foreach ($folder in @($homeDir,$versions,$PSScriptRoot)) { Assert-PlainPath $folder }
    $version = [IO.File]::ReadAllText((Join-Path $PSScriptRoot 'VERSION')).Trim()
    $list = foreach ($folder in @($PSScriptRoot,(Join-Path $PSScriptRoot 'test_fixtures'))) {
        Assert-PlainPath $folder
        foreach ($file in Get-ChildItem -LiteralPath $folder -File) {
            if ($file.Name -match '^[\w-]+\.(py|ps1|txt|json|yml|md)$|^VERSION$') {
                [pscustomobject]@{name=$file.FullName.Substring($PSScriptRoot.Length+1); hash=(Get-FileHash -LiteralPath $file.FullName).Hash}
            }
        }
    }
    [IO.File]::WriteAllText((Join-Path $PSScriptRoot '.zuus-package'), (ConvertTo-Json -InputObject @($list)))
    [void](New-Item -Path $key -Force)
    $values = @{
        DisplayName='NONG ZUUS.'; DisplayVersion=$version; InstallLocation=$PSScriptRoot
        DisplayIcon=(Join-Path $homeDir 'NongZuus.ico')
        UninstallString=('"{0}" -NoProfile -ExecutionPolicy RemoteSigned -File "{1}"' -f $ps,$PSCommandPath)
    }
    foreach ($v in $values.GetEnumerator()) { Set-ItemProperty -LiteralPath $key -Name $v.Key -Value $v.Value }
    return
}

$guard = [Threading.Mutex]::new($false,'Local\NongZuus.Setup')
$held = $false
$lock = $null
try {
    $held = $guard.WaitOne(0)
    if (!$held) { throw 'กรุณารอให้การติดตั้งเสร็จก่อน' }
    $location = (Get-ItemProperty -LiteralPath $key -Name InstallLocation -ErrorAction SilentlyContinue).InstallLocation
    if (!(Test-PackagePath $location) -or !(Test-Path -LiteralPath (Join-Path $location '.zuus-package'))) {
        throw 'ไม่พบชุดติดตั้งที่ลงทะเบียนไว้ จะไม่ลบไฟล์จากโฟลเดอร์ซอร์ส'
    }
    foreach ($folder in @($homeDir,$versions,$location)) { Assert-PlainPath $folder }
    if (!(Confirm-Uninstall)) { return }
    $handle = $null
    if ([Threading.EventWaitHandle]::TryOpenExisting('Local\NongZuus.DesktopPanel',[ref]$handle)) {
        $handle.Dispose()
        throw 'หยุดบอท ปิดตัวรับ และปิดหน้าต่าง NONG ZUUS. ก่อนถอนการติดตั้ง'
    }
    $state = Join-Path $homeDir 'receiver'
    Assert-PlainPath $state
    $lock = [IO.File]::Open((Join-Path $state 'mt5-worker.lock'),'OpenOrCreate','ReadWrite','None')
    $status = & (Join-Path $PSScriptRoot 'install-agent.ps1') -Step Status
    if ($status.DesktopBotState -ne 'stopped' -or $status.ReceiverMode -ne 'offline' -or
        $status.Startup -notin @('disabled','not-configured') -or $status.CheckStartup -notin @('disabled','not-configured') -or
        !(Test-Path -LiteralPath (Join-Path $state 'mt5-worker.stop') -PathType Leaf)) {
        throw 'หยุดบอท ตัวรับทดสอบ และงานอัตโนมัติก่อนถอนการติดตั้ง'
    }
    $owned = @()
    $toRemove = @()
    foreach ($package in Get-ChildItem -LiteralPath $versions -Directory) {
        $dir = $package.FullName
        if (!(Test-PackagePath $dir)) { continue }
        Assert-PlainPath $dir
        $marker = Join-Path $dir '.zuus-package'
        if (![IO.File]::Exists($marker)) { continue }
        Assert-PlainPath $marker
        $owned += $dir
        foreach ($entry in ([IO.File]::ReadAllText($marker) | ConvertFrom-Json)) {
            if ($entry.name -notmatch '^(test_fixtures\\)?[\w-]+\.(py|ps1|txt|json|yml|md)$|^VERSION$') { throw 'Invalid package file' }
            $path = Join-Path $dir $entry.name
            Assert-PlainPath ([IO.Path]::GetDirectoryName($path))
            if ([IO.File]::Exists($path)) {
                Assert-PlainPath $path
                if ((Get-FileHash -LiteralPath $path).Hash -eq $entry.hash) { $toRemove += $path }
            }
        }
        $toRemove += $marker
    }
    if ($owned -notcontains $location) { throw 'ไม่พบโปรแกรมที่ลงทะเบียน' }
    if ([IO.File]::Exists($shortcut)) {
        Assert-PlainPath $shortcut
        $link = (New-Object -ComObject WScript.Shell).CreateShortcut($shortcut)
        if ($link.TargetPath -eq $exe -and $owned -contains $link.WorkingDirectory -and
            $link.Arguments -eq ('-B "{0}"' -f (Join-Path $link.WorkingDirectory 'bot_status.py'))) {
            [IO.File]::Delete($shortcut)
        }
    }
    foreach ($file in $toRemove) { [IO.File]::Delete($file) }
    foreach ($dir in $owned) {
        foreach ($path in @((Join-Path $dir 'test_fixtures'),$dir)) {
            if ([IO.Directory]::Exists($path) -and [IO.Directory]::GetFileSystemEntries($path).Length -eq 0) {
                [IO.Directory]::Delete($path,$false)
            }
        }
    }
    Remove-Item -LiteralPath $key -ErrorAction Stop
    Write-Host 'ถอน NONG ZUUS. แล้ว เก็บบัญชีและประวัติเดิมไว้'
} finally {
    if ($lock) { $lock.Dispose() }
    if ($held) { $guard.ReleaseMutex() }
    $guard.Dispose()
}
