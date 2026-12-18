"""Daily start prerequisites shared by the native panel and Wine bridge."""


def next_step(progress, real, configured):
    fresh = progress.get("fresh", ())
    if "system" not in fresh:
        return "ตรวจระบบและราคาทองคำสำหรับบัญชีนี้ก่อนเริ่ม", "ตรวจระบบ"
    if not real and progress.get("count") != 4:
        return "ซ้อมให้ครบ 4 แบบใน 24 ชม. โดยไม่ส่งคำสั่ง", "ไปซ้อม"
    if not configured:
        return "ตั้งค่าการรับสัญญาณ แล้วส่งข้อความทดสอบ", "ไปที่ TradingView"
    if not progress.get("tested") and progress.get("previous"):
        return "พบ TEST เก่าในเครื่อง • ทดสอบใหม่เพื่อยืนยันบัญชี รุ่น และ Webhook นี้", "ไปที่ TradingView"
    if not progress.get("tested"):
        return "ยังไม่ได้รับ TEST สำหรับบัญชีและ Webhook นี้ในรุ่นนี้", "ไปที่ TradingView"
    return None
