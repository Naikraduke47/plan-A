# Desktop buttons for the current Windows user. Compatible with Windows PowerShell 5.1.
[CmdletBinding()]
param([Parameter(Mandatory)][ValidateSet('Start','Stop','Install','DisableStartup')][string]$Action, [switch]$Quiet)
$ErrorActionPreference = 'Stop'
$runtime = Join-Path $env:LOCALAPPDATA 'MT5ScreenTrader'
$stateDir = Join-Path $runtime 'receiver'
$python = Join-Path $runtime 'venv\Scripts\python.exe'
$worker = Join-Path $PSScriptRoot 'mt5_worker.py'
$stopFile = Join-Path $stateDir 'mt5-worker.stop'
$stopRequest = Join-Path $stateDir 'desktop-last-stop.txt'
$sessionFile = Join-Path $stateDir 'desktop-session.txt'
$windowsPowerShell = Join-Path $env:SystemRoot 'System32\WindowsPowerShell\v1.0\powershell.exe'
$userSid = [Security.Principal.WindowsIdentity]::GetCurrent().User.Value
$verifiedSourceDirs = @($PSScriptRoot)

function Get-DesktopSession {
    if (Test-Path -LiteralPath $sessionFile) {
        $value = [IO.File]::ReadAllText($sessionFile).Trim()
        if ($value -match '^[0-9a-f]{32}$') { return $value }
    }
}

function Get-LastStop {
    if ([IO.File]::Exists($stopRequest)) { return [IO.File]::ReadAllText($stopRequest) }
    return ''
}

function Get-SessionStatus($session) {
    if ($session) {
        $json = & $python -B $worker desktop-status --session $session
        if ($LASTEXITCODE -ne 0) { throw 'อ่านสถานะบอทไม่ได้ กรุณาตรวจการติดตั้ง' }
        return ($json | ConvertFrom-Json)
    }
}

function Get-RunningText($status) {
    $kind = if ($status.account_type -eq 'real') { 'บัญชีจริง' } else { 'บัญชีเดโม' }
    return "บอทกำลังทำงาน · $kind $($status.account) บน $($status.server)"
}

