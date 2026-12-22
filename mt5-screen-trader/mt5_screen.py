"""Validate the pinned MT5 account and operate its native New Order form."""
import re
import time
import os
from decimal import Decimal
from pathlib import Path

import MetaTrader5 as mt5
import win32api
import win32con
import win32gui
import win32process
if os.environ.get("NONG_ZUUS_MAC") == "1":
    from wine_controls import Desktop
else:
    from pywinauto import Desktop
import mt5_labels as labels
from demo_target import SERVER, SYMBOL, local_target

FIELD_IDS = {"symbol": 10325, "lots": 10333, "sl": 10334, "tp": 10336}


def dec(value):
    return Decimal(str(value))


def ensure(ok, message):
    if not ok:
        raise ValueError(message)


def validate_volume(info, lots):
    minimum, maximum, step = map(dec, (info.volume_min, info.volume_max, info.volume_step))
    ensure(step > 0 and lots > 0 and minimum <= lots <= maximum and (lots - minimum) % step == 0,
           f"invalid broker volume {lots} (min {minimum}, max {maximum}, step {step})")


def summary_volume(text, symbol):
    # MT5 can group contract units in thousands in the English order dialog.
    match = re.fullmatch(r"([0-9]+|[0-9]{1,3}(?:,[0-9]{3})+|[0-9]{1,3}(?: [0-9]{3})+)"
                         r"(\.[0-9]+)?\s+" + re.escape(symbol), text.strip().replace("\xa0", " "))
    if match:
        return dec(match[1].replace(",", "").replace(" ", "") + (match[2] or ""))


def windows():
    handles = []
    win32gui.EnumWindows(lambda hwnd, _: handles.append(hwnd), None)
    return [h for h in handles if win32gui.IsWindowVisible(h)]


def owner_pid(hwnd):
    return win32process.GetWindowThreadProcessId(hwnd)[1]


