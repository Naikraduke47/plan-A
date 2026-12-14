from datetime import datetime, timezone
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import Mock, patch

import planb_demo_check as check


class PlanBPendingCheckTests(TestCase):
    def test_expiry_crosses_thai_midnight_and_rejects_stale_receipts(self):
        received = datetime(2026, 12, 11, 16, 57, 1, tzinfo=timezone.utc).timestamp()
        self.assertEqual(check.expiry_utc("00:00:00", received, received + 1), received + 179)
        for clock, now in [("23:57:00", received), ("00:00:00", received + 61)]:
            with self.assertRaises(ValueError):
                check.expiry_utc(clock, received, now)

    def test_reported_lot_is_preserved_but_checked_request_uses_point_zero_one(self):
        now = 1800000001
        event = dict(stage="PREP", symbol="XAUUSD", side="BUY", lots="0.28", entry="3710",
                     sl="3700", tp="3720", expires_thai="15:03:00")
        expiry = (now // 180 + 1) * 180
        event["expires_thai"] = datetime.fromtimestamp(expiry, check.THAI).strftime("%H:%M:%S")
        broker = Mock(symbol="GOLD")
        broker.quote.return_value = SimpleNamespace(time=now + 7200, bid=3701, ask=3702)
        info = SimpleNamespace(trade_mode=check.mt5.SYMBOL_TRADE_MODE_FULL, trade_tick_size=.01,
                               point=.01, trade_stops_level=10, volume_min=.01, volume_max=100, volume_step=.01)
        with patch.object(check, "local_target", return_value=SimpleNamespace(server="CastleMarket-Server", account_type="demo")), \
             patch.object(check.time, "time", return_value=now), \
             patch.object(check.mt5, "positions_get", return_value=()), \
             patch.object(check.mt5, "orders_get", return_value=()), \
             patch.object(check.mt5, "symbol_info", return_value=info), \
             patch.object(check.mt5, "order_check", return_value=SimpleNamespace(retcode=0, comment="Done")) as verify, \
             patch.object(check.mt5, "order_send") as submit:
            self.assertEqual(check.check_pending(broker, event, now)[0], "checked")
            request = verify.call_args.args[0]
            self.assertEqual(request["symbol"], "GOLD")
            self.assertEqual((request["volume"], request["expiration"]), (.01, expiry + 7200))
            self.assertEqual(event["lots"], "0.28")
            submit.assert_not_called()