function Disable-LegacyTasks([switch]$StopRunning) {
    $taskNames = @("MT5 Screen Trader Receiver ($userSid)", "MT5 Screen Trader PlanB Check ($userSid)")
    $tasks = @(Get-ScheduledTask -TaskPath '\' | Where-Object { $_.TaskName -in $taskNames })
    foreach ($task in $tasks) {
        $a = $task.Actions[0]
        $sourceDir = $a.WorkingDirectory
        if (@($task.Actions).Count -ne 1 -or !$sourceDir -or ![IO.Path]::IsPathRooted($sourceDir)) {
            throw "ตรวจสอบที่มาของงาน Windows ไม่ได้: $($task.TaskName)"
        }
        if ($task.TaskName -eq $taskNames[0]) {
            $expected = '-NoProfile -NonInteractive -WindowStyle Hidden -File "{0}" -Step Receive' -f (Join-Path $sourceDir 'install-agent.ps1')
            $program = $windowsPowerShell
        } else {
            $expected = '-B "{0}" watch' -f (Join-Path $sourceDir 'planb_demo_check.py')
            $program = Join-Path $runtime 'venv\Scripts\pythonw.exe'
        }
        if ($a.Execute -ne $program -or $a.Arguments -ne $expected) {
            throw "คำสั่งของงาน Windows ไม่ตรงกับตัวติดตั้ง: $($task.TaskName)"
        }
        if ($sourceDir -notin $script:verifiedSourceDirs) { $script:verifiedSourceDirs += $sourceDir }
        if ($task.State -ne 'Disabled') { $task | Disable-ScheduledTask | Out-Null }
        if ($StopRunning -and $task.State -eq 'Running') { $task | Stop-ScheduledTask }
    }
}

function Stop-OwnedIngress {
    # Legacy receivers were launched by this product's dedicated venv with relative script names.
    $venvPattern = [regex]::Escape((Join-Path $runtime 'venv\Scripts\python'))
    $interpreter = '^"?' + $venvPattern + 'w?\.exe"?\s+'
    $paths = @($verifiedSourceDirs | ForEach-Object { [regex]::Escape($_.TrimEnd('\') + '\') })
    $source = '(?:' + ($paths -join '|') + ')'
    $scripts = '(?:"?(?:' + $source + ')?receiver\.py"?\s+serve|"' + $source + 'planb_demo_check\.py"\s+watch)\s*$'
    $procs = Get-CimInstance Win32_Process -Filter "Name='python.exe' OR Name='pythonw.exe'"
    foreach ($proc in $procs) {
        if ($proc.CommandLine -notmatch $interpreter -or $proc.CommandLine -notmatch $scripts) { continue }
        $handle = Get-Process -Id $proc.ProcessId -ErrorAction SilentlyContinue
        if (!$handle -or $handle.HasExited) { continue }
        if ([math]::Abs(($handle.StartTime - $proc.CreationDate).TotalSeconds) -ge 1) { continue }
        try { $handle.Kill() } catch [InvalidOperationException] { continue }
        if (!$handle.WaitForExit(5000)) { throw 'ตัวรับ Alert ยังปิดไม่เสร็จ' }
    }
    $agentFile = Join-Path $stateDir 'owned-ngrok.json'
    if (Test-Path -LiteralPath $agentFile) {
        $owned = [IO.File]::ReadAllText($agentFile) | ConvertFrom-Json
        $agent = Get-Process -Id ([int]$owned.id) -ErrorAction SilentlyContinue
        if ($agent -and $agent.ProcessName -eq 'ngrok' -and $agent.StartTime.ToUniversalTime().Ticks.ToString() -eq $owned.started) {
            # An independently started agent is never adopted. Also preserve any extra tunnels.
            try { $tunnels = (Invoke-RestMethod 'http://127.0.0.1:4040/api/tunnels' -TimeoutSec 2).tunnels } catch { $tunnels = @() }
            if (!@($tunnels | Where-Object { $_.config.addr -notin @('http://127.0.0.1:8765','127.0.0.1:8765') }).Count) {
                try { $agent.Kill() } catch [InvalidOperationException] { }
                if (!$agent.WaitForExit(5000)) { throw 'อุโมงค์ของบอทยังปิดไม่เสร็จ' }
            }
        }
        [IO.File]::Delete($agentFile)
    }
    $health = try { Invoke-RestMethod 'http://127.0.0.1:8765/healthz' -TimeoutSec 1 } catch { $null }
    if ($health.service -eq 'mt5-demo-receiver') { throw 'ตัวรับ Alert ยังเปิดอยู่ กรุณาตรวจว่าเป็นของการติดตั้งชุดใด' }
}

function Stop-Trading {
    [IO.File]::WriteAllText($stopFile, 'stop')
    # Stop ingress immediately. Let the worker reconcile a click already sent to MT5.
    $ingressError = $null
    try { Stop-OwnedIngress } catch { $ingressError = $_.Exception.Message }
    & $python -B $worker stop | Out-Null
    if ($LASTEXITCODE -ne 0) { throw 'กำลังรอผลคำสั่งจาก MT5 ตรวจประวัติ MT5 ก่อนเริ่มอีกครั้ง' }
    if ($ingressError) { throw $ingressError }
    $status = Get-SessionStatus (Get-DesktopSession)
    if ($status.state -eq 'review') { return "หยุดส่งคำสั่งใหม่แล้ว · กรุณาตรวจผลคำสั่งในประวัติ MT5 ก่อนเริ่มอีกครั้ง`n$($status.reason)" }
    $text = 'บอทหยุดแล้ว'
    if ($null -ne $status.positions -and $null -ne $status.orders) {
        $text += "`nสถานะเปิด $($status.positions) รายการ · Pending Order $($status.orders) รายการ"
    }
    return "$text`nดูแลออเดอร์เดิมต่อได้ใน MT5 ส่วน Pending Order เดิมยังเปิดได้ตามราคาที่ตั้งไว้"
}

function Start-Trading {
    $status = Get-SessionStatus (Get-DesktopSession)
    if ($status.state -eq 'clock-paused' -and !(Test-Path -LiteralPath $stopFile)) {
        return "บอทพักการส่งออเดอร์และกำลังตรวจเวลาใหม่`n$($status.reason)"
    }
    if ($status.state -eq 'running' -and !(Test-Path -LiteralPath $stopFile)) {
        $mode = if ($status.account_type -eq 'real') { 'live' } else { 'demo' }
        $tunnel = & $python -B (Join-Path $PSScriptRoot 'receiver.py') check-tunnel --mode $mode
        if ($LASTEXITCODE -ne 0 -or $tunnel -ne 'ready') { throw 'บอทเปิดอยู่ แต่ตรวจการเชื่อมต่อ TradingView ไม่สำเร็จ กรุณากด Stop แล้ว Start ใหม่' }
        return (Get-RunningText $status)
    }
    $setup = Join-Path $PSScriptRoot 'first_run.py'
    $profile = & $python -B $setup status
    if ($LASTEXITCODE -ne 0 -or $profile -notin @('configured','unconfigured')) {
        throw 'รองรับเฉพาะ CastleMarket-Server และ GOLD กรุณาตรวจไฟล์ trade-target.json หรือ demo-target.json ของการติดตั้งนี้'
    }
    if ($profile -eq 'unconfigured') {
        # Keep other Starts out, but let Stop run while the owner is using MT5.
        $mutex.ReleaseMutex()
        $script:locked = $false
        $result = & $python -B $setup setup
        if ($LASTEXITCODE -ne 0) { throw 'ตั้งค่าบัญชีไม่สำเร็จ กรุณาตรวจ MT5 แล้วลองอีกครั้ง' }
        if ($result -eq 'cancelled') { return 'ยกเลิกการผูกบัญชีแล้ว บอทยังหยุดอยู่' }
        if ($result -ne 'bound') { throw 'ยังยืนยันผลการผูกบัญชีไม่ได้ กรุณาตรวจ MT5' }
        return 'ผูกบัญชีเดโมแล้ว บอทยังหยุดอยู่ กด Start Bot อีกครั้งเมื่อพร้อมเทรด'
    }
    if (!(Test-Path -LiteralPath (Join-Path $stateDir 'webhook-url.txt') -PathType Leaf)) {
        throw 'ยังไม่มี Webhook ของการติดตั้งนี้ กรุณาทำขั้นตอนเชื่อม TradingView ให้เสร็จก่อน'
    }
    [IO.File]::Delete($stopFile)
    try {
        # Stop records its request before waiting on the lifecycle mutex. If it arrived
        # during Start's preflight, never clear that newer request or arm the worker.
        if ((Get-LastStop) -ne $observedStop) { throw 'ได้รับคำสั่ง Stop Bot ระหว่างเริ่มระบบ' }
        & (Join-Path $PSScriptRoot 'start-receiver.ps1') -RecordOnly -ExistingWebhook
        $health = Invoke-RestMethod 'http://127.0.0.1:8765/healthz' -TimeoutSec 3 -MaximumRedirection 0
        if ($health.desktop_alerts -ne 1) { throw 'ตัวรับ Alert คนละรุ่น กรุณาติดตั้ง DesktopControls อีกครั้ง' }
        if (Test-Path -LiteralPath $stopFile) { throw 'ได้รับคำสั่ง Stop Bot ระหว่างเริ่มระบบ' }
        $session = [guid]::NewGuid().ToString('N')
        [IO.File]::WriteAllText($sessionFile, $session)
        $argsText = '-B "{0}" desktop --session {1}' -f $worker, $session
        $process = Start-Process -FilePath $python -ArgumentList $argsText -WorkingDirectory $PSScriptRoot -WindowStyle Hidden -PassThru
        $startupTimer = [Diagnostics.Stopwatch]::StartNew()
        do {
            $status = Get-SessionStatus $session
            if ($status.state -eq 'running' -and !$process.HasExited -and !(Test-Path -LiteralPath $stopFile)) {
                return (Get-RunningText $status)
            }
            if ($process.HasExited -or $status.state -eq 'review' -or (Test-Path -LiteralPath $stopFile)) { break }
            Start-Sleep -Milliseconds 400
        } while ($startupTimer.Elapsed.TotalSeconds -lt 140)
        $status = Get-SessionStatus $session
        if ($status.reason -eq 'live confirmation canceled') {
            $null = Stop-Trading
            return 'ยังไม่ได้ยืนยันบัญชีเงินจริง บอทหยุดอยู่ ตรวจบัญชีใน MT5 ก่อนกด Start Bot อีกครั้ง'
        }
        if ($status.reason -eq 'wrong account, server or account type') {
            throw 'บัญชีใน MT5 เปลี่ยนระหว่างเริ่มระบบ กรุณาตรวจบัญชีแล้วกด Start Bot อีกครั้ง'
        }
        throw "เปิดบอทไม่สำเร็จ กรุณาตรวจบัญชีใน MT5 และการเชื่อมต่อ`n$($status.reason)"
    } catch {
        $cause = $_.Exception.Message
        $null = Stop-Trading
        throw $cause
    }
}

function Write-BotIcon($path, $isStart) {
    Add-Type -AssemblyName System.Drawing
    $bitmap = [Drawing.Bitmap]::new(64,64)
    $graphics = [Drawing.Graphics]::FromImage($bitmap)
    $memory = [IO.MemoryStream]::new()
    $stream = $null
    try {
        $graphics.SmoothingMode = 'AntiAlias'
        $color = if ($isStart) { [Drawing.Brushes]::ForestGreen } else { [Drawing.Brushes]::Firebrick }
        $graphics.FillEllipse($color,1,1,62,62)
        if ($isStart) {
            $points = [Drawing.Point[]]@([Drawing.Point]::new(23,15),[Drawing.Point]::new(48,32),[Drawing.Point]::new(23,49))
            $graphics.FillPolygon([Drawing.Brushes]::White,$points)
        } else {
            $graphics.FillRectangle([Drawing.Brushes]::White,19,19,26,26)
        }
        $bitmap.Save($memory,[Drawing.Imaging.ImageFormat]::Png)
        $stream = [IO.BinaryWriter]::new([IO.File]::Create($path))
        # ICONDIR and one ICONDIRENTRY for a 64px RGBA PNG.
        $stream.Write([byte[]]@(0,0,1,0,1,0,64,64,0,0,1,0,32,0))
        $stream.Write([int]$memory.Length)
        $stream.Write([int]22)
        $stream.Write($memory.ToArray())
    } finally {
        if ($stream) { $stream.Dispose() }
        $memory.Dispose()
        $graphics.Dispose()
        $bitmap.Dispose()
    }
}

function Install-Buttons {
    $desktop = [Environment]::GetFolderPath([Environment+SpecialFolder]::DesktopDirectory)
    if (!$desktop -or ![IO.Directory]::Exists($desktop)) { throw 'ไม่พบโฟลเดอร์ Desktop ของ Windows' }
    $shell = New-Object -ComObject WScript.Shell
    foreach ($button in @('Start','Stop')) {
        $name = "$button Bot"
        $path = Join-Path $desktop "$name.lnk"
        $link = $shell.CreateShortcut($path)
        if ((Test-Path -LiteralPath $path) -and ($link.TargetPath -ne $windowsPowerShell -or $link.Arguments -notlike '*\bot-control.ps1" -Action *')) {
            throw "พบไอคอน $name ของโปรแกรมอื่นบน Desktop"
        }
        $icon = Join-Path $runtime "$button.ico"
        Write-BotIcon $icon ($button -eq 'Start')
        $link.TargetPath = $windowsPowerShell
        $link.Arguments = '-NoProfile -NonInteractive -WindowStyle Hidden -ExecutionPolicy RemoteSigned -File "{0}" -Action {1}' -f $PSCommandPath, $button
        $link.WorkingDirectory = $PSScriptRoot
        $link.Description = if ($button -eq 'Start') { 'เริ่มเทรดตาม Alert ในบัญชีที่กำหนด' } else { 'หยุดส่งออเดอร์ใหม่' }
        $link.IconLocation = "$icon,0"
        $link.Save()
    }
    & (Join-Path $PSScriptRoot 'status-shortcut.ps1')
}

$mutex = [Threading.Mutex]::new($false,"Local\MT5ScreenTrader-Buttons-$userSid")
$startMutex = $null
$startLocked = $false
$locked = $false
$errorMessage = $null
try {
    if (!(Test-Path -LiteralPath $python -PathType Leaf)) { throw 'ยังไม่พบ Python ของบอท กรุณาติดตั้งระบบให้เสร็จก่อน' }
    [void][IO.Directory]::CreateDirectory($stateDir)
    $observedStop = Get-LastStop
    if ($Action -eq 'Start') {
        $startMutex = [Threading.Mutex]::new($false,"Local\MT5ScreenTrader-Start-$userSid")
        try { $startLocked = $startMutex.WaitOne(0) } catch [Threading.AbandonedMutexException] { $startLocked = $true }
        if (!$startLocked) { throw 'ปุ่ม Start Bot กำลังทำงานอยู่ กรุณากลับไปที่หน้าต่างเดิม' }
    }
    $waitMs = 0
    if ($Action -in @('Install','Stop')) {
        [IO.File]::WriteAllText($stopRequest, [guid]::NewGuid().ToString('N'))
        [IO.File]::WriteAllText($stopFile, 'stop')
        $waitMs = 90000
    }
    try { $locked = $mutex.WaitOne($waitMs) } catch [Threading.AbandonedMutexException] { $locked = $true }
    if (!$locked) { throw 'บอทกำลังเปลี่ยนสถานะ กรุณารอผลของปุ่มที่กดก่อนหน้า' }
    switch ($Action) {
        'Start' { $message = Start-Trading }
        'Stop' { $message = Stop-Trading }
        'DisableStartup' {
            Disable-LegacyTasks
            $message = 'ปิดการเริ่มบอทอัตโนมัติเมื่อเข้า Windows แล้ว'
        }
        'Install' {
            Disable-LegacyTasks -StopRunning
            $message = Stop-Trading
            Install-Buttons
            $message = "ติดตั้ง Start Bot และ Stop Bot บน Desktop แล้ว`n$message"
        }
    }
} catch { $errorMessage = $_.Exception.Message }
finally {
    if ($locked) { $mutex.ReleaseMutex() }
    $mutex.Dispose()
    if ($startLocked) { $startMutex.ReleaseMutex() }
    if ($startMutex) { $startMutex.Dispose() }
}
if ($errorMessage) { $message = "ดำเนินการไม่สำเร็จ`n$errorMessage" }
if (!$Quiet) {
    Add-Type -AssemblyName System.Windows.Forms
    $symbol = if ($errorMessage) { 'Warning' } else { 'Information' }
    [void][Windows.Forms.MessageBox]::Show($message, "$Action Bot", 'OK', $symbol)
}
if ($errorMessage) { throw $message }
Write-Output $message
