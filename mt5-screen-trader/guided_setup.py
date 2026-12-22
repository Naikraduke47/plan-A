"""Windows onboarding and tools inside the one desktop panel."""
import queue
import time
import tkinter as tk
from tkinter import messagebox

from setup_history import test_proof, windows_receipt
from self_service import (FORMS, PASS, WAIT, FIX, DemoNotReady, Progress, demo_once, diagnostics,
                          rehearse, safe_report, stamp, stopped)

INK, BLUE, PALE = "#10384b", "#006c77", "#e9f5f5"
COLORS = {PASS: "#00674f", WAIT: "#805200", FIX: "#a4242f"}
FONT = "Leelawadee UI"


class SetupGuide:
    def __init__(self, panel, state, width):
        self.p, self.state, self.wrap = panel, state, width - 100
        self.history = Progress(state, panel.parent.s.terminal.identity)
        self.events = queue.SimpleQueue()
        self.results = []
        self.checked = self.active = self.event = self.buy = None
        self.last_health = panel.parent.s.health
        self.job_identity = ""
        self.done = False
        self.finishing = False
        self.clicked = False
        self.ticket = None

    def show(self, key):
        if key == "time":
            return self.p.parent.fix_time()
        self.p.tabs.select(self.p.hosts[key])
        self.p.pages[self.p.tabs.index("current")][0].yview_moveto(0)

    def line(self, box, text="", bold=False):
        widget = tk.Label(box, text=text, font=(FONT, 12, "bold" if bold else "normal"),
                          anchor="w", justify="left", wraplength=self.wrap, fg=INK, bg="white")
        widget.pack(fill="x", pady=3)
        return widget

    def button(self, box, text, command, primary=False):
        widget = tk.Button(box, text=text, command=command, relief="flat", cursor="hand2",
                           fg="white" if primary else BLUE, bg=BLUE if primary else PALE,
                           font=(FONT, 11, "bold"), wraplength=self.wrap, justify="left")
        widget.pack(fill="x", pady=3)
        return widget

    def build(self, page):
        f = page("guide", " เริ่มที่นี่ ")
        self.line(f, "ตั้งค่าครั้งแรก • กดแต่ละขั้นเพื่อทำต่อ", True)
        self.steps = []
        for key in ("check", "account", "check", "forms", "tv", "tv", "demo"):
            b = self.button(f, "", lambda tab=key: self.show(tab))
            b.configure(anchor="w", padx=10)
            self.steps.append(b)
        self.line(f, "จำผลข้ามรุ่นตามบัญชีและ Webhook • ใช้ TEST ใหม่เมื่อทดสอบเดโมหนึ่งไม้ "
                     "ขั้น 7 เลือกข้ามได้ บอทจะยังหยุดอยู่")
        self.button(f, "เสร็จสิ้น • กลับหน้าหลัก", self.complete, True)
        f = page("check", " ตรวจระบบ ")
        self.button(f, "ตรวจระบบอีกครั้ง", self.check, True)
        self.info = self.line(f, "ตรวจ MT5 ที่เปิดอยู่และเวลาเครื่อง โดยไม่เปิดตัวรับหรือส่งคำสั่ง")
        self.rows = tk.Frame(f, bg="white")
        self.rows.pack(fill="x")
        self.line(f, "กดที่ผลตรวจเพื่อไปยังหน้าที่เกี่ยวข้อง • ตรวจการอัปเดตได้ที่แท็บอัปเดต")
        tk.Label(f, textvariable=self.p.parent.update_text, bg="white", fg=INK, font=(FONT, 11)).pack()
        self.button(f, "คัดลอกรายงาน • ไม่รวมเลขบัญชี URL และโทเคน", self.copy_report)
        f = page("forms", " ซ้อมฟอร์ม ")
        self.line(f, "ซ้อมกรอกและอ่านค่ากลับใน MT5 • ไม่ส่งออเดอร์", True)
        self.line(f, "เลือกบัญชีเดโมว่างทุกสัญลักษณ์ เปิดกราฟ GOLD และปิดตัวรับทดสอบ "
                     "รอให้โปรแกรมปิดฟอร์มเอง ห้ามคลิกหรือขยับฟอร์มระหว่างซ้อม")
        self.all = self.button(f, "ซ้อมครบ 4 ฟอร์ม", lambda: self.preview(FORMS), True)
        self.line(f, "กดชื่อเพื่อซ้อมแยกทีละฟอร์ม")
        self.forms = {form: self.button(f, form, lambda label=form: self.preview((label,))) for form in FORMS}
        self.form_hint = self.line(f)
        self.button(f, "ไปตั้งค่า TradingView", lambda: self.show("tv"))
        self.reset_forms()

    def alert_example(self, box):
        card = tk.LabelFrame(box, text=" Create Alert  •  ตัวอย่างใน Chrome ", bg="#f4f8fb",
                             fg=INK, font=(FONT, 11, "bold"), padx=8, pady=3)
        card.pack(fill="x", pady=5)
        for text in ("Settings     XAUUSD  /  Price  /  Crossing  /  Once only",
                     "Message     วางข้อความ TEST หรือ BUY ที่คัดลอกจากรอบนี้",
                     "Notifications     ☑ Webhook URL     ☐ Play sound",
                     "☐ Notify in app    ☐ Show toast notification    ☐ Send email    ☐ Send plain text"):
            tk.Label(card, text=text, font=(FONT, 10), wraplength=self.wrap-20, justify="left",
                     bg="#f4f8fb", fg=INK, anchor="w").pack(fill="x")
        self.probe = self.line(box)

    def demo_link(self, box):
        self.button(box, "ไปขั้น 7 • ทดสอบเดโมหนึ่งไม้", lambda: self.show("demo"))

    def demo_page(self, page):
        f = page("demo", " เดโม ")
        self.demo_status = self.line(f, "ทดสอบรับ BUY จาก TradingView • บัญชีเดโมเท่านั้น", True)
        self.demo_hint = self.line(f)
        self.finish_button = self.button(f, "เสร็จสิ้นและปิดไม้ทดสอบ", self.close_now, True)
        self.finish_button.configure(state="disabled")
        self.copy_buy = self.button(f, "คัดลอกข้อความ BUY รอบนี้", self.copy_message)
        self.copy_buy.configure(state="disabled")
        self.cancel = self.button(f, "ยกเลิกระหว่างรอสัญญาณ", self.cancel_wait)
        self.cancel.configure(state="disabled")
        self.line(f, "ใช้เดโมที่ผูกครั้งแรกและไม่มีไม้ค้าง เปิด Toolbox แท็บ Trade ใน MT5 ภาษาไทยหรืออังกฤษ "
                     "ตรวจว่ารหัส TEST ตรงกับ Alert Log และลบ Alert ชั่วคราวนั้นก่อน")
        self.start_button = self.button(f, "ยืนยันการทดสอบ BUY 0.01 หนึ่งไม้…", self.demo, True)
        self.line(f, "เมื่อพร้อม ให้คัดลอก BUY ไปสร้าง Price Alert ใหม่บน XAUUSD แบบ Once only "
                     "ใช้ Webhook URL เดิม ช่องทางอื่นปิดทั้งหมด รวม Play sound ทำภายใน 7 นาที")
        self.line(f, "เมื่อพบไม้จะปิดให้หลัง 15 วินาที หรือกดปิดก่อนเวลาได้ อย่าปิดหน้าต่างหรือเปลี่ยนบัญชี "
                     "หากตรวจผลไม่ได้ให้ดู Trade และ History ใน MT5 ทันที ห้ามส่งซ้ำ")
        self.button(f, "ข้ามเดโมและจบการตั้งค่า", lambda: self.complete(skip=True))
        self.button(f, "เก็บงานและกลับหน้าหลัก", self.complete)

    def reset_forms(self):
        for name, button in self.forms.items():
            last = self.history.times.get(name)
            button.configure(text=name + ("   •   ผ่าน " + stamp(last) if last else "   •   ยังไม่ได้ซ้อม"))

    def sync(self, s):
        p = self.p
        if s.terminal.identity != self.history.identity:
            self.history = Progress(self.state, s.terminal.identity)
            self.reset_forms()
            self.form_hint.configure(text="")
            self.clear_checks()
            p.new_test()
        if self.last_health == "record-only" and s.health != self.last_health:
            p.new_test()
        if self.last_health != s.health and self.results:
            self.clear_checks()
        self.last_health = s.health
        h = self.history
        if p.verified_id:
            proof = test_proof(self.state, h.identity)
            if not proof or proof.identity != p.probe_scope:
                p.new_test()
        verified = p.verified_id == p.test_id and s.health == "record-only"
        self.probe.configure(text=("รับแล้ว • " if verified else "รหัสรอบนี้ • ") + p.test_id)
        ready = bool(stopped(s, h.identity, "offline") and not s.terminal.real and not p.pending and not p.api_check)
        for widget in (self.all, *self.forms.values()):
            widget.configure(state="normal" if ready else "disabled")
        self.start_button.configure(state="normal" if verified and h.rehearsed() and not p.pending
                                    and not s.terminal.real and not s.terminal.issue else "disabled")
        if not p.pending:
            hint = ("เลือกเดโมที่ผูกครั้งแรก" if s.terminal.real or s.terminal.issue else
                    "ซ้อมให้ครบ 4 ฟอร์มก่อน" if not h.rehearsed() else
                    "เปิดตัวรับ ส่ง TEST แล้วกดตรวจผลที่แท็บ TradingView" if not verified else
                    "รับ TEST แล้ว • พร้อมตรวจเดโมก่อนส่ง")
            self.demo_hint.configure(text=hint)
        else:
            self.demo_hint.configure(text="")
        checks = {r.title: r.level == PASS for r in self.results}
        receipt = windows_receipt(self.state, h)
        previous = not checks and "system" in h.times
        when = " • ตรวจล่าสุด " + stamp(h.times["system"]) if previous else ""
        labels = (
            ("ตรวจโปรแกรมและเวลาเครื่อง" + when, previous or checks.get("โปรแกรม") and checks.get("เวลาเครื่อง")),
            ("เข้าสู่ระบบ MT5 และเชื่อมเดโม", s.rows.get("บัญชีที่ตั้งไว้", (0,))[0] == 1),
            ("ตรวจบัญชี Hedging และราคา GOLD" + when, previous or checks.get("MT5") and checks.get("ราคา GOLD")),
            ("บัญชีจริงไม่ต้องซ้อม" if s.terminal.real else f"ซ้อมกรอกฟอร์ม  {sum(k in h.times for k in FORMS)}/4",
             s.terminal.real or h.rehearsed()),
            ("บันทึกโทเคน ngrok", (self.state.parent / "ngrok-token.dpapi").is_file()),
            ("ตรวจ TEST จาก TradingView" + (" • เคยผ่าน " + stamp(receipt) if receipt else ""),
             verified if s.health == "record-only" else bool(receipt)),
            ("ทดสอบเปิดและปิด BUY 0.01" + (" • ข้ามแล้ว" if "skip" in h.times else ""), "demo" in h.times),
        )
        for index, ((label, ok), b) in enumerate(zip(labels, self.steps), 1):
            b.configure(text=f"{index}    {label}    •    " + (PASS if ok else "ข้าม" if index == 7 and "skip" in h.times else WAIT),
                        fg=COLORS[PASS] if ok else BLUE)
        while not self.events.empty():
            self.handle(*self.events.get_nowait())
        if self.done and s.health == "offline" and not p.pending:
            self.done = False
            if s.mode == "stopped" and s.stop_set:
                if self.finishing:
                    try:
                        (self.state.parent / "setup-incomplete").unlink(missing_ok=True)
                    except OSError:
                        p.status.set("บันทึกการจบขั้นตอนไม่ได้ เปิดครั้งถัดไปจะแสดงคู่มืออีกครั้ง")
                        return
                p.parent.notice = ""
                p.close()
                return True

    def clear_checks(self):
        self.results = []
        self.info.configure(text="กดตรวจระบบสำหรับบัญชีปัจจุบัน")
        for child in self.rows.winfo_children():
            child.destroy()

    def submit(self, key, func, *args):
        p = self.p
        self.job_identity = self.history.identity
        p.key, p.check_after = key, None
        p.pending = p.parent.pool.submit(func, self.state, self.job_identity, *args)

    def check(self):
        p = self.p
        if p.pending or p.api_check:
            return
        self.clear_checks()
        self.info.configure(text="กำลังตรวจเวลา ราคา GOLD และส่วนประกอบ…")
        p.status.set("กำลังตรวจระบบ • ไม่มีการส่งออเดอร์")
        self.submit("diagnostics", diagnostics, p.test_id, p.test_since)

    def copy_report(self):
        if self.results:
            self.p.window.clipboard_clear()
            self.p.window.clipboard_append(safe_report(self.results, self.checked, self.history))
            self.p.status.set("คัดลอกรายงานแล้ว")

    def emit(self, event, value):
        self.events.put((event, value))

    def preview(self, forms):
        p = self.p
        s = p.parent.s
        if p.pending or p.api_check or not stopped(s, self.history.identity, "offline") or s.terminal.real:
            return
        if not self.history.save(clear=forms):
            p.status.set("เขียนประวัติไม่ได้ ตรวจสิทธิ์โฟลเดอร์ก่อนซ้อม")
            return
        self.requested, self.active = forms, None
        for label in forms:
            self.forms[label].configure(text=label + "   •   รอซ้อม")
        self.form_hint.configure(text="กำลังตรวจเดโม ราคาและประวัติก่อนเปิดฟอร์ม")
        p.status.set("กำลังซ้อม • ห้ามแตะฟอร์ม MT5")
        self.submit("forms", rehearse, forms, self.emit)

    def verified(self):
        proof = test_proof(self.state, self.history.identity)
        if not proof or proof.identity != self.p.probe_scope or not proof.save(("test",)):
            return False
        self.p.verified_id = self.p.test_id
        return True

    def demo(self):
        p = self.p
        s, test_id = p.parent.s, p.test_id
        if (p.pending or s.terminal.real or not stopped(s, self.history.identity, "record-only")
                or p.verified_id != test_id or not self.history.rehearsed()):
            return
        if not messagebox.askokcancel("อนุญาตส่งเดโมหนึ่งไม้",
                s.terminal.account + "\nตรวจ TEST " + test_id + " ตรงกับ Alert Log แล้วใช่ไหม?\n"
                "อนุญาตเปิด BUY 0.01 GOLD หนึ่งไม้ตาม Alert ใหม่ และปิดให้หลัง 15 วินาที "
                "มีประวัติในเดโม ถ้าปิดไม่ได้ต้องตรวจและปิดเฉพาะไม้นี้เอง",
                default="cancel", parent=p.window):
            return
        if p.pending or p.parent.s.terminal != s.terminal or p.verified_id != test_id:
            return
        p.verified_id = None
        self.ticket = None
        self.history.save(clear=("demo", "skip"))
        self.demo_status.configure(text="กำลังตรวจเดโมว่างและแท็บ Trade ใน MT5")
        self.show("demo")
        self.submit("demo", demo_once, test_id, p.test_since, self.emit)

    def handle(self, key, value):
        if key == "checking":
            self.active = value
            self.forms[value].configure(text=value + "   •   กำลังกรอกและอ่านกลับ")
            self.form_hint.configure(text="กำลังตรวจ " + value)
        elif key == "passed":
            self.forms[value].configure(text=value + "   •   ผ่าน")
            self.active = None
        elif key == "message":
            self.buy = value
            self.copy_buy.configure(state="normal")
            self.cancel.configure(state="normal")
            self.demo_status.configure(text="รอ Alert • คัดลอก BUY ไปวางใน Message ของ Alert ใหม่")
            self.p.status.set("ใช้ Webhook URL เดิม • Once only • ปิด Play sound")
        elif key in ("close", "closed"):
            if key == "close" and self.buy:
                self.p.window.lift()
            self.reset_demo()
            self.show("demo")
            if key == "closed":
                text = "พบดีลปิดแล้ว • กำลังตรวจยอดค้าง"
            else:
                ticket, seconds, event = value
                self.ticket = ticket
                text = f"BUY 0.01 • #{ticket} • " + (f"ปิดใน {seconds} วินาที" if seconds else "กำลังปิดและตรวจผล")
                if seconds and not self.clicked:
                    self.event = event
                    self.finish_button.configure(state="normal")
            self.demo_status.configure(text=text)
            self.p.status.set(text)

    def reset_demo(self):
        self.event = self.buy = None
        for button in (self.finish_button, self.copy_buy, self.cancel):
            button.configure(state="disabled")

    def copy_message(self):
        if self.buy:
            self.p.copy(self.buy)

    def close_now(self):
        if self.event:
            import win32event
            self.clicked = True
            win32event.SetEvent(self.event)
            self.reset_demo()
            self.demo_status.configure(text="กำลังตรวจเลขไม้ก่อนปิด…")

    def cancel_wait(self):
        if self.buy and self.p.pending:
            try:
                (self.state / "mt5-worker.stop").touch(exist_ok=True)
            except OSError:
                self.p.status.set("หยุดไม่ได้ • ลบ Alert และตรวจ MT5 ทันที")
                return
            self.reset_demo()
            self.p.status.set("ขอยุติรอบแล้ว • ลบ Alert และตรวจ Trade กับ History")

    def finish(self, key, future):
        p = self.p
        failed = future.exception() is not None or self.job_identity != self.history.identity
        result = None if failed else future.result()
        if key == "diagnostics":
            self.checked = time.time()
            self.results = result or []
            for r in self.results:
                b = self.button(self.rows, f"{r.level}   •   {r.title}   —   {r.detail}",
                                lambda tab=r.page: self.show(tab))
                b.configure(fg=COLORS[r.level], anchor="w")
            title = "ตรวจไม่ได้ ลองใหม่" if failed else "ตรวจเมื่อ " + stamp(self.checked)
            if self.results:
                title += "   •   " + "   ".join(f"{k} {sum(r.level == k for r in result)}" for k in (PASS, WAIT, FIX))
            self.info.configure(text=title)
            if self.history.identity:
                ok = bool(result) and all(r.level == PASS for r in result if r.title in
                                         ("โปรแกรม", "เวลาเครื่อง", "MT5", "ราคา GOLD", "ngrok", "โทเคน"))
                self.history.save(("system",) if ok else (), clear=("system",))
            p.status.set(title)
        elif key == "forms":
            passed, error = result or ((), "ตรวจบัญชีเดโมและสถานะ MT5 แล้วลองใหม่")
            if not failed and not self.history.save(passed):
                error = "บันทึกผลซ้อมไม่ได้"
            self.reset_forms()
            if error and self.active:
                self.forms[self.active].configure(text=self.active + "   •   ไม่ผ่าน")
            text = f"ซ้อมผ่าน {len(passed)}/{len(self.requested)} • " + (error or "ปิดฟอร์มแล้ว ไม่มีออเดอร์หรือดีลใหม่")
            self.form_hint.configure(text=text)
            p.status.set(text)
        else:
            self.reset_demo()
            self.clicked = False
            p.new_test()
            if result:
                self.history.save(("demo",), clear=("skip",))
                text = "ผ่าน • ปิด BUY 0.01 ครบแล้ว ไม่มีไม้ค้าง กดเก็บงานเพื่อปิดตัวรับ"
            elif isinstance(future.exception(), DemoNotReady):
                text = str(future.exception())
            else:
                ticket = f" #{self.ticket}" if self.ticket else ""
                text = f"ยืนยันผลไม่ได้ • ตรวจ Trade และ History ทันที หากไม้ทดสอบ{ticket} ค้างให้ปิดเฉพาะไม้นั้น ห้ามส่งซ้ำ"
            self.demo_status.configure(text=text)
            p.status.set(text)
            self.show("demo")

    def complete(self, skip=False):
        p = self.p
        if p.pending:
            return
        if not messagebox.askokcancel("จบการตั้งค่า",
                "ลบเฉพาะ Alert ทดสอบ คืนการแจ้งเตือนเดิมรวม Play sound ในหน้าสร้าง Alert ใหม่แล้วกด Cancel "
                "ตรวจ Trade และ History ว่าไม่มีไม้ทดสอบค้าง จากนั้นกดตกลงเพื่อปิดตัวรับและกลับหน้าหลัก",
                default="cancel", parent=p.window):
            return
        if skip and "demo" not in self.history.times:
            self.history.save(("skip",))
        self.finishing = True
        if p.parent.s.health == "record-only":
            p.start("stop")
        self.done = True
