# ผลตรวจ Mac เทียบ Windows วันที่ 17 ธันวาคม 2026

ตรวจตาม [แผน 01–22](../MAC-WINDOWS-PARITY.md) ในสาขา `mac-parity-22` สถานะ **ผ่านจำลอง 21 หัวข้อ ยังไม่ได้ตรวจรับจริงข้อ 15** ข้อที่ผ่านจำลองยังมีรายการตรวจบนเครื่องจริงตามคอลัมน์สุดท้าย ห้ามใช้รายงานนี้รับรองการซื้อขายหรือเผยแพร่

- ตรวจ GitHub main อีกครั้งแล้วตรงกับฐาน [fde4897](https://github.com/Naikraduke47/plan-A/commit/fde4897f949246f0ebd5f74f843b36fa38d09dc1) รุ่น Windows คือ [fdc0b69](https://github.com/Naikraduke47/plan-A/commit/fdc0b6930e1a90b7b761672248b342535f682d44) ระหว่างสองคอมมิตนี้ไม่มีส่วนต่างใน `installer` หรือ `mt5-screen-trader`
- เริ่มสาขาใหม่จาก main ดังกล่าว รวมงานเดิม `47080db` ที่ `b33f05f` เก็บการแก้ร่วมแยกใน `7623e08` และโค้ด Mac ใน `3c14bfd` เก็บสำเนาเดิมที่ `1b698db` และแอป Desktop ของผู้ใช้ไว้ตามเดิม
- Apple Silicon arm64 บน macOS 27.2.1 ทดสอบ PySide6 6.10.2 แบบ offscreen และ Python Windows x64 ใน Wine ของ MetaQuotes ด้วยโฟลเดอร์ผู้ใช้และ prefix ทดสอบแยก ไม่มีบัญชีโบรกเกอร์ ยังไม่ได้ทดสอบด้วยเครื่อง Intel
- ชุดก่อนปรับกับฐานใหม่พบปัญหาการอ่านฟิลด์บัญชี 3 จุด แก้แล้วตรวจซ้ำ ชุดสุดท้าย `macos/check.py` ผ่าน 309 ล้มเหลว 0 แบ่งเป็น Wine 273 ตัวรับ loopback 1 และ Mac 35 อีก 4 กรณีที่เรียก PowerShell ถูกคัดออกก่อนโหลด ดูชื่อด้านล่าง ชุด `macos/test_core.py` และการตรวจ ZIP ด้วย `macos/package_core.py` ผ่าน 29 ข้อต่อรอบ มีข้อซ้ำกับชุด Wine จึงไม่นำมาบวกเพิ่ม
- ไม่ได้เปิดบอทจริงหรือเข้าบัญชีของผู้ใช้ ไม่ได้เปลี่ยนเสียง Alert หรือการตั้งค่า TradingView ไม่ได้เปิด ngrok หรือส่งคำสั่งซื้อขายจริงหรือเดโม จึงไม่มีไม้จากรอบนี้และไม่ได้ยืนยัน Trade หรือสถานะบอทเดิม ตัวรับทดสอบปิดแล้ว ตรวจหลังจบไม่พบผู้ฟังพอร์ต 8765 และ 4040

| ข้อ | ผล Windows ที่อ้างอิง | ผล Mac | หลักฐาน | สิ่งที่ยังขาด |
|---|---|---|---|---|
| 01 | เตรียมเครื่อง สร้างไอคอน เปิดแบบหยุด | ผ่านจำลอง | test_updates.InstallTest ตรวจติดตั้งใหม่ อัปเกรด และเก็บโปรไฟล์ ตรวจชุดไฟล์และ DMG ในเครื่อง | ติดตั้งในเครื่องเปล่า อัปเกรดจริง และเปิดหลังรีบูต |
| 02 | เริ่มที่นี่ → บัญชี MT5 → TradingView → อัปเดต เข้าถึงปุ่มหลัก | ผ่านจำลอง | test_panel_mac ตรวจแท็บ สถานะหยุด และการเลื่อนเมื่อหน้าต่าง 620 × 650 | ตรวจจอจริงและการย่อขยาย |
| 03 | ผูกเดโมครั้งแรก ตรวจบัญชีและสิทธิ์ซ้ำ | ผ่านจำลอง | test_first_run, test_bot_status, test_bridge ตรวจการป้องกันผูกทับและเงื่อนไขก่อนเริ่ม | ตรวจบัญชีเดโมจริงพร้อมภาษาอังกฤษ Hedging และ GOLD |
| 04 | บัญชีปัจจุบันและ Navigator กรองเลขท้าย เปิดดูประวัติได้ | ผ่านจำลอง | test_mac_accounts ใช้ SysTreeView32 ที่สร้างใน Wine และรายการจำลอง ตรวจเซิร์ฟเวอร์ origin.txt ชนิดไม่ทราบ ซ่อน Navigator แหล่งข้อมูลซ้ำและเลขท้ายชนกัน | ตรวจโครงสร้าง Navigator จริงของ MT5 และประวัติของเครื่องทดสอบ |
| 05 | ยืนยันสลับใน MT5 ตัวเดิมเมื่อหยุด | ผ่านจำลอง | test_mac_accounts, test_panel_mac จำลอง A → B → A กดยกเลิก กดซ้ำ เปลี่ยนโปรเซส หมดเวลา ไม่มีรหัส และผล API ขัดกับหน้าจอ ตรวจ login ครั้งเดียวต่อการยืนยันและห้าม order_send | ให้เจ้าของยืนยันเดโม A และ B จริง ตรวจ Trade กับ History และสิทธิ์หลังสลับ |
| 06 | เริ่มเอง ยืนยันเงินจริงทุกครั้ง เปลี่ยนบัญชีแล้วหยุด | ผ่านจำลอง | test_session_start, test_bridge, test_panel_mac ทดสอบปฏิเสธ หมดเวลา สลับระหว่างรอและหยุดเมื่อขาดการติดต่อ | ตรวจการหยุดกับเดโมเท่านั้น บัญชีเงินจริงใช้ข้อมูลจำลองเสมอ |
| 07 | ซ้อม BUY, SELL, BUY STOP, SELL STOP แล้วปิด | ผ่านจำลอง | test_castle_preview, test_bridge.PreviewSafety, test_desktop_pending ตรวจราคาเก่า ตลาดปิด ใกล้ปิด M3 ปุ่มผิดและ Option ค้าง | ตรวจทั้งสี่ฟอร์มจริงและเทียบประวัติก่อนหลัง |
| 08 | รับ TEST เฉพาะรอบ แยกจากผลเทรด | ผ่านจำลอง | test_receiver ส่ง HTTP ในเครื่อง ตรวจแหล่งที่มา รหัสซ้ำและรหัสเก่า ตรวจปิดตัวรับ test_tunnel กับ test_bridge ตรวจพอร์ต URL และโปรเซส | Chrome, TradingView, Keychain และ ngrok จริง |
| 09 | JSON และ PlanB ใช้ล็อตจากสัญญาณ | ผ่านจำลอง | test_entry_price, test_planb, test_terminal_ready และ test_desktop_recheck ตรวจรูปแบบ ล็อต ราคา เวลา และเหตุผลที่ข้าม | เทียบข้อกำหนดล็อตและมาร์จินกับโบรกเกอร์เดโม |
| 10 | สัญญาณใหม่หลายไม้ได้ เหตุการณ์ซ้ำไม่เปิดเพิ่ม | ผ่านจำลอง | test_desktop_worker, test_desktop_recheck ครบ 19 กรณี รวม JSON กับ PlanB ส่งพร้อมกัน 12 ครั้ง เข้าคิว 1 ซ้ำ 11 และ PREP ที่มีหรือไม่มี Ref-ID | ตรวจหลายไม้ร่วมกับไม้มือในเดโม |
| 11 | หมดอายุเมื่อปิดแท่ง M3 และแยกจาก CANCEL | ผ่านจำลอง | test_planb_demo_check ข้ามเที่ยงคืน test_trading_clock เวลาเพี้ยนและตื่นจากพัก test_desktop_pending แยกหมดอายุกับยกเลิก | เทียบเวลาจริงกับเซิร์ฟเวอร์และผล History |
| 12 | CANCEL และ BREAKEVEN เฉพาะรอบ บัญชี และไม้บอทที่ยืนยันได้ | ผ่านจำลอง | test_portable_policy, test_desktop_recheck และ test_panel_mac ตรวจคำสั่งเก่า สิทธิ์ Ref-ID ราคาเปิด TP และผลตอบกลับหาย ห้ามส่งซ้ำ | ตรวจสัญญาณอินดิเคเตอร์จริงและเลขไม้บนเดโมแยกจากตัวช่วยติดตั้ง |
| 13 | ประวัติแยกบัญชี ตรวจผลค้างก่อนทำต่อ | ผ่านจำลอง | test_panel, test_bot_status, test_panel_mac ล้างข้อมูลเก่าและปิดปุ่มสลับเมื่อมีผลค้าง | ตรวจการกู้คืนจากผลไม่ชัดเจนบนเดโม |
| 14 | ตรวจ Release และให้เจ้าของเลือกติดตั้ง | ผ่านจำลอง | test_updates ตรวจ arm64, x86_64, Universal รุ่นเก่า ไม่มีรุ่น EXE ขนาด SHA-256 และผลตรวจลายเซ็นจำลอง | Developer ID, notarization, Gatekeeper และ Release จริงบนทั้งสองสถาปัตยกรรม |
| 15 | ซ้อม → TEST → เดโมตามสิทธิ์ → หยุด | ยังไม่ได้ตรวจ | test_demo และ test_agent_demo ตรวจลำดับตัวช่วยด้วยข้อมูลจำลอง ตัวรับ loopback ปิดแล้ว | ต้องได้รับอนุญาตแยกก่อนทดสอบบนเครื่องจริง ห้ามใช้ผลเดโมของรุ่นก่อนรับรองรุ่นนี้ |
| 16 | ZIP และตัวติดตั้งถาวร ซ่อม ถอน ติดตั้งกลับ | ผ่านจำลอง | test_updates.DistributionTest ตรวจชื่อไทย ช่องว่าง ไอคอนเดียว งานชน ไฟล์ขาด ลิงก์ ไฟล์แก้เอง การติดตั้งสะดุดและการย้อนกลับ ตรวจ DMG หลังถอดและตัวถอนจริงในบ้านจำลอง | ตรวจ Finder, Gatekeeper เครื่องเปล่า การดาวน์โหลดส่วนประกอบจริง และสิทธิ์ Desktop |
| 17 | เริ่มที่นี่เจ็ดขั้น กลับมาทำต่อหรือข้ามได้ | ผ่านจำลอง | test_panel_mac, test_guided_mac, test_setup_panel ตรวจแท็บ ผลแยกบัญชีและเวลา 24 ชั่วโมง การข้าม การยกเลิก และล็อกงานซ้อน | ทดสอบการตั้งค่าตั้งแต่ต้นกับเจ้าของเครื่องจริง |
| 18 | ตรวจระบบแยกราคา สิทธิ์ API เดโม และ Webhook | ผ่านจำลอง | test_guided_mac ตรวจการตอบเวลาและการแยกสิทธิ์ออกจากราคา test_panel_mac ตรวจรายงานที่คัดลอกและผลล่าช้า test_tunnel ตรวจ token และพอร์ต | ตรวจ MT5, Keychain, ngrok, การพักเครื่องและสิทธิ์จริง |
| 19 | ซ้อมรวมและแยกรายฟอร์ม | ผ่านจำลอง | test_guided_mac จำลองผ่าน 3/4 แล้วสะดุด ตรวจบัญชีเดิมและผลหมดอายุ test_castle_preview ตรวจ Trade กับ History และการปิดฟอร์ม | ซ้อมแบบรายฟอร์มและรวมบน MT5 จริง |
| 20 | เดโมหนึ่งไม้ เริ่มปิดหลัง 15 วินาที ปิดก่อนเวลาได้ | ผ่านจำลอง | test_guided_mac จาก WSGI ถึง SQLite และตัวทำงาน ตรวจ 7 บรรทัด TEST ใช้ครั้งเดียว ปิดตรงไม้ หลักฐาน CLOSED และ PASS 1/1 ร่วมกับ test_agent_demo และ test_bridge | ต้องได้รับอนุญาตให้ทดลองเดโมจากแผงหนึ่งไม้ และตรวจเวลา Trade กับ History จริง |
| 21 | ราคาเข้า BUY และ SELL ไม่เกิน 150 จุด | ผ่านจำลอง | test_guided_mac, test_entry_price, test_desktop_recheck ตรวจราคาเป็นคุณ 149/150/151 จุด ราคาเปลี่ยนก่อนคลิก JSON ที่ไม่มี Entry และปฏิเสธเมื่อบังคับ Entry | ตรวจขนาด point และราคาสดของโบรกเกอร์ในเดโม |
| 22 | แยกผลเข้าไม้ล่าสุด ไม้สำเร็จ และปัญหาระบบ | ผ่านจำลอง | test_panel, test_bot_status, test_panel_mac ตรวจ 151/150 เหตุผล ประวัติย้อนหลัง รอบใหม่ การสลับบัญชี และสถานะอุโมงค์ | เทียบหน้าจอและประวัติ MT5 จริงกับสัญญาณของรอบนั้น |

## หลักฐานและขอบเขต

- ทดสอบเดโมผ่านแผงด้วยตัวจำลองที่ใช้ตัวแยกข้อความ ตัวรับและฐานข้อมูลจริงในพื้นที่ชั่วคราว กรณีสำเร็จเรียกส่ง 1 ครั้ง ปิด 1 ครั้ง ใช้ TEST เดิมซ้ำไม่ได้ ตัวนับเริ่มหลังตรงดีลและสถานะเปิดเท่านั้น ที่ 14.99 วินาทีปิด 0 ครั้ง ที่ 15 วินาทีแม้กดปิดพร้อมกันรวม 1 ครั้ง กดก่อนเวลาแล้วผลหายไม่ลองใหม่ เมื่อ SL/TP ปิดก่อนสั่งปิด 0 ครั้ง ตรวจกรณีปิดบางส่วน ดีลผิด ไม้อื่นแทรก และขาดหลักฐานแยกกัน CLI เดิมตรวจการส่งต่อโหมดแยกต่างหาก ไม่มีการเรียก CLI ซ้ำกับแผง
- ทดสอบตรรกะ Windows ของ test_setup_panel ทั้ง 24 กรณีใน Wine แทนส่วน import ของ Tk และ pywinauto ด้วยตัวจำลอง ไม่สร้างหน้าต่าง Windows จริง ทดสอบ test_desktop_recheck ครบ 19 กรณีและ test_portable_policy โดยไม่ลดเงื่อนไข
- ข้ามเฉพาะ `test_panel.test_offline_shortcut_migration_preserves_unrelated_links` และสามกรณีของ `test_first_run_button` ได้แก่ `test_cancel_without_webhook_keeps_fresh_install_stopped`, `test_newer_stop_request_prevents_delayed_start` และ `test_confirmation_from_prior_failed_start_ends_before_trading` ตรวจพฤติกรรมเทียบด้วย test_updates, test_panel_mac และ test_bridge บน Mac ไม่มีการรัน PowerShell หรือชุด installer/test_windows.py
- ตรวจ DMG อ่านอย่างเดียวด้วย hdiutil และ codesign ตรวจไฟล์ตรงกับรายการ 63 ไฟล์ ทั้งสอง .command เปิดรันได้ และ lipo พบ x86_64 กับ arm64 ใช้ runtime ทดสอบที่เตรียมไว้แทนดาวน์โหลดใหม่ หลังถอด DMG เปิดแผง Qt จากสำเนาติดตั้งโดยจำลองการเปิด Wine ตรวจ 4 แท็บ 7 ขั้น จากนั้นเรียก Uninstall Bot.command ในบ้านจำลองและตรวจว่าโฟลเดอร์รุ่นกับไอคอนหายไป การทดสอบครั้งแรกพบปัญหาจากการใช้ MagicMock เป็นเมธอดบนคลาส Qt และพบโฟลเดอร์ include ว่างค้างอยู่ แก้ด้วยตัวจำลองเมธอดธรรมดาและบันทึกรายการโฟลเดอร์ที่สร้างก่อนทดสอบผ่านซ้ำ
- SHA-256 ของ DMG ทดสอบในเครื่อง `0d9a60711edd9517cde4a3d17b42f1ca6999dc6d590faf41baddb35f517f3ac4` ลงลายเซ็น ad hoc ยังไม่มี Developer ID หรือ notarization และไม่ได้ส่งขึ้น GitHub

## ไฟล์ที่ต่างจาก origin/main

- `Uninstall Bot.command`
- `macos/CORE.md`
- `macos/Installer.m`
- `macos/PARITY-REPORT.md`
- `macos/README.md`
- `macos/account_table.py`
- `macos/bridge.py`
- `macos/build_installer.py`
- `macos/demo.py`
- `macos/distribution.py`
- `macos/install.py`
- `macos/mac_accounts.py`
- `macos/mac_service.py`
- `macos/panel.py`
- `macos/payload.txt`
- `macos/runtime.py`
- `macos/setup.py`
- `macos/setup_guide.py`
- `macos/test_bridge.py`
- `macos/test_guided_mac.py`
- `macos/test_mac_accounts.py`
- `macos/test_panel_mac.py`
- `macos/test_receiver.py`
- `macos/test_updates.py`
- `macos/tests_wine.py`
- `macos/timed_demo.py`
- `macos/uninstall.py`
- `macos/wine_controls.py`
- `macos/wine_navigator.py`
- `macos/wine_profile.py`
- `mt5-screen-trader/agent_demo.py`
- `mt5-screen-trader/planb_order_once.py`
- `mt5-screen-trader/preview_orders.py`
- `mt5-screen-trader/self_service.py`
