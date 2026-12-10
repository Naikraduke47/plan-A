# ติดตั้งจากลิงก์ GitHub ด้วย Codex หรือ Claude Code

บน Windows x64 เครื่องที่จะเปิด MT5 ให้เปิด Codex หรือ Claude Code ที่รัน PowerShell บนเครื่องได้ วาง **ลิงก์หน้า repository ของระบบนี้** แล้วพิมพ์เพียง

> ช่วยติดตั้งระบบเทรดออโต้นี้ให้หน่อย

เอเจนต์ดาวน์โหลด ติดตั้งโปรแกรม เปิดหน้าสมัครบัญชี และตรวจผลให้ เจ้าของเครื่องทำเฉพาะขั้นส่วนตัว เช่น ยืนยันอีเมล เข้าบัญชีเดโม ใส่รหัสยืนยัน และอนุญาตสิทธิ์ที่ Windows ขอ การติดตั้งนี้จบที่ฟอร์มเดโมและการรับสัญญาณในโหมดบันทึก

## 1. เอเจนต์รับลิงก์และนำซอร์สมาลงเครื่อง

- อ่าน README บนหน้า GitHub ที่ผู้ใช้ให้มา ถ้าโฟลเดอร์ที่เปิดอยู่เป็นสำเนาของ repository นี้แล้ว ให้ตรวจต้นทางและรุ่นที่ใช้อยู่ก่อนใช้ต่อ ถ้าต้องดาวน์โหลด ให้ใช้โฟลเดอร์ถาวรที่ว่างของผู้ใช้ เช่น `%USERPROFILE%\MT5ScreenTrader-source` เก็บโฟลเดอร์ข้อมูลของบอตแยกไว้ใน `%LOCALAPPDATA%\MT5ScreenTrader`
- สำหรับลิงก์หน้า repository ใช้ Git โคลน URL นั้นลงโฟลเดอร์ใหม่ โดยให้ Git เลือกสาขาเริ่มต้นเอง หากเป็นลิงก์สาขา แท็ก หรือ commit ให้เลือกฉบับที่ระบุ หากเครื่องไม่มี Git ให้เอเจนต์ดาวน์โหลด **Code → Download ZIP** ของฉบับเดียวกันจาก GitHub แล้วแตกทั้งชุดเอง สำหรับ repository ส่วนตัว ให้ใช้สิทธิ์ GitHub ของผู้ใช้ที่มีอยู่ หรือเปิดหน้าลงชื่อเข้าใช้ให้เจ้าของดำเนินการ
- เข้าโฟลเดอร์ที่มี `install-agent.ps1`, `setup-windows.ps1`, `AGENTS.md` และ `requirements-windows.txt` อยู่ด้วยกัน เมื่อแตก ZIP จาก GitHub ไฟล์อาจอยู่ในโฟลเดอร์ย่อยหนึ่งชั้น อ่านกติกาโปรเจกต์จากที่นี่ ถ้าเข้าถึงเพียงเครื่องคลาวด์หรือ WSL ให้ย้ายการรันไปยัง PowerShell ของ Windows ปลายทางในเซสชันของเจ้าของเครื่อง
- ตรวจสถานะการใช้งานเดิมก่อนลงซ้ำ หากพบตัวรับหรือตัวส่งกำลังทำงาน ให้ตรวจโหมดและพาธของโปรเซสก่อนเปลี่ยนไฟล์ที่บริการใช้อยู่ การติดตั้งหลายเครื่องใช้บัญชี ngrok และ Webhook ของแต่ละเครื่องตามที่เจ้าของเลือก การย้าย Alert เดิมให้ใช้ [ขั้นตอนสลับเครื่อง](WINDOWS-CUTOVER.md)

**ตัวอย่างสำหรับเอเจนต์ที่ได้ลิงก์หน้า repository สาธารณะ** ตั้ง `$repoUrl` เป็น URL จริงที่ผู้ใช้ส่งมา จากนั้นใช้ PowerShell ชุดนี้กับเครื่องที่ยังไม่มีสำเนา ถ้าลิงก์ระบุฉบับเจาะจง ให้ใช้สาขา แท็ก หรือ commit นั้นตามข้อข้างต้น

