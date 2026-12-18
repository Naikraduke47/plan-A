"""Regression tests for the independent MT5 order-summary check."""
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

from mt5_screen import OrderForm, checked_button
import mt5_labels as labels
from signals import Signal


class CalculatedOrderTest(unittest.TestCase):
    def verify(self, quantity, sl_points, tp_points):
        form = object.__new__(OrderForm)
        form.summaries = {}
        for key, caption in (("lots", quantity), ("sl", sl_points), ("tp", tp_points)):
            label = Mock()
            label.window_text.return_value = caption
            form.summaries[key] = label
        signal = Signal("form-test", "GOLD", "SELL", 0, "0.01", "3781.71", "3778.08")
        info = SimpleNamespace(point=0.01, trade_contract_size=100)
        with patch("mt5_screen.mt5.symbol_info", return_value=info), \
                patch("mt5_screen.time.monotonic", side_effect=[0, 3]):
            form.verify_calculation(signal)

    def test_thai_summary_rejects_wrong_unit_or_distance(self):
        self.verify("1 GOLD", "202 จุด, ~2 USD", "161 จุด")
        for bad in ("161 เงิน", "161 จุดอื่น", "61 จุด", "1,61 จุด"):
            with self.assertRaises(ValueError):
                self.verify("1 GOLD", "202 จุด", bad)

    def test_button_requires_native_id_and_the_correct_side(self):
        dlg = Mock()
        dlg.child_window.return_value.wrapper_object.return_value.handle = 72
        with patch("mt5_screen.win32gui.IsWindowVisible", return_value=True), \
                patch("mt5_screen.win32gui.IsChild", return_value=True), \
                patch("mt5_screen.win32gui.GetClassName", return_value="Button"), \
                patch("mt5_screen.win32gui.GetWindowText") as caption, \
                patch("mt5_screen.win32gui.GetDlgCtrlID") as native:
            for cid, good, bad in [(10408,"ซื้อตามราคาตลาด","ขายตามราคาตลาด"),
                                   (10409,"Sell by Market","Buy by Market"),
                                   (11135,"ซื้อ","ขาย"), (11134,"ขาย","ซื้อ"), (10400,"ลบ","ปิด")]:
                native.return_value = cid
                caption.return_value = good
                self.assertEqual(checked_button(dlg, 33, cid)[1], good)
                for caption.return_value in (bad, "", good+"?", "ไม่"+good):
                    with self.assertRaises(ValueError):
                        checked_button(dlg, 33, cid)
                native.return_value = cid + 1
                caption.return_value = good
                with self.assertRaises(ValueError):
                    checked_button(dlg, 33, cid)
            dlg.child_window.return_value.wrapper_object.return_value.invoke.assert_not_called()

    def test_thai_dialog_and_buttons_do_not_submit_on_open(self):
        form = object.__new__(OrderForm)
        form.main, form.dialog, form.controls = 9, None, {}
        form.order_suffix = "GOLD - Broker"
        form.prepare_window = Mock()
        form.dialogs = Mock(return_value=[55])
        dlg = Mock()
        dlg.descendants.return_value = []
        def lookup(auto_id, **_):
            result = Mock()
            result.exists.return_value = True
            result.wrapper_object.return_value.handle = int(auto_id)
            return result
        dlg.child_window.side_effect = lookup
        captions = {55:"คำสั่งซื้อขาย: GOLD - Broker",10408:"ซื้อที่ราคาตลาด",10409:"ขายที่ราคาตลาด"}
        with patch("mt5_screen.Desktop") as desktop, patch("mt5_screen.win32gui") as win:
            desktop.return_value.window.return_value = dlg
            win.GetWindowText.side_effect = captions.get
            win.GetWindow.return_value = form.main
            win.GetDlgCtrlID.side_effect = int
            win.GetClassName.return_value = "Button"
            form.open()
            self.assertEqual(form.buttons["BUY"], (10408,10408,captions[10408]))
            self.assertEqual(form.buttons["SELL"], (10409,10409,captions[10409]))
            self.assertEqual(form.order_title, captions[55])
            win.SendMessageTimeout.assert_not_called()

    def test_exact_order_and_expiry(self):
        suffix = "GOLD - Test"
        self.assertTrue(labels.order_caption("คำสั่ง: GOLD - Test", suffix))
        self.assertFalse(labels.order_caption("คำสั่ง: SILVER - Test", suffix))
        self.assertFalse(labels.order_caption("แก้ไขคำสั่ง: GOLD - Test", suffix))
        self.assertEqual(labels.expiration(["วันนี้","ระบุ","ระบุวัน"]), "ระบุ")
        for items in (["วันนี้"], ["ระบุ", "Specified"], ["ระบุ","ระบุ"]):
            with self.assertRaises(ValueError):
                labels.expiration(items)

    def test_demo_close_must_match_ticket_size_and_side(self):
        caption = "ปิด #123 ซื้อ 0.01 GOLD ตามราคาตลาด"
        self.assertTrue(labels.close_caption(caption, 123, "BUY", "0.01"))
        for bad in ("#124", "ขาย", "0.02", "SILVER"):
            self.assertFalse(labels.close_caption(caption.replace(
                {"#124":"#123", "ขาย":"ซื้อ", "0.02":"0.01", "SILVER":"GOLD"}[bad], bad),123,"BUY","0.01"))

    def test_computed_span_and_contract_volume(self):
        self.verify("1 GOLD", "202 points, ~2 USD", "161 points, ~2 USD")

    def test_echoed_edit_boxes_without_computed_stops_are_rejected(self):
        with self.assertRaisesRegex(ValueError, "calculated"):
            self.verify("1 GOLD", "", "")

    def test_wrong_derived_volume_is_rejected(self):
        with self.assertRaisesRegex(ValueError, "calculated"):
            self.verify("2 GOLD", "202 points, ~2 USD", "161 points, ~2 USD")

    def test_stale_protective_distance_is_rejected(self):
        with self.assertRaisesRegex(ValueError, "calculated"):
            self.verify("1 GOLD", "202 points", "55 points")


if __name__ == "__main__":
    unittest.main()
