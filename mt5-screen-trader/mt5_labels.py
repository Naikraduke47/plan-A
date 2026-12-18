"""Exact MT5 captions. Never infer a side, account type or result from a partial match."""
import re

KINDS = {"Demo Account": "demo", "Real Account": "real",
         "บัญชีทดลอง": "demo", "บัญชีเดโม": "demo", "บัญชีจริง": "real", "บัญชีเงินจริง": "real"}
HEDGES = ("Hedge", "เฮดจ์", "เฮดจิ้ง")
ACCOUNT = re.compile(r"^([1-9][0-9]{0,17}) - ([^:]+): (" + "|".join(map(re.escape, KINDS)) + r") - ")
ORDER = ("Order", "คำสั่ง", "คำสั่งซื้อขาย", "ออเดอร์")
TOOLBOX = ("Toolbox", "กล่องเครื่องมือ")
SPECIFIED = ("Specified", "ระบุ", "กำหนด", "ระบุเวลา", "กำหนดเวลา")
OK = ("OK", "ตกลง")
DONE = ("Done", "สำเร็จ", "เสร็จสิ้น", "เรียบร้อย", "ดำเนินการแล้ว")
BUTTONS = {
    11116: ("Market Execution", "ดำเนินการตามราคาตลาด", "การดำเนินการตามราคาตลาด", "ดำเนินการที่ราคาตลาด"),
    11118: ("Stop Order", "คำสั่ง Stop", "คำสั่งหยุด", "คำสั่งสต็อป"),
    10408: ("Buy by Market", "ซื้อตามราคาตลาด", "ซื้อที่ราคาตลาด", "ซื้อด้วยราคาตลาด"),
    10409: ("Sell by Market", "ขายตามราคาตลาด", "ขายที่ราคาตลาด", "ขายด้วยราคาตลาด"),
    11135: ("Buy", "ซื้อ"),
    11134: ("Sell", "ขาย"),
    10400: ("Delete", "ลบ"),
}


def hedge(text):
    return text.startswith(tuple(name + " - " for name in HEDGES))


def button_caption(cid, raw):
    return raw.replace("&", "") in BUTTONS.get(cid, ())


def expiration(items):
    matches = [item for item in items if item in SPECIFIED]
    if len(matches) != 1:
        raise ValueError("ไม่พบตัวเลือกระบุเวลาหมดอายุที่ตรงกันเพียงรายการเดียว")
    return matches[0]


def order_caption(title, suffix):
    return any(title == name + ": " + suffix for name in ORDER)


def points(text):
    match = re.match(r"^([0-9]+|[0-9]{1,3}(?:,[0-9]{3})+|[0-9]{1,3}(?: [0-9]{3})+)"
                     r"\s+(?:points?|จุด)(?=$|[\s,(])", text.strip().replace("\xa0", " "))
    return int(match[1].replace(",", "").replace(" ", "")) if match else None


def close_caption(caption, ticket, side, volume):
    localized = {"BUY":"ซื้อ", "SELL":"ขาย"}[side]
    trade = rf"#{int(ticket)}\s+(?:{side}|{localized})\s+{re.escape(volume)}\s+GOLD\b"
    text = caption.replace("&", "").strip()
    return bool(re.fullmatch(rf"(?:Close\s+{trade}.*\bby Market|"
                             rf"ปิด\s+{trade}.*\s(?:ตาม|ที่|ด้วย)ราคาตลาด)", text, re.I))
