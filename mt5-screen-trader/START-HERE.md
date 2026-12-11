# ติดตั้ง MT5 Screen Trader บน Windows

บนเครื่อง Windows ที่จะใช้งาน ให้วางลิงก์ GitHub ใน Codex หรือ Claude Code แล้วพิมพ์ **“ช่วยติดตั้งระบบนี้ ทดสอบ Alert แล้วทำไอคอน Start Bot กับ Stop Bot ไว้บน Desktop”** [ขั้นตอนที่เอเจนต์ทำให้](INSTALL-FROM-LINK.md)

**เครื่องใหม่ที่เพิ่งลง Codex หรือ Claude Code** เริ่มจาก [รายการของที่ต้องเตรียมและวิธีตรวจเครื่อง](REQUIREMENTS.md) ก่อนรันสคริปต์ติดตั้ง

**ถ้าให้ AI agent ติดตั้ง** เปิด [คู่มือเอเจนต์ทีละขั้น](AGENT-INSTALL.md) แล้วคัดลอกคำสั่งเริ่มงานที่อยู่ด้านบนส่งให้เอเจนต์บนเครื่องปลายทาง ผู้สอนใช้ [ต้นฉบับสไลด์ 10 หน้า](INSTALL-SLIDES-SCRIPT.md) คู่กันได้

การตรวจรับใช้บัญชีเดโมและข้อความ TEST หลังส่งมอบผู้ใช้กด Start Bot เมื่อต้องการให้ Alert ที่รองรับส่งออเดอร์ [บัญชี ล็อต และรูปแบบ Alert](README.md)

## 1. เตรียมเครื่องและโฟลเดอร์โปรเจกต์

