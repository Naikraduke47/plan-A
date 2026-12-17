[CmdletBinding()]
param([switch]$CheckOnly)
$ErrorActionPreference = 'Stop'
$source = Join-Path (Split-Path $PSScriptRoot -Parent) 'mt5-screen-trader'
$version = [IO.File]::ReadAllText((Join-Path $source 'VERSION')).Trim()
if ($version -notmatch '^\d+\.\d+\.\d+$') { throw 'Invalid version' }
$files = [IO.File]::ReadAllText((Join-Path $PSScriptRoot 'windows-files.txt')).Trim() -split '\s+'
if ($files -notcontains 'setup-assistant.ps1' -or $files -notcontains 'guided_setup.py') { throw 'Incomplete kit' }
$target = Join-Path $env:LOCALAPPDATA ('MT5ScreenTrader\versions\' + $version + '-' + [guid]::NewGuid().ToString('N').Substring(0,10))
$guard = [Threading.Mutex]::new($false, 'Local\NongZuus.Setup')
$held = $false
try {
    $held = $guard.WaitOne(0)
    if (!$held) { throw 'อีกหน้าต่างกำลังติดตั้งอยู่' }
    if (!$CheckOnly) {
        $eventHandle = $null
        if ([Threading.EventWaitHandle]::TryOpenExisting('Local\NongZuus.DesktopPanel',[ref]$eventHandle)) {
            $eventHandle.Dispose()
            throw 'กรุณาหยุดบอท ปิดตัวรับและหน้าต่าง NONG ZUUS. ก่อนติดตั้งหรือซ่อม'
        }
        Write-Host "NONG ZUUS. $version • ติดตั้ง Python 3.14 ไลบรารี และ ngrok สำหรับ Windows x64"
        Write-Host 'เก็บการตั้งค่าเดิม สร้างไอคอนเดียว แล้วเปิดคู่มือตั้งค่า บอทยังหยุดอยู่'
        Add-Type -AssemblyName System.Windows.Forms
        if ([Windows.Forms.MessageBox]::Show('ติดตั้งหรือซ่อม NONG ZUUS. พร้อมตรวจส่วนประกอบผ่านอินเทอร์เน็ตและสร้างไอคอนเดียวบน Desktop หรือไม่?', 'NONG ZUUS.', 'OKCancel', 'Question', 'Button2') -ne 'OK') { return }
    }
    foreach ($name in $files) {
        if ($name -notmatch '^(test_fixtures/)?[a-zA-Z0-9_-]+(\.[a-zA-Z0-9_-]+)*$') { throw 'Invalid filename' }
        $src = Join-Path $source $name
        $dst = Join-Path $target $name
        [void][IO.Directory]::CreateDirectory([IO.Path]::GetDirectoryName($dst))
        [IO.File]::Copy($src,$dst,$false)
        if ((Get-FileHash -LiteralPath $src).Hash -ne (Get-FileHash -LiteralPath $dst).Hash) {
            throw "ตรวจสอบไฟล์ไม่ผ่าน $name"
        }
    }
    if ($CheckOnly) { Write-Output $target; return }
    & (Join-Path $target 'setup-assistant.ps1')
} finally {
    if ($held) { $guard.ReleaseMutex() }
    $guard.Dispose()
}
