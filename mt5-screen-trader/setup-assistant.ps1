$ErrorActionPreference = 'Stop'
$installer = Join-Path $PSScriptRoot 'install-agent.ps1'
$env:PSModulePath = Join-Path $PSHOME 'Modules'
$rt = Join-Path $env:LOCALAPPDATA 'MT5ScreenTrader'
$python = Join-Path $rt 'venv\Scripts\python.exe'
Write-Host '1/3 ตรวจระบบเดิมและงานอัตโนมัติ'
$status = & $installer -Step Status
if ($status.DesktopBotState -ne 'stopped' -or $status.ReceiverMode -ne 'offline' -or
    $status.Startup -notin @('disabled','not-configured') -or $status.CheckStartup -notin @('disabled','not-configured')) {
    throw 'พบระบบเดิม กรุณาตรวจสถานะและหยุดระบบเดิมก่อนติดตั้ง'
}
Write-Host '2/3 เตรียม Python และ ngrok พร้อมทดสอบระบบ หากไม่ผ่านให้แก้แล้วเปิด ติดตั้ง Windows อีกครั้ง'
& $installer -Step Prepare
& $python -B -c "import tkinter"
if ($LASTEXITCODE) { throw 'กรุณาติดตั้งส่วน Tcl/Tk ของ Python 3.14 แล้วลองใหม่' }
Write-Host '3/3 สร้างปุ่มบน Desktop และเปิดหน้าตรวจสอบ บอทยังหยุดอยู่'
& $installer -Step DesktopControls
& (Join-Path $PSScriptRoot 'uninstall.ps1') -Register
[IO.File]::WriteAllText((Join-Path $rt 'setup-incomplete'), 'guide')
Start-Process -FilePath (Join-Path $rt 'venv\Scripts\pythonw.exe') -ArgumentList ('-B "{0}" --setup' -f (Join-Path $PSScriptRoot 'bot_status.py')) -WindowStyle Normal