```powershell
$repo = [uri]$repoUrl
if ($repo.Scheme -ne 'https' -or $repo.Host -ne 'github.com' -or
    $repo.AbsolutePath.Trim('/') -notmatch '^([\w.-]+)/([\w.-]+)$') {
    throw 'Expected an HTTPS GitHub repository URL'
}
$owner = $Matches[1]
$name = $Matches[2] -replace '\.git$',''
$sourceDir = Join-Path $env:USERPROFILE 'MT5ScreenTrader-source'
if (Test-Path -LiteralPath $sourceDir) { throw 'Inspect the existing source before continuing' }
if (Get-Command git.exe -ErrorAction SilentlyContinue) {
    git clone --depth 1 -- "https://github.com/$owner/$name.git" $sourceDir
    if ($LASTEXITCODE) { throw 'Clone failed. Check repository access before retrying.' }
} else {
    $zip = Join-Path $env:TEMP ("mt5-source-" + [guid]::NewGuid() + ".zip")
    Invoke-WebRequest -UseBasicParsing "https://api.github.com/repos/$owner/$name/zipball" -OutFile $zip
    Expand-Archive -LiteralPath $zip -DestinationPath $sourceDir -ErrorAction Stop
}
$entry = @(Get-ChildItem -LiteralPath $sourceDir -Filter 'install-agent.ps1' -File -Recurse)
if ($entry.Count -ne 1) { throw 'Check that the intended installer is present exactly once' }
Set-Location -LiteralPath $entry[0].DirectoryName
```

## 2. ลงโปรแกรมและเปิดหน้าสมัครให้เจ้าของ

ใช้ PowerShell ฝั่ง Windows ตามสิทธิ์ของผู้ใช้ หาก Windows ปฏิเสธการรันสคริปต์ ให้ตรวจข้อความและ `Get-ExecutionPolicy -List` ก่อน สำหรับเครื่องที่องค์กรจัดการ ให้ใช้สคริปต์ที่ผู้ดูแลอนุมัติตามนโยบายของเครื่อง

สำหรับผู้ที่ยังไม่มีบัญชี ngrok ให้เอเจนต์เปิดหน้าสมัครในเบราว์เซอร์ของเครื่องนั้นทันที แล้วทำงานติดตั้งต่อระหว่างที่เจ้าของสมัคร หากมีบัญชีอยู่แล้วใช้บัญชีเดิมได้

```powershell
.\install-agent.ps1 -Step Signup
```

จากโฟลเดอร์ซอร์ส ให้เอเจนต์รัน

```powershell
.\install-agent.ps1 -Step Prepare
```