class DemoTerminal:
    symbol = SYMBOL

    def __init__(self):
        self.symbol = local_target().symbol
        self.last_tick = None
        self.last_change = 0.0
        self.connect()

    def connect(self):
        # initialize(path=...) starts the selected terminal when it is not running.
        ensure(mt5.initialize(path=str(local_target().terminal), timeout=8000), "MT5 connection unavailable")
        deadline = time.monotonic() + 4
        while time.monotonic() < deadline:
            terminal = mt5.terminal_info()
            if terminal and terminal.connected:
                break
            time.sleep(0.15)
        self.last_tick, self.last_change = None, 0.0
        return self.account()

    def account(self):
        account, terminal = mt5.account_info(), mt5.terminal_info()
        ensure(account and terminal and terminal.connected, "MT5 disconnected")
        target = local_target()
        ensure(target.server == SERVER and target.symbol == SYMBOL and account.server == SERVER,
               "Only CastleMarket-Server / GOLD is supported")
        trade_mode = mt5.ACCOUNT_TRADE_MODE_REAL if target.account_type == "real" else mt5.ACCOUNT_TRADE_MODE_DEMO
        ensure((account.login, account.server, account.trade_mode, account.margin_mode) ==
               (target.login, target.server, trade_mode, mt5.ACCOUNT_MARGIN_MODE_RETAIL_HEDGING),
               "wrong account, server or account type")
        ensure(Path(terminal.path) == local_target().terminal.parent and account.trade_allowed, "wrong terminal or account disabled")
        return account

    def quote(self, wait, require_new=False, *, observe=None):
        if require_new:
            self.last_tick, self.last_change = None, 0.0
        deadline = time.monotonic() + wait
        while True:
            tick = mt5.symbol_info_tick(self.symbol)
            ensure(tick and tick.bid > 0 and tick.ask >= tick.bid, "invalid broker quote")
            if observe is not None:
                observe(tick)
            now = time.monotonic()
            if self.last_tick is not None and tick.time_msc != self.last_tick:
                self.last_change = now
            self.last_tick = tick.time_msc
            if 0 < self.last_change and now - self.last_change <= 5:
                return tick
            if now >= deadline:
                raise ValueError("no recent quote update observed")
            time.sleep(0.05 if observe is not None else 0.1)

    def validate(self, signal, wait=0):
        signal.fresh()
        ensure(signal.symbol == SYMBOL and signal.side in ("BUY", "SELL"), "wrong symbol or side")
        # Only start/reconnect during initial preparation, never during final click authorization.
        terminal = mt5.terminal_info() if wait else None
        if wait and (not terminal or not terminal.connected):
            mt5.shutdown()
            account = self.connect()
            signal.fresh()
        else:
            account = self.account()
        info = mt5.symbol_info(self.symbol)
        ensure(info and info.trade_mode == mt5.SYMBOL_TRADE_MODE_FULL, "symbol not tradable")
        check_available(self)
        lots, sl, tp = map(dec, (signal.lots, signal.sl, signal.tp))
        validate_volume(info, lots)
        size = dec(info.trade_tick_size)
        ensure(size > 0 and sl > 0 and tp > 0 and sl % size == 0 and tp % size == 0,
               "protective prices off tick grid")
        tick = self.quote(wait)
        buy = signal.side == "BUY"
        reference = dec(tick.bid if buy else tick.ask)
        distance = dec(info.trade_stops_level) * dec(info.point)
        lower, upper = (sl, tp) if buy else (tp, sl)
        ensure(lower < reference < upper and reference - lower >= distance and upper - reference >= distance,
               "SL/TP outside broker rules at current quote")
        entry = tick.ask if buy else tick.bid
        ensure((tp > dec(entry) if buy else tp < dec(entry)), "TP on wrong side of entry price")
        margin = mt5.order_calc_margin(mt5.ORDER_TYPE_BUY if buy else mt5.ORDER_TYPE_SELL,
                                       self.symbol, float(lots), entry)
        ensure(margin is not None and 0 <= margin <= account.margin_free, "insufficient or unknown margin")
        return tick, info.point

    def confirm(self, signal):
        """Only label filled when the entry deals and broker protective levels match."""
        self.account()
        # Some servers stamp history in broker wall time. Match a unique tag across a wide window.
        history = mt5.history_deals_get(int(signal.sent) - 86400, int(time.time()) + 86400, group=self.symbol)
        if history is None:
            return None
        side = mt5.DEAL_TYPE_BUY if signal.side == "BUY" else mt5.DEAL_TYPE_SELL
        matches = [d for d in history if d.comment == signal.tag and d.entry == mt5.DEAL_ENTRY_IN]
        if (not matches or any(d.symbol != self.symbol or d.type != side for d in matches)
                or len({(d.position_id, d.order) for d in matches}) != 1):
            return None
        volume = sum(dec(d.volume) for d in matches)
        if volume != dec(signal.lots):
            return None
        position_id, order = matches[0].position_id, matches[0].order
        positions = mt5.positions_get(symbol=self.symbol)
        if positions is None:
            return None
        position = next((p for p in positions if p.identifier == position_id), None)
        if position is not None:
            if (dec(position.volume), dec(position.sl), dec(position.tp)) != (
                    volume, dec(signal.sl), dec(signal.tp)):
                return None
        else:
            orders = mt5.history_orders_get(ticket=order)
            deals = mt5.history_deals_get(position=position_id)
            if not orders or not deals:
                return None
            if (dec(orders[0].sl), dec(orders[0].tp)) != (dec(signal.sl), dec(signal.tp)):
                return None
            exits = [d for d in deals if d.entry in (mt5.DEAL_ENTRY_OUT, mt5.DEAL_ENTRY_OUT_BY)]
            if sum(dec(d.volume) for d in exits) != volume:
                return None
        price = sum(dec(d.price) * dec(d.volume) for d in matches) / volume
        return f"order={order} deal={matches[0].ticket} position={position_id} lots={volume} price={price} sl={signal.sl} tp={signal.tp}"


def check_available(broker):
    # Only desktop sessions have an account-scoped ledger. Rehearsals require a flat account.
    book = vars(broker).get("desktop_book")
    if book is not None:
        book.check_entry()
    else:
        ensure(mt5.orders_get(symbol=broker.symbol) == () and mt5.positions_get(symbol=broker.symbol) == (),
               "existing GOLD position/order or query failed")


