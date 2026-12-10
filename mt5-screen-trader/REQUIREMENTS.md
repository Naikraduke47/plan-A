# เครื่องใหม่ต้องเตรียมอะไรบ้าง

ถ้าเริ่มจากลิงก์ GitHub ให้ใช้ [ติดตั้งจากลิงก์ด้วยคำขอเดียว](INSTALL-FROM-LINK.md) เอเจนต์จะตรวจรายการด้านล่างและติดตั้งส่วนที่ขาดให้

สำหรับเจ้าของเครื่อง Windows ที่เพิ่งติดตั้ง Codex หรือ Claude Code และต้องการให้เอเจนต์ติดตั้ง MT5 Screen Trader ให้ ใช้เอเจนต์ตัวใดตัวหนึ่งบนเครื่องที่จะรัน MT5 ขั้นติดตั้งจบเมื่อซ้อมฟอร์มเดโมและรับข้อความทดสอบจาก TradingView ได้

## 1. เตรียมให้พร้อมก่อนรันตัวติดตั้ง

| เตรียมอะไร | ตรวจอย่างไรว่าพร้อม |
|---|---|
| Windows x64 พร้อม PowerShell | ใช้ PowerShell ฝั่ง Windows ภายใต้ผู้ใช้ที่จะเปิด MT5 และรันตัวรับ บอตต้องเข้าถึงเดสก์ท็อป Windows ในเซสชันเดียวกันสำหรับการซ้อมฟอร์ม วิธีเริ่มที่ง่ายที่สุดคือเปิดเอเจนต์ฝั่ง Windows ในโฟลเดอร์โปรเจกต์ หากใช้เอเจนต์ผ่าน WSL ให้ใช้ PowerShell และ Python ฝั่ง Windows สำหรับคำสั่งในคู่มือนี้ |
| Codex **หรือ** Claude Code | เปิดโฟลเดอร์ที่แตก ZIP ในแอป Codex หรือเริ่ม CLI จากโฟลเดอร์นั้นด้วย `codex` หรือ `claude` ตรวจว่าใช้ CLI ได้ด้วย `codex --version` หรือ `claude --version` ตามตัวที่เลือก แล้วลงชื่อเข้าตามช่องทางของบริการ ทดลองให้เอเจนต์อ่านไฟล์และเรียก PowerShell ได้ เมื่อระบบขอสิทธิ์เขียน ให้ตรวจว่าเป็นงานติดตั้งใน `%LOCALAPPDATA%\MT5ScreenTrader` หลังติดตั้ง Python เป็นตัวรันบอตเอง [Codex บน Windows](https://learn.chatgpt.com/docs/windows/windows-sandbox) · [Claude Code บน Windows](https://code.claude.com/docs/en/setup) |
| CPython **3.14.x รุ่นมาตรฐาน x64** พร้อมคำสั่ง `py.exe` | ลง Python สำหรับ Windows ให้ใช้งาน `py -3.14` ได้ เลือกรุ่น x64 แบบปกติเพื่อให้ตรงกับแพ็กเกจใน ZIP เปิด PowerShell ใหม่หลังติดตั้ง แล้วตรวจด้วยคำสั่งด้านล่าง [คู่มือ Python บน Windows](https://docs.python.org/3.14/using/windows.html) |
| ZIP ติดตั้งที่แตกทั้งชุด หรือโฟลเดอร์ซอร์ส | วางในโฟลเดอร์ถาวรของผู้ใช้ ต้องเห็น `setup-windows.ps1` และ `requirements-windows.txt` อยู่ด้วยกัน ZIP มีแพ็กเกจ Python พร้อมติดตั้ง 7 ไฟล์ใน `wheels\` เตรียมตัวติดตั้ง Python, MT5 และ ngrok แยกต่างหาก หากใช้ซอร์สที่ไม่มีโฟลเดอร์นี้ ให้เตรียมอินเทอร์เน็ตสำหรับดาวน์โหลดแพ็กเกจตาม [รายการรุ่นที่กำหนด](requirements-windows.txt) |

เปิดเอเจนต์จากโฟลเดอร์โปรเจกต์เพื่อให้ Codex อ่าน [AGENTS.md](AGENTS.md) ส่วน [CLAUDE.md](CLAUDE.md) นำเข้ากติกาไฟล์เดียวกันให้ Claude Code รวมถึงรุ่นที่ยังอ่าน `AGENTS.md` โดยตรงไม่ได้ การติดตั้งจาก ZIP ใช้ PowerShell ได้เลย หากจะดึงซอร์สด้วย `git clone` จึงค่อยเตรียม Git [วิธีนำเข้ากติกาใน Claude Code](https://code.claude.com/docs/en/memory#share-one-file-with-other-coding-tools)

จาก PowerShell ในโฟลเดอร์ที่แตก ZIP ให้ตรวจทีละบรรทัดก่อนติดตั้ง

```powershell
Get-Location
Test-Path -LiteralPath .\setup-windows.ps1 -PathType Leaf
Get-Command py.exe
py -3.14 -c "import sys, sysconfig; print(sys.implementation.name, sys.version.split()[0], sysconfig.get_platform(), sysconfig.get_config_var('Py_GIL_DISABLED') or 0)"
Get-ChildItem -LiteralPath .\wheels -Filter *.whl -File | Measure-Object
```

**ผลที่ต้องเห็น** บรรทัดตรวจสคริปต์ขึ้น `True` บรรทัด Python ขึ้น `cpython 3.14.x win-amd64 0` โดย x เป็นเลขรุ่นย่อย สำหรับ ZIP ให้เห็น `Count = 7` ถ้าไฟล์ไม่ครบให้แตกใหม่ทั้งชุด ส่วนผู้ติดตั้งจากซอร์สที่ไม่มี `wheels` ให้ข้ามบรรทัดสุดท้าย

## 2. เตรียมบัญชีและโปรแกรมสำหรับทดสอบบนเครื่องนั้น

| ใช้เมื่อ | เจ้าของเครื่องต้องเตรียม | เกณฑ์พร้อม |
|---|---|---|
| ซ้อมฟอร์มซื้อและขาย | ดาวน์โหลด MT5 Desktop สำหรับ Windows จากเว็บไซต์หรือพอร์ทัลทางการของโบรกเกอร์ ตั้งภาษาอังกฤษ และเตรียมบัญชี **เดโมแบบ Hedging** ที่มีสิทธิ์เทรดบน `CastleMarket-Server` | ลงชื่อเข้า MT5 แล้วเปิดกราฟ `GOLD` ให้ระบุเลขบัญชีเดโมและพาธเต็มของ `terminal64.exe` ได้ เพื่อใส่ลงไฟล์ส่วนตัวที่ตัวติดตั้งสร้าง |
| ตรวจฟอร์มกับราคาขณะนั้น | เดสก์ท็อป Windows ที่เปิดอยู่ในเซสชันเดียวกับ MT5 | คงหน้าต่าง MT5 ไว้โดยไม่ย่อ ปิดกล่องโต้ตอบที่ค้าง รอให้ราคา GOLD ขยับ และตรวจว่าไม่มีสถานะหรือคำสั่ง GOLD ค้างบนบัญชีเดโมนั้น หากมี ให้เลื่อนการซ้อมและเก็บไม้เดิมไว้ |
| เปิดทางรับข้อความจากอินเทอร์เน็ต | บัญชี ngrok และโปรแกรม `ngrok.exe` ที่ PowerShell เรียกได้ เจ้าของตั้งค่า authtoken ในเครื่องด้วยช่องทางส่วนตัว | `ngrok version` แสดงรุ่น และเมื่อเปิดตัวรับแล้ว ngrok สร้างที่อยู่ HTTPS ได้ เครือข่ายต้องอนุญาตให้เครื่องเชื่อมออกไปยัง ngrok และโบรกเกอร์ [ติดตั้ง ngrok สำหรับ Windows](https://ngrok.com/download/windows) |
| ส่ง Alert ทดสอบ | บัญชี TradingView ที่ใช้ **Webhook notifications** ได้ เปิดการยืนยันตัวตนสองขั้นตอน (2FA) และสร้าง Alert ได้อย่างน้อยหนึ่งรายการ | เปิดหน้าสร้าง Alert แล้วเลือก **Notifications → Webhook URL** ได้ ใช้ Price Alert สำหรับ `TEST` ส่วนการทดสอบ PlanB ต้องมีสิทธิ์ใช้อินดิเคเตอร์ของเจ้าของสัญญาณเพิ่ม [วิธีตั้ง Webhook](https://www.tradingview.com/support/solutions/43000529348-how-to-configure-webhook-alerts/) · [ตรวจสิทธิ์ตามแพ็กเกจ](https://www.tradingview.com/pricing/) |

ตั้งนาฬิกา Windows ให้ตรงเวลา เปิดเครื่องและเครือข่ายไว้ระหว่างรับ Alert หากกำลังย้ายจากเครื่องเดิม ให้แยกช่วงเตรียมออกจากช่วงเปลี่ยน Webhook และใช้ตัวส่งออเดอร์เพียงเครื่องเดียวต่อบัญชี [ขั้นตอนสลับเครื่อง](WINDOWS-CUTOVER.md)

**ตรวจพอร์ตในเครื่อง** ตัวรับใช้ `127.0.0.1:8765` และ ngrok ใช้ `127.0.0.1:4040` ตรวจด้วยคำสั่งด้านล่าง เครื่องใหม่ปกติจะแสดงผลว่าง ถ้ามีรายการ ให้ตรวจเจ้าของโปรเซสก่อนเปิดบริการ ตัวรับใช้ HTTPS สาธารณะของ ngrok จึงใช้ได้โดยไม่ต้องเปิดพอร์ตขาเข้าที่เราเตอร์

```powershell
Get-NetTCPConnection -State Listen -LocalPort 8765,4040 -ErrorAction SilentlyContinue |
    Select-Object LocalPort, OwningProcess
```

## 3. ให้เอเจนต์ติดตั้งและรายงานผล

คัดลอกข้อความนี้ได้ทั้งใน Codex และ Claude Code

> อ่าน REQUIREMENTS.md และ AGENT-INSTALL.md ในโฟลเดอร์นี้ ตรวจเครื่อง Windows ตามรายการแล้วบอกสิ่งที่ขาด ติดตั้งส่วนที่ทำได้ ฉันจะลงชื่อเข้า MT5, ngrok และ TradingView เอง ให้ซ้อม BUY และ SELL แบบ preview ซึ่งเปิดและตรวจฟอร์มอย่างเดียว พอตัวรับพร้อมใน record-only ให้บอกฉันเพื่อส่ง TEST จาก TradingView แล้วช่วยเทียบผลจากบันทึก รายงานว่าขั้นไหนผ่าน ขั้นไหนยังรอ พร้อมหลักฐานที่ปิดข้อมูลส่วนตัวแล้ว

ให้เอเจนต์เริ่มด้วย `.\setup-windows.ps1` สคริปต์จะสร้างสภาพแวดล้อม Python ส่วนตัวใน `%LOCALAPPDATA%\MT5ScreenTrader\venv` ลงแพ็กเกจทั้งเจ็ด ตรวจความเข้ากันได้ และรันชุดทดสอบ หาก PowerShell ปฏิเสธการรันสคริปต์ ให้ตรวจ `Get-ExecutionPolicy -List` และใช้วิธีเปิดใช้สคริปต์ที่ผู้ดูแลเครื่องอนุญาต [นโยบายการรันสคริปต์ PowerShell](https://learn.microsoft.com/powershell/module/microsoft.powershell.core/about/about_execution_policies)

หากเอเจนต์เข้าถึงหน้าต่าง MT5 ไม่ได้ ให้เจ้าของรันขั้นตรวจฟอร์มจาก PowerShell ในเดสก์ท็อปเดียวกับ MT5 หลังเปิดตัวรับด้วย `.\start-receiver.ps1` ให้ตรวจ `http://127.0.0.1:8765/healthz` อีกครั้งจาก PowerShell ปกติเมื่อเอเจนต์จบคำสั่งแล้ว หากข้อจำกัดของเอเจนต์ทำให้โปรเซสเบื้องหลังหยุด เจ้าของเปิดด้วยสคริปต์เดิมจาก PowerShell ปกติแล้วตรวจซ้ำได้ [การทำงานเบื้องหลังใน Codex บน Windows](https://learn.chatgpt.com/docs/windows/windows-sandbox)

จาก PowerShell หน้าต่างใหม่ ให้ตรวจสถานะตัวรับหลังจบคำสั่งเปิดบริการ

```powershell
Invoke-RestMethod 'http://127.0.0.1:8765/healthz' |
    Select-Object service, result, mode, planb_text
```

- **ติดตั้งไฟล์ผ่าน** เห็น `OK` และ `Environment checked` จากสคริปต์ จากนั้นเจ้าของระบุเลขบัญชีและพาธ MT5 ใน `%LOCALAPPDATA%\MT5ScreenTrader\demo-target.json` รหัสผ่าน โทเคน และ URL ส่วนตัวให้เก็บในเครื่องหรือบริการของเจ้าของ
- **ฟอร์มผ่าน** เครื่องใหม่แสดง `previewed` ครบ BUY และ SELL และตรวจว่าไม่มีดีลเพิ่ม
- **รับ Alert ผ่าน** เครื่องใหม่ตอบ `mode = record-only` และ `planb_text = observe` แล้วพบรหัส `tv-test-…` เดียวกันทั้งใน Alert Log และรายการ `recorded` บนเครื่อง ทำตามคำสั่งใน [คู่มือติดตั้งทีละขั้น](AGENT-INSTALL.md) ข้อความ PlanB ในรุ่นนี้บันทึกอย่างเดียว