`Prepare` ตรวจรุ่น Python ถ้าขาดจะใช้ Python Install Manager ที่มีอยู่หรือ WinGet ลง CPython 3.14 x64 สร้างสภาพแวดล้อมส่วนตัว ลงแพ็กเกจที่กำหนด และรันชุดทดสอบ จากนั้นตรวจหรือติดตั้ง ngrok จาก Microsoft Store ถ้า WinGet/Store ใช้ไม่ได้ ให้เอเจนต์ดาวน์โหลดตัวติดตั้งที่ตรงกับ Windows x64 จากผู้เผยแพร่ ติดตั้งแล้วทำต่อจากขั้นเดิม หากนโยบายเครื่องขออนุมัติ ให้เจ้าของกดยืนยันผ่าน Windows ตามสิทธิ์ของตน [Python บน Windows](https://docs.python.org/3.14/using/windows.html) · [ngrok สำหรับ Windows](https://ngrok.com/download/windows)

**MT5** ตรวจโปรแกรมของโบรกเกอร์ที่ติดตั้งอยู่ก่อน หากขาด ให้เอเจนต์ดาวน์โหลดและเปิดตัวติดตั้ง Windows จากพอร์ทัลทางการของโบรกเกอร์ที่ผู้ใช้ระบุ หรือจาก [หน้า MetaTrader 5 ของผู้พัฒนา](https://www.metatrader5.com/en/download) ผ่านลิงก์ Download for Windows ตรวจลายเซ็นผู้เผยแพร่ของตัวติดตั้งที่ดาวน์โหลด เปิด MT5 แล้วให้เจ้าของเลือกและลงชื่อเข้าบัญชีเดโมที่ตั้งใจใช้ จากนั้นเอเจนต์ผูกเลขบัญชีและพาธของโปรแกรมในไฟล์ส่วนตัว ตั้งภาษาอังกฤษ เปิดกราฟ GOLD และซ้อมฟอร์ม BUY/SELL ตาม [คู่มือตรวจฟอร์ม ขั้น 4–5](AGENT-INSTALL.md) ชุดนี้รองรับบัญชีเดโม Hedging บน `CastleMarket-Server` หากเซิร์ฟเวอร์ไม่ปรากฏ ให้ตรวจตัวติดตั้งกับพอร์ทัลของโบรกเกอร์

## 3. เชื่อม ngrok และกลับมาทำต่อ

- **บัญชีใหม่** เมื่อเจ้าของสมัครและยืนยันอีเมลแล้ว ให้เอเจนต์รัน `LinkNgrok` ด้านล่าง สคริปต์เปิดหน้า **Your Authtoken** ของ ngrok และหน้าต่างส่วนตัวชื่อ **MT5 Screen Trader - private ngrok setup** ให้เจ้าของคัดลอกเฉพาะค่า authtoken วางในช่องซ่อนอักขระ แล้วกด Enter เก็บเฉพาะค่าที่ Windows เข้ารหัสให้ผู้ใช้นี้ไว้ในโฟลเดอร์ข้อมูลนอก repository
- **เคยเชื่อม CLI บนเครื่องนี้แล้ว** ข้าม `Signup` และ `LinkNgrok` ไปลอง `Receive` ได้เลย การมีบัญชีเว็บอย่างเดียวยังต้องเชื่อมเครื่อง หากยืนยันตัวตนไม่ผ่าน ให้เปิด `LinkNgrok` แล้วลอง `Receive` ซ้ำ ถ้าเป็นปัญหาพอร์ต การเชื่อมต่อ หรือโดเมนซ้ำ ให้แก้สาเหตุนั้นก่อน
- **หากปิดหน้าต่างหรือพักงาน** เปิดโฟลเดอร์เดิมใน Codex หรือ Claude Code แล้วบอกว่า “ติดตั้งระบบเทรดต่อจากขั้นที่ค้าง” ให้เอเจนต์ตรวจสถานะเดิมก่อนเลือกขั้นถัดไป หากติดตั้งแพ็กเกจแล้วให้ใช้สภาพแวดล้อมและค่าบัญชีเดโมเดิม หากเห็นว่าบันทึกโทเคนแล้วให้ลอง `Receive` ต่อ เก็บรหัสผ่าน รหัส 2FA และ authtoken ในหน้าส่วนตัวของเจ้าของเท่านั้น
- **หากตัวรับเดิมยังทำงาน** ให้ตรวจว่าตัวรับและอุโมงค์เป็นของระบบนี้และของผู้ใช้ Windows คนเดียวกัน หากตรวจได้ว่าอยู่ใน `record-only / observe` ให้ข้าม `Prepare` และรัน `Receive` เพื่อตรวจและใช้การเชื่อมต่อเดิมซ้ำ ส่วนเครื่องที่ตัวรับอยู่ใน `preview` หรือ `demo` ให้คงโหมดเดิมและตรวจตามคู่มือย้ายเครื่องก่อนเปลี่ยนการเชื่อมต่อ

```powershell
.\install-agent.ps1 -Step LinkNgrok
```

คำสั่งนี้รอจนเจ้าของปิดขั้นกรอกโทเคน เมื่อขึ้น `Token saved` ให้เอเจนต์ทำขั้นถัดไปได้เลย หากปิดหน้าต่างก่อนกรอกสำเร็จ ให้กลับมารัน `LinkNgrok` อีกครั้ง หากปิดแชตหลังบันทึกสำเร็จ ให้เอเจนต์เปิดโฟลเดอร์เดิมแล้วทำ `Receive` ต่อ

หลังเจ้าของกรอกเสร็จ ให้เอเจนต์เปิด **ตัวรับกับ ngrok** แล้วตรวจซ้ำจาก PowerShell อีกหน้าต่างเมื่อคำสั่งเปิดบริการสิ้นสุด

```powershell
.\install-agent.ps1 -Step Receive
Invoke-RestMethod 'http://127.0.0.1:8765/healthz' |
    Select-Object service, result, mode, planb_text
```

ผลที่ต้องเห็นคือ `mt5-demo-receiver / online / record-only / observe` คำสั่ง `Receive` ตรวจสถานะนี้ผ่าน HTTPS ของ ngrok ก่อนบันทึก Webhook URL ในเครื่อง หากตรวจไม่ผ่านให้แก้การเชื่อมต่อแล้วรัน `Receive` ซ้ำก่อนนำ URL ไปใช้ ขั้นยืนยันว่า TradingView ส่งถึงเครื่องอยู่ในหัวข้อถัดไป [การจัดการบัญชี ngrok](https://ngrok.com/docs/gateway/agent/authtokens)

## 4. ส่งมอบเมื่อทดสอบเส้นทางจริง

ให้เอเจนต์เปิด [กราฟ TradingView](https://www.tradingview.com/chart/) ให้เจ้าของล็อกอินและยืนยัน 2FA เมื่อจำเป็น ใช้บัญชีที่มีสิทธิ์ Webhook สร้าง Price Alert ทดสอบใหม่แบบครั้งเดียว ใส่ Webhook URL ของเครื่องนี้จากไฟล์ส่วนตัวและใช้ [ข้อความ TEST](TradingView-test.json) ตาม [วิธีตรวจ Alert ขั้น 8](AGENT-INSTALL.md) หากเครื่องมือของเอเจนต์เข้าถึงฟอร์มบัญชีอย่างเป็นส่วนตัวไม่ได้ ให้เปิดหน้าที่ต้องใช้ไว้ ช่วยเตรียมช่องและข้อความ แล้วให้เจ้าของกรอกเฉพาะส่วนที่ค้าง

รายงานผลเป็นสามบรรทัด **แพ็กเกจและชุดทดสอบ** / **ฟอร์ม BUY และ SELL ในเดโม** / **Webhook จาก TradingView** สำหรับบรรทัดสุดท้ายต้องพบรหัสเหตุการณ์สดเดียวกันใน Alert Log และรายการ `recorded` บนเครื่อง หากยังรอสัญญาณให้รายงานว่า “ตัวรับพร้อม รอ TEST” คำขอติดตั้งจบในโหมดบันทึก ส่วนการส่งออเดอร์เป็นการทดสอบคนละครั้งกับเจ้าของบัญชี

## 5. เลือกให้ตัวรับเปิดเองเมื่อเข้า Windows

ค่าเริ่มต้นคือเปิดตัวรับเองหลังรีสตาร์ตด้วย `Receive` ตามข้อ 3 หากต้องการให้เปิดอัตโนมัติ ให้รอจน `Receive` ผ่าน แล้วรันคำสั่งด้านล่างหนึ่งครั้งใน PowerShell จากโฟลเดอร์ที่มี `install-agent.ps1` ด้วยบัญชี Windows เดิม

```powershell
.\install-agent.ps1 -Step EnableStartup
```

เมื่อเข้า Windows ด้วยบัญชีนั้นครั้งถัดไป Task Scheduler จะเริ่มเปิดตัวรับและ ngrok หลังล็อกอิน 45 วินาที ในโหมดบันทึกสัญญาณ `record-only` หากเริ่มไม่สำเร็จ Windows จะลองซ้ำได้อีกสูงสุด 3 ครั้ง ห่างกันครั้งละ 1 นาที การเปิด MT5 และการส่งออเดอร์เดโมต้องเริ่มแยกต่างหาก

**ตรวจหลังล็อกอินครั้งถัดไป** ให้ตรวจตามลำดับก่อนเปิดตัวรับเอง เพื่อดูว่า Startup ทำงานได้จริง

1. หลังล็อกอินประมาณ 1 นาที ให้เอเจนต์รัน `.\install-agent.ps1 -Step Status` แล้วดูว่า `Startup = enabled`, `ReceiverMode = record-only` และ `HttpsTunnel = ready` คำสั่งนี้ตรวจว่าช่องทาง HTTPS ตอบและ URL ที่บันทึกไว้ตรงกับเครื่องนี้ เวลารันล่าสุดของ Task Scheduler อาจมาจากการเรียกด้วยมือ ให้ยืนยันการเริ่มอัตโนมัติหลังล็อกอินจริง ถ้าเห็น `preview` หรือ `demo` ให้ตรวจตัวส่งที่กำลังทำงานก่อนผูก Alert
2. ยืนยันทางเข้าจากภายนอกด้วย Alert `TEST` ใหม่ตามข้อ 4 รหัส `signal_id` ใน TradingView ต้องตรงกับรายการ `recorded` บนเครื่อง ถ้าสถานะในเครื่องขึ้น `online` แต่ `TEST` มาไม่ถึง ให้ตรวจอินเทอร์เน็ตและเทียบ Webhook URL ของ Alert กับ URL ล่าสุดใน `receiver\webhook-url.txt` ของโฟลเดอร์ข้อมูล เก็บ URL นี้เป็นส่วนตัว
3. หากตัวรับยังไม่พร้อม ให้ตรวจว่าล็อกอินด้วยบัญชีที่ตั้งค่าไว้ โฟลเดอร์ซอร์สยังอยู่ที่เดิม และเครือข่ายพร้อม แล้วรัน `Receive` ตามข้อ 3 เพื่อดูข้อผิดพลาด หากสถานะขึ้น `url-not-saved` หรือ `url-changed` ให้ `Receive` ตรวจและบันทึก URL ปัจจุบันก่อนเทียบกับ Alert หากต้องย้ายโฟลเดอร์ ให้ปิด Startup ก่อนย้าย แล้วรัน `Receive` และเปิด Startup ใหม่จากตำแหน่งใหม่

**ยกเลิกการเปิดเอง** รันคำสั่งนี้ด้วยบัญชี Windows เดิม การยกเลิกมีผลกับการล็อกอินครั้งต่อไป ตัวรับและ ngrok ที่เปิดอยู่ในรอบปัจจุบันยังทำงานต่อ

```powershell
.\install-agent.ps1 -Step DisableStartup
```