def checked_button(dialog, parent, cid):
    # Resolve by native ID first. Require the exact command for that ID, then
    # retain the actual caption for comparison immediately before dispatch.
    button = dialog.child_window(auto_id=str(cid), control_type="Button", visible_only=True).wrapper_object()
    handle = button.handle
    raw = win32gui.GetWindowText(handle)
    ensure(win32gui.IsChild(parent, handle) and win32gui.GetDlgCtrlID(handle) == cid
           and win32gui.GetClassName(handle).lower() == "button" and win32gui.IsWindowVisible(handle)
           and labels.button_caption(cid, raw), f"ชื่อหรือรหัสปุ่ม MT5 ไม่ตรงกัน ({cid})")
    return button, raw


class OrderForm:
    symbol = SYMBOL

    def __init__(self):
        self.symbol = local_target().symbol
        info = mt5.symbol_info(self.symbol)
        ensure(info and info.description, "missing order symbol description")
        self.order_suffix = f"{self.symbol} - {info.description}"
        self.order_title = None
        deadline = time.monotonic() + 3
        while True:
            heads = [h for h in windows() if win32gui.GetClassName(h) == "MetaQuotes::MetaTrader::5.00"
                     and self.correct_title(h)]
            if heads or time.monotonic() >= deadline:
                break
            time.sleep(0.1)
        ensure(len(heads) == 1, "expected one chart window for the configured account and symbol")
        self.main = heads[0]
        self.pid = owner_pid(self.main)
        process = win32api.OpenProcess(win32con.PROCESS_QUERY_INFORMATION | win32con.PROCESS_VM_READ,
                                       False, self.pid)
        try:
            ensure(Path(win32process.GetModuleFileNameEx(process, 0)) == local_target().terminal, "terminal executable mismatch")
        finally:
            process.Close()
        self.dialog = None
        self.controls = {}
        self.original = {}

    @staticmethod
    def correct_title(hwnd):
        title = win32gui.GetWindowText(hwnd)
        target = local_target()
        if f" - [{target.symbol}," not in title:
            return False
        match = labels.ACCOUNT.match(title)
        if (match and int(match[1]) == target.login and match[2] == target.server
                and labels.KINDS[match[3]] == target.account_type and labels.hedge(title[match.end():])):
            if os.environ.get("NONG_ZUUS_MAC") != "1" or (
                    match[3] in ("Demo Account", "Real Account") and title[match.end():].startswith("Hedge - ")):
                return True
        if os.environ.get("NONG_ZUUS_MAC") == "1":
            from mac_accounts import verified_title, api_identity
            proof = verified_title(target.terminal, hwnd, title)
            if proof and proof.identity == target.identity:
                current, account = api_identity(target.terminal)
                return bool(current == proof and account.trade_allowed
                            and account.margin_mode == mt5.ACCOUNT_MARGIN_MODE_RETAIL_HEDGING)
        return False

    def dialogs(self):
        return [h for h in windows() if h != self.main and owner_pid(h) == self.pid
                and win32gui.GetWindow(h, win32con.GW_OWNER) and win32gui.GetClassName(h) != "tooltips_class32"]

    def prepare_window(self):
        def check_target():
            ensure(win32gui.IsWindow(self.main) and owner_pid(self.main) == self.pid
                   and self.correct_title(self.main), "chart/account changed")
            ensure(win32gui.IsWindowEnabled(self.main) and not self.dialogs(), "terminal busy or user dialog open")

        check_target()
        if win32gui.IsIconic(self.main):
            win32gui.ShowWindow(self.main, win32con.SW_RESTORE)
            deadline = time.monotonic() + 2
            while win32gui.IsIconic(self.main) and time.monotonic() < deadline:
                time.sleep(0.05)
            check_target()
            ensure(not win32gui.IsIconic(self.main), "MT5 window could not be restored")

    def open(self):
        self.prepare_window()
        frame = Desktop(backend="uia").window(handle=self.main)
        toolbar = frame.descendants(title="New Order", control_type="MenuItem")
        if not toolbar and os.environ.get("NONG_ZUUS_MAC") != "1":
            toolbar = frame.descendants(title="คำสั่งใหม่", control_type="MenuItem")
        if toolbar:
            ensure(len(toolbar) == 1 and toolbar[0].is_enabled(), "New Order control ambiguous or disabled")
            toolbar[0].invoke()
        else:
            win32gui.PostMessage(self.main, win32con.WM_KEYDOWN, win32con.VK_F9, 0x430001)
            win32gui.PostMessage(self.main, win32con.WM_KEYUP, win32con.VK_F9, 0xC0430001)
        deadline = time.monotonic() + 4
        while time.monotonic() < deadline:
            modals = self.dialogs()
            if modals:
                caption = win32gui.GetWindowText(modals[0])
                ensure(len(modals) == 1 and labels.order_caption(caption, self.order_suffix)
                       and win32gui.GetWindow(modals[0], win32con.GW_OWNER) == self.main,
                       "unexpected order dialog")
                self.order_title = caption
                self.dialog = modals[0]
                break
            time.sleep(0.08)
        ensure(self.dialog, "New Order did not open")
        dlg = Desktop(backend="uia").window(handle=self.dialog)
        market = dlg.child_window(auto_id="11116", control_type="Button", visible_only=True)
        if market.exists(timeout=0.2) and not dlg.child_window(
                auto_id="10408", control_type="Button", visible_only=True).exists(timeout=0.2):
            tab, _ = checked_button(dlg, self.dialog, 11116)
            tab.invoke()
        for name, cid in FIELD_IDS.items():
            self.controls[name] = dlg.child_window(auto_id=str(cid), control_type="Edit").wrapper_object()
        self.controls["tag"] = dlg.child_window(auto_id="10339", control_type="ComboBox").child_window(
            auto_id="1001", control_type="Edit").wrapper_object()
        self.summaries = {name: dlg.child_window(auto_id=str(cid), control_type="Text").wrapper_object()
                          for name, cid in (("lots", 10881), ("sl", 11138), ("tp", 11139))}
        self.buttons = {}
        for side, cid in (("BUY", 10408), ("SELL", 10409)):
            button, caption = checked_button(dlg, self.dialog, cid)
            self.buttons[side] = (button.handle, cid, caption)
        self.original = {k: self.controls[k].get_value() for k in ("lots", "sl", "tp", "tag")}

    def guard(self):
        ensure(win32gui.IsWindow(self.main) and owner_pid(self.main) == self.pid and self.correct_title(self.main)
               and not win32gui.IsIconic(self.main), "chart/account changed")
        ensure(self.dialog and self.dialogs() == [self.dialog]
               and win32gui.GetWindowText(self.dialog) == self.order_title
               and win32gui.IsWindowEnabled(self.dialog), "order form no longer active")
        ensure(self.controls["symbol"].get_value().split(",")[0].strip() == self.symbol, "unexpected form symbol")

    def fill(self, signal):
        self.guard()
        for key in ("lots", "sl", "tp", "tag"):
            self.write_field(key, getattr(signal, key))

    def write_field(self, key, text):
        field = self.controls[key]
        ensure(field.is_enabled() and field.is_visible() and win32gui.IsChild(self.dialog, field.handle),
               f"{key} unavailable")
        # MT5 commits numeric inputs on keyboard edits and when focus leaves the edit.
        # UIA ValuePattern alone can echo text while the outgoing request still contains zero.
        win32gui.SendMessageTimeout(self.dialog, win32con.WM_NEXTDLGCTL, field.handle, 1,
                                    win32con.SMTO_ABORTIFHUNG, 1000)
        win32gui.SendMessageTimeout(field.handle, win32con.EM_SETSEL, 0, -1, win32con.SMTO_ABORTIFHUNG, 1000)
        for char in text:
            win32gui.SendMessageTimeout(field.handle, win32con.WM_CHAR, ord(char), 1,
                                        win32con.SMTO_ABORTIFHUNG, 1000)
        if not text:
            win32gui.SendMessageTimeout(field.handle, win32con.WM_CHAR, 8, 1, win32con.SMTO_ABORTIFHUNG, 1000)

    def verify(self, signal):
        self.guard()
        for key in ("lots", "sl", "tp"):
            ensure(dec(self.controls[key].get_value()) == dec(getattr(signal, key)), f"{key} readback differs")
        ensure(self.controls["tag"].get_value() == signal.tag, "order comment readback differs")
        self.verify_calculation(signal)
        hwnd, cid, caption = self.buttons[signal.side]
        ensure(win32gui.IsChild(self.dialog, hwnd) and win32gui.GetDlgCtrlID(hwnd) == cid
               and win32gui.GetWindowText(hwnd) == caption and win32gui.GetClassName(hwnd).lower() == "button"
               and win32gui.IsWindowVisible(hwnd) and win32gui.IsWindowEnabled(hwnd), "wrong or disabled side button")
        return hwnd

    def verify_calculation(self, signal):
        # These labels come from MT5's calculated order model, independently of the edit boxes.
        info = mt5.symbol_info(self.symbol)
        ensure(info and info.point > 0 and info.trade_contract_size > 0, "missing symbol specification")
        units = dec(signal.lots) * dec(info.trade_contract_size)
        span = abs(dec(signal.tp) - dec(signal.sl)) / dec(info.point)
        deadline = time.monotonic() + 2
        while True:
            volume = summary_volume(self.summaries["lots"].window_text(), self.symbol)
            points = [labels.points(self.summaries[k].window_text()) for k in ("sl", "tp")]
            if volume == units and all(points):
                if min(points) > 0 and abs(sum(points) - span) <= 2:
                    return
            if time.monotonic() >= deadline:
                raise ValueError("MT5 calculated lot size or SL/TP distances did not match the edits")
            time.sleep(0.08)

    def click(self, signal, before_dispatch=None):
        hwnd = self.verify(signal)
        signal.fresh()
        if before_dispatch is not None:
            before_dispatch()
        # One directed native button click. A timeout after dispatch is an unknown outcome.
        win32gui.SendMessageTimeout(hwnd, win32con.BM_CLICK, 0, 0, win32con.SMTO_ABORTIFHUNG, 1500)

    def close_receipt(self, order_ticket):
        # Broker history may update before MT5 changes the order form to its Done screen.
        deadline = time.monotonic() + 3
        acknowledged = False
        while self.dialog and win32gui.IsWindow(self.dialog) and win32gui.IsWindowVisible(self.dialog):
            ensure(owner_pid(self.dialog) == self.pid and self.dialogs() == [self.dialog]
                   and win32gui.GetWindow(self.dialog, win32con.GW_OWNER) == self.main
                   and win32gui.GetWindowText(self.dialog) == self.order_title and self.correct_title(self.main),
                   "confirmation dialog changed")
            if not acknowledged:
                controls = {}
                def collect(hwnd, _):
                    cid = win32gui.GetDlgCtrlID(hwnd)
                    if cid in (10415, 10411, 10396, 10394) and win32gui.IsWindowVisible(hwnd):
                        ensure(cid not in controls, "ambiguous confirmation control")
                        controls[cid] = hwnd
                    return True
                win32gui.EnumChildWindows(self.dialog, collect, None)
                # Pending confirmations use a different pair of controls in MT5 on Wine.
                ensure(not (10396 in controls and 10415 in controls), "ambiguous confirmation status")
                pair = (10396, 10394) if 10396 in controls else (10415, 10411)
                status, ok = map(controls.get, pair)
                if status and ok and win32gui.GetClassName(status).lower() == "static":
                    lines = win32gui.GetWindowText(status).strip().splitlines()
                    if (len(lines) >= 2 and lines[0].startswith(f"#{order_ticket} ") and lines[-1].strip() in labels.DONE
                            and win32gui.GetClassName(ok).lower() == "button"
                            and win32gui.GetWindowText(ok).replace("&", "") in labels.OK and win32gui.IsWindowEnabled(ok)):
                        win32gui.SendMessageTimeout(ok, win32con.BM_CLICK, 0, 0, win32con.SMTO_ABORTIFHUNG, 1000)
                        acknowledged = True
            ensure(time.monotonic() < deadline, "confirmation dialog is still open")
            time.sleep(0.05)

    def cancel(self):
        if not self.dialog or not win32gui.IsWindow(self.dialog):
            return
        ensure(owner_pid(self.dialog) == self.pid and win32gui.GetWindowText(self.dialog) == self.order_title,
               "dialog changed before cleanup")
        try:
            if self.original:
                self.guard()
                for key, value in self.original.items():
                    self.write_field(key, value)
        finally:
            win32gui.PostMessage(self.dialog, win32con.WM_CLOSE, 0, 0)
        deadline = time.monotonic() + 2
        while win32gui.IsWindow(self.dialog) and time.monotonic() < deadline:
            time.sleep(0.05)
        ensure(not win32gui.IsWindow(self.dialog), "preview form did not close")
