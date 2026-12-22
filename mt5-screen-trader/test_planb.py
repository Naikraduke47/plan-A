import io
import json
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

import receiver
from signals import Journal


# Transcribed from the three TradingView log popups, 9 December. Test data only.
PREP = """⏳ PREP (LONG): XAUUSD
ตั้ง Buy Stop (ราคา Ask): 3789.66
SL: 3783.06
TP: 3796.26
Lot Size: 0.3
หมดอายุ: 22:54:00 (เวลาไทย) — ไม่เบรกให้ยกเลิก"""
FILLED = """✅ BUY STOP FILLED (ออเดอร์เติมแล้ว ห้ามเข้าซ้ำ): XAUUSD
Entry: 3789.66
SL: 3783.06
TP: 3796.26
Lot Size: 0.3"""
EXIT = """✅ TAKE PROFIT HIT: XAUUSD
Closed at: 3796.26
Result: 1.00 R"""


class WebhookUrlTests(unittest.TestCase):
    def test_verify_https_before_replacing_existing_url(self):
        url = "https://test.ngrok.example"
        tunnels = {"tunnels": [{"public_url": url, "config": {"addr": "http://127.0.0.1:8765"}}]}
        expected = {"service": "mt5-demo-receiver", "result": "online",
                    "mode": "record-only", "planb_text": "observe"}
        with tempfile.TemporaryDirectory() as folder:
            state = Path(folder)
            target = state / "webhook-url.txt"
            target.write_text("previous", encoding="utf-8")
            for result in (TimeoutError(), {**expected, "mode": "demo"}, expected, expected):
                with self.subTest(result=result), patch("receiver.build_opener") as local, patch("receiver.urlopen") as public:
                    local.return_value.open.return_value = io.BytesIO(json.dumps(tunnels).encode())
                    if isinstance(result, TimeoutError):
                        public.side_effect = result
                    else:
                        response = io.BytesIO(json.dumps(result).encode())
                        response.geturl = lambda: url + "/healthz"
                        public.return_value = response
                    if result == expected:
                        receiver.save_url(state, verify_https=True)
                        self.assertEqual(target.read_text(encoding="utf-8"), url + receiver.route(state))
                    else:
                        with self.assertRaises(RuntimeError):
                            receiver.save_url(state, verify_https=True)
                        self.assertEqual(target.read_text(encoding="utf-8"), "previous")
                    public.assert_called_once_with(url + "/healthz", timeout=8)


class PlanBReceiverTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        state = Path(folder.name)
        self.app = receiver.application(state)
        self.path = receiver.route(state)
        self.journal = Journal(state / "alerts.sqlite3")
        self.journal.announce("demo")

    def post(self, body, media="text/plain; charset=utf-8", remote=None):
        data = body.encode()
        env = {"PATH_INFO": self.path, "REQUEST_METHOD": "POST", "REMOTE_ADDR": remote or min(receiver.SENDERS),
               "wsgi.url_scheme": "https", "CONTENT_TYPE": media, "CONTENT_LENGTH": str(len(data)),
               "wsgi.input": io.BytesIO(data)}
        statuses = []
        result = self.app(env, lambda status, headers: statuses.append(status))
        return statuses[0].split()[0], json.loads(b"".join(result))

    def receipts(self):
        with closing(self.journal.connect()) as db:
            return [json.loads(row[0]) for row in db.execute("SELECT event_json FROM planb_receipts ORDER BY id")]

    def test_scoped_prep_routes_are_exact_and_keep_ref_and_source_together(self):
        from datetime import datetime, timezone
        stamp = datetime.now(timezone.utc).isoformat()
        base = self.path
        for v in ("v2","v3"):
            self.path = base + "/" + v
            self.assertEqual(self.post(PREP, remote="192.0.2.1")[0], "403")
            for body in (PREP, "CANCEL Buy Stop: XAUUSD ราคา 3789.66 ไม่ถูกเบรก → ยกเลิกออเดอร์",
                         "BREAKEVEN: XAUUSD Reached 1R Move SL to Entry: 3789.66"):
                self.assertEqual(self.post(body + f"\nRef-ID: same\nSent-At: {stamp}")[0], "200")
        self.assertEqual([(r["version"], r["ref"]) for r in self.receipts()],
                         [("v2","v2@same")]*3 + [("v3","v3@same")]*3)

    def test_pine_header_management_and_json_string_use_same_reference_as_old_url(self):
        from datetime import datetime, timezone
        stamp = datetime.now(timezone.utc).isoformat()
        for v in ("V2", "V3"):
            for text in (PREP, "CANCEL Buy Stop: XAUUSD ราคา 3789.66 ไม่ถูกเบรก → ยกเลิกออเดอร์",
                         "BREAKEVEN: XAUUSD Reached 1R Move SL to Entry: 3789.66"):
                msg = f"PlanB-Version: {v}\r\n{text}\nRef-ID: same\nSent-At: {stamp}"
                self.assertEqual(self.post(json.dumps(msg), "application/json")[0], "200")
        self.assertEqual([(r["version"], r["ref"]) for r in self.receipts()],
                         [("v2","v2@same")]*3 + [("v3","v3@same")]*3)

    def test_unknown_mixed_or_mismatched_versions_fail_before_recording(self):
        for header in ("PlanB-Version: V4", "PlanB-Version:", "PlanB-Version: V2 extra",
                       "PlanB-Version: V2\nPlanB-Version: V3", "PlanB-Version: V2\nPlanB-Version: V2"):
            self.assertEqual(self.post(header + "\n" + PREP)[0], "400")
        self.assertEqual(self.post("PlanB-Version: V2\n" + FILLED + "\n\nPlanB-Version: V3\n" + EXIT)[0], "400")
        self.path += "/v2"
        self.assertEqual(self.post("PlanB-Version: V3\n" + PREP)[0], "400")
        self.assertEqual(self.receipts(), [])
        self.assertEqual(self.post("PlanB-Version: V2\n" + PREP)[0], "200")
        self.assertEqual(self.receipts()[0]["version"], "v2")

    def test_optional_chart_price_is_for_prep_only(self):
        from planb import parse_message
        self.assertNotIn("tv_price", parse_message(PREP))
        self.assertEqual(parse_message(PREP + "\nTV-Price: 3788.10")["tv_price"], "3788.10")
        for body in (PREP+"\nTV-Price: 0", PREP+"\nTV-Price: nan", FILLED+"\nTV-Price: 3788"):
            with self.assertRaises(ValueError):
                parse_message(body)

    def test_december_9_sequence_and_replayed_fill_never_queue(self):
        for text in (PREP, FILLED, EXIT, FILLED):
            status, response = self.post(text)
            self.assertEqual((status, response["mode"]), ("200", "record-only"))
        prep, fill, exit_event, retry = self.receipts()
        self.assertEqual(prep, {"stage": "PREP", "side": "BUY", "symbol": "XAUUSD", "entry": "3789.66",
                               "sl": "3783.06", "tp": "3796.26", "lots": "0.3",
                               "expires_thai": "22:54:00"})
        self.assertEqual(fill["stage"], "FILLED")
        self.assertEqual(retry, fill)
        self.assertEqual(exit_event, {"stage": "TAKE_PROFIT_HIT", "symbol": "XAUUSD",
                                     "closed": "3796.26", "result_r": "1.00"})
        self.assertEqual(self.journal.recent(), [])

    def test_source_and_invalid_input(self):
        self.assertEqual(self.post(PREP, remote="192.0.2.1")[0], "403")
        self.assertEqual(self.post(PREP, media="text/html")[0], "415")
        for bad in (PREP.replace("XAUUSD", "EURUSD"), PREP.replace("Buy Stop", "Sell Stop"),
                    PREP.replace("22:54:00", "25:00:00"), PREP.replace("SL: 3783.06", "SL: 3900"),
                    FILLED + "\nBUY", "{}"):
            self.assertEqual(self.post(bad)[0], "400")
        self.assertEqual(self.receipts(), [])

    def test_referenced_prep_and_management_are_recorded_without_creating_market_orders(self):
        suffix = "\nRef-ID: entry-42\nSent-At: 2027-01-15T08:00:10Z"
        with patch("time.time", return_value=1800000010):
            for event in (PREP, FILLED, "CANCEL Buy Stop: XAUUSD ราคา 3789.66 ไม่ถูกเบรก → ยกเลิกออเดอร์",
                          "BREAKEVEN: XAUUSD Reached 1R Move SL to Entry: 3789.66"):
                self.assertEqual(self.post(event + suffix)[0], "200")
            self.assertEqual(self.post(PREP + suffix.replace("08:00","07:55"))[0], "400")
        events = self.receipts()
        self.assertEqual([e["stage"] for e in events], ["PREP","FILLED","CANCEL","BREAKEVEN"])
        self.assertTrue(all(e["ref"] == "entry-42" and e["sent"] == 1800000010 for e in events))
        self.assertEqual(self.journal.recent(), [])

    def test_captures_observed_cancel_format_and_short_fixture(self):
        cancel = "🚫 CANCEL Sell Stop: XAUUSD ราคา 3757.62 ไม่ถูกเบรก → ยกเลิกออเดอร์"
        self.assertEqual(self.post(cancel)[0], "200")
        short = PREP.replace("LONG", "SHORT").replace("Buy Stop (ราคา Ask)", "Sell Stop (ราคา Bid)")
        short = short.replace("SL: 3783.06", "SL: 3796.26").replace("TP: 3796.26", "TP: 3783.06")
        self.assertEqual(self.post(short.replace("0.3", "0.01"))[0], "200")
        self.assertEqual(self.receipts()[0]["stage"], "CANCEL")
        self.assertEqual(self.receipts()[1]["lots"], "0.01")
        self.assertEqual(self.journal.recent(), [])

    def test_string_envelope_and_flattened_format(self):
        status, result = self.post(json.dumps(FILLED), media="application/json")
        self.assertEqual((status, result["result"]), ("200", "planb_observed_filled"))
        self.assertEqual(self.post('"' + " ".join(FILLED.split()) + '"')[0], "200")
        self.assertEqual(self.receipts()[0], self.receipts()[1])
