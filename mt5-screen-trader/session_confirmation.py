"""Local interactive approval, never persisted or reused on a subsequent Start."""
import os
import time


def confirm_live(target, stop, heartbeat):
    import tkinter as tk

    root = tk.Tk()
    root.title("NONG ZUUS.  •  ยืนยันบัญชีเงินจริง")
    root.attributes("-topmost", True)
    root.configure(bg="white")
    root.resizable(False, False)
    root.option_add("*Font", "{Leelawadee UI} 14")
    approved = False
    deadline = time.monotonic() + 90

    def accept():
        nonlocal approved
        approved = not stop.exists() and time.monotonic() < deadline
        root.destroy()

    def poll():
        if stop.exists() or time.monotonic() >= deadline:
            root.destroy()
            return
        try:
            heartbeat()
        except Exception:
            root.destroy()
            return
        root.after(500, poll)

    tk.Label(root, text="คุณกำลังใช้เงินจริง", bg="#92252a", fg="white",
             anchor="w", padx=22, pady=14, font=("Leelawadee UI", 16, "bold")).pack(fill="x")
    digits = str(target.login)
    management = ("เปิดการยกเลิก Pending และเลื่อน SL ตาม Alert เฉพาะไม้บอท"
                  if os.environ.get("NONG_ZUUS_MANAGE") == "1" else "คุณต้องยกเลิกไม้รอราคาและเลื่อน SL ใน MT5 เอง")
    suffix = digits[-4:] if len(digits) > 4 else digits[-2:] if len(digits) > 2 else ""
    tk.Label(root, text=f"บัญชี ••••{suffix}    /    {target.server}    /    {target.symbol}\n\n"
             "บอทจะเปิดออเดอร์อัตโนมัติ คุณอาจสูญเสียเงินได้\n"
             "ตรวจบัญชีและขนาดล็อตที่ตั้งในสัญญาณก่อนยืนยัน\n"
             "แต่ละสัญญาณใหม่เปิดเพิ่มได้ แม้มีไม้บอท ไม้มือ หรือ Pending ค้างอยู่\n"
             f"{management}\n\n"
             "ยืนยันเฉพาะรอบนี้ หากไม่ตอบใน 90 วินาทีจะยกเลิก",
             justify="left", bg="white", fg="#142c43", padx=22, pady=16).pack()
    row = tk.Frame(root, bg="white")
    row.pack(fill="x", padx=22, pady=(0, 18))
    cancel = tk.Button(row, text="ยกเลิก", command=root.destroy, padx=18, pady=6)
    cancel.pack(side="left")
    tk.Button(row, text="ยืนยันเริ่มเทรดด้วยเงินจริง", command=accept, bg="#92252a", fg="white",
              padx=15, pady=6).pack(side="right")
    cancel.focus_set()
    root.bind("<Return>", lambda _event: root.destroy())
    root.bind("<Escape>", lambda _event: root.destroy())
    root.after(0, poll)
    root.mainloop()
    return approved and not stop.exists() and time.monotonic() < deadline
