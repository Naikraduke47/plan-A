"""Regression tests for the independent MT5 order-summary check."""
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

from mt5_screen import OrderForm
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