ใช้ Windows x64 ที่ล็อกอินด้วยผู้ใช้ที่จะรันบอต ติดตั้ง Python 3.14 แบบ x64 พร้อมตัวเรียก `py` และ MT5 ของโบรกเกอร์ ลงชื่อเข้าบัญชีเดโมแบบ Hedging บน `CastleMarket-Server` เปิดกราฟ `GOLD` หรือบน `InterStellarFinancial-Demo` เปิดกราฟ `XAUUSD` ใน MT5 ภาษาอังกฤษ หากใช้โบรกเกอร์หรือชื่อสินทรัพย์อื่น ชุดนี้ต้องปรับและทดสอบกับฟอร์มนั้นก่อน [Python สำหรับ Windows](https://www.python.org/downloads/windows/)

วางโฟลเดอร์ซอร์สโค้ดไว้ในตำแหน่งถาวร หรือแตก ZIP ทั้งชุด เปิด PowerShell ที่โฟลเดอร์เดียวกับไฟล์นี้ ตรวจว่า Python พร้อม แล้วติดตั้ง

```powershell
py -3.14 -V
.\setup-windows.ps1
```

เมื่อติดตั้งจากซอร์สโค้ด สคริปต์ดาวน์โหลดแพ็กเกจตามรายการใน `requirements-windows.txt` จึงต้องเชื่อมต่ออินเทอร์เน็ต ส่วน ZIP สำหรับติดตั้งออฟไลน์มีแพ็กเกจในโฟลเดอร์ `wheels` ทั้งสองวิธีสร้างสภาพแวดล้อมแยก ตรวจแพ็กเกจ และรันชุดทดสอบ สิ่งที่ควรเห็นตอนท้ายคือ `OK` และ `Environment checked` ขั้นนี้ทำได้ก่อนสลับเครื่องหรือเปิดบริการรับ Alert

## 2. ระบุบัญชีเดโมของเครื่องนี้

เปิดไฟล์ที่ตัวติดตั้งสร้างใน PowerShell

```powershell
notepad "$env:LOCALAPPDATA\MT5ScreenTrader\demo-target.json"
```

เปลี่ยน `login` จาก 0 เป็นเลขบัญชีเดโมที่ตั้งใจใช้ ใส่เป็นจำนวนเต็ม สำหรับ InterStellar เพิ่มฟิลด์ `"server":"InterStellarFinancial-Demo"` ตรวจว่า `terminal` ตรงกับไฟล์ `terminal64.exe` ของบัญชีนั้น ใน JSON ใช้ `\\` หรือ `/` คั่นโฟลเดอร์ได้ ตัวติดตั้งเก็บไฟล์เดิมไว้เมื่อรันซ้ำ หากแก้ค่าระหว่างเปิดบอตให้อ่านค่าใหม่โดยหยุดแล้วเริ่มตัว worker อีกครั้ง ไม่ต้องใส่รหัสผ่านในไฟล์นี้

## 3. ตรวจฟอร์มเดโมบนเครื่องใหม่

ขั้นนี้เป็นทางเลือก ข้ามไปขั้น 4 เพื่อส่ง TEST ได้ทั้งวันตลาดเปิดและปิด เมื่อ `signal_id` ตรงกับ TradingView และรายการบนเครื่องขึ้น `recorded` ให้ทำขั้น 5 แล้วจบงานติดตั้งได้ โดยไม่ต้องทดสอบส่งออเดอร์เดโม [เกณฑ์ตรวจรับการติดตั้ง](INSTALL-FROM-LINK.md)

เปิด MT5 ไว้โดยไม่ย่อ ให้ราคาขยับและไม่มีออเดอร์ GOLD หรือสถานะ GOLD ค้าง ตรวจว่าไม่มีบอตอีกตัวกำลังควบคุมบัญชี เทียบเลขบัญชีและเซิร์ฟเวอร์กับปลายทางที่ตั้งไว้ จาก PowerShell ในโฟลเดอร์โปรเจกต์

```powershell
$botPython = Join-Path $env:LOCALAPPDATA 'MT5ScreenTrader\venv\Scripts\python.exe'
& $botPython -B check_demo.py
```

ควรเห็น `previewed` ของ BUY และ SELL ฟอร์ม New Order เปิดแล้วปิดเอง และไม่มีดีลเพิ่ม หากฟอร์มของ MT5 ต่างรุ่นแล้วอ่านค่าไม่ได้ ให้เก็บเหตุผลที่ขึ้นบนจอและคงโหมดบันทึกไว้

## 4. สลับ Webhook แล้วตรวจรับ

1. เตรียม ngrok CLI ใน PATH และตั้ง authtoken ของเจ้าของเครื่องตามคู่มือผู้ให้บริการ เก็บข้อมูลลงชื่อเข้าใช้ไว้ที่ปลายทาง [ngrok สำหรับ Windows](https://ngrok.com/download/windows)
2. เมื่อติดตั้งครั้งแรกให้ไปข้อ 3 ได้เลย หากกำลังย้าย Alert จากเครื่องเดิม ให้พักเฉพาะ Alert ที่จะย้าย ตรวจประวัติและสถานะเดโม แล้วสลับตัวส่งและการเชื่อมต่อตาม [รายการตรวจรับและย้ายเครื่อง](WINDOWS-CUTOVER.md)
3. เปิดตัวรับบนเครื่องใหม่ ตรวจโหมด แล้วคัดลอก URL โดยไม่พิมพ์ออกจอ

```powershell
.\install-agent.ps1 -Step Receive
Invoke-RestMethod http://127.0.0.1:8765/healthz
Get-Content "$env:LOCALAPPDATA\MT5ScreenTrader\receiver\webhook-url.txt" -Raw | Set-Clipboard
```

4. เครื่องใหม่ที่ยังไม่ได้เปิด worker ควรแสดง `mode = record-only` และ `planb_text = observe` ตั้ง Webhook URL ใหม่นี้ให้ Alert ทดสอบแล้วส่ง [ข้อความ TEST](TradingView-test.json) ตรวจว่ารหัสใน TradingView ตรงกับผล `recorded` บนเครื่อง หากต้องการตรวจ PlanB เพิ่ม ให้ตั้ง URL ให้ Alert ของ PlanB แล้วเทียบเหตุการณ์สดครั้งแรก เปิดการยืนยันตัวตนสองขั้นตอนใน TradingView [คู่มือ Webhook](https://www.tradingview.com/support/solutions/43000529348-how-to-configure-webhook-alerts/)

```powershell
$botPython = Join-Path $env:LOCALAPPDATA 'MT5ScreenTrader\venv\Scripts\python.exe'
& $botPython -B receiver.py status
& $botPython -B receiver.py planb-status
```

เก็บหลักฐานตรวจรับแยกตามเครื่อง เครื่องใหม่สร้าง URL ส่วนตัวใหม่และเริ่มประวัติว่าง เก็บฐานข้อมูลเดิมเพื่อเทียบย้อนหลัง อย่าส่ง Alert ประวัติเก่าซ้ำเพื่อทดแทนช่วงสลับเครื่อง ดู [วิธีเปิด preview หยุด และตรวจผลที่ไม่ชัด](README.md)

## 5. ส่งมอบให้เจ้าของเครื่อง

ติดตั้งและตรวจปุ่ม **Start Bot** และ **Stop Bot** ตาม [ขั้น DesktopControls](INSTALL-FROM-LINK.md) แล้วแจ้งว่าบอทหยุดอยู่และจะเริ่มใหม่เมื่อเจ้าของกด Start เอง
