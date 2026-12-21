"""Exercise the 17 supplied PlanB alerts against the receiver and temporary SQLite."""

import io
import json
import re
import unittest
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path
from tempfile import TemporaryDirectory

import receiver
from signals import Journal


FIXTURE = Path(__file__).with_name("test_fixtures") / "planb_examples.txt"


def observation(stage, **fields):
    return {"stage": stage, "symbol": "XAUUSD", **fields}


def same_bar(*events):
    return {"stage": "SAME_BAR", "events": list(events)}


BUY_FILLED = observation(
    "FILLED", side="BUY", entry="2650.20", sl="2645.20", tp="2655.20",
    lots="0.6",
)
SELL_FILLED = observation(
    "FILLED", side="SELL", entry="2649.80", sl="2654.80", tp="2644.80",
    lots="0.6",
)
BREAKEVEN = observation("BREAKEVEN", reached_r="0.7", move_sl_to="2650.20")
BREAKEVEN_HIT = observation("BREAKEVEN_HIT", closed="2650.20", result_r="0.00")

EXPECTED = {
    1: dict(BUY_FILLED, stage="PREP", expires_thai="10:06:00"),
    2: dict(SELL_FILLED, stage="PREP", expires_thai="10:06:00"),
    3: observation("CANCEL", side="BUY", entry="2650.20"),
    4: observation("CANCEL", side="SELL", entry="2649.80"),
    5: BUY_FILLED,
    6: SELL_FILLED,
    7: same_bar(BUY_FILLED, observation("TAKE_PROFIT_HIT", closed="2655.20", result_r="1.00")),
    8: same_bar(BUY_FILLED, observation("STOP_LOSS_HIT", closed="2645.20", result_r="-1.00")),
    9: same_bar(SELL_FILLED, observation("TAKE_PROFIT_HIT", closed="2644.80", result_r="1.00")),
    10: same_bar(SELL_FILLED, observation("STOP_LOSS_HIT", closed="2654.80", result_r="-1.00")),
    11: same_bar(
        dict(BUY_FILLED, entry="2650.70", gap="0.50", planned_entry="2650.20"),
        observation("STOP_LOSS_HIT", closed="2645.20", result_r="-1.10"),
    ),
    12: dict(SELL_FILLED, entry="2649.30", gap="0.50", planned_entry="2649.80"),
    13: dict(BUY_FILLED, stage="SIGNAL"),
    14: dict(SELL_FILLED, stage="SIGNAL"),
    15: BREAKEVEN,
    16: BREAKEVEN_HIT,
    17: same_bar(BREAKEVEN, BREAKEVEN_HIT),
}


class PlanBExampleTests(unittest.TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        state = Path(folder.name)
        self.app = receiver.application(state)
        self.path = receiver.route(state)
        self.journal = Journal(state / "alerts.sqlite3")
        # A demo worker lease is active in SQLite, but no worker process is started.
        self.journal.announce("demo")

    @staticmethod
    def examples():
        source = FIXTURE.read_text(encoding="utf-8")
        _, *parts = re.split(r"(?m)^\[(\d{2})\] [^\n]+\n", source)
        return [(int(number), body.strip()) for number, body in zip(parts[::2], parts[1::2], strict=True)]

    def post(self, body, media="text/plain; charset=utf-8"):
        data = body.encode("utf-8")
        env = {
            "PATH_INFO": self.path,
            "REQUEST_METHOD": "POST",
            "REMOTE_ADDR": min(receiver.SENDERS),
            "wsgi.url_scheme": "https",
            "CONTENT_TYPE": media,
            "CONTENT_LENGTH": str(len(data)),
            "wsgi.input": io.BytesIO(data),
        }
        statuses = []
        result = self.app(env, lambda status, headers: statuses.append(status))
        return statuses[0], json.loads(b"".join(result))

    def receipts(self):
        with closing(self.journal.connect()) as db:
            rows = db.execute("SELECT event_json FROM planb_receipts ORDER BY id")
            return [json.loads(row["event_json"]) for row in rows]

    def test_all_17_user_examples_are_recorded_in_order_without_queuing_orders(self):
        examples = self.examples()
        self.assertEqual([number for number, _ in examples], list(range(1, 18)))
        for number, body in examples:
            with self.subTest(example=number):
                expected = EXPECTED[number]
                before = self.receipts()
                status, response = self.post(body)
                self.assertEqual(status, "200 OK", response)
                self.assertEqual(response["result"], "planb_observed_" + expected["stage"].lower())
                self.assertEqual(response["mode"], "record-only")
                self.assertEqual(self.receipts(), before + [expected])
                self.assertEqual(self.journal.recent(), [])
        self.assertEqual(len(self.receipts()), 17)

    def test_single_url_pine_headers_preserve_all_examples_in_both_versions(self):
        expected = []
        for number, body in self.examples():
            for version in ("V2", "V3"):
                with self.subTest(example=number, version=version):
                    status, result = self.post(f"PlanB-Version: {version}\n{body}")
                    self.assertEqual(status, "200 OK", result)
                    expected.append(dict(EXPECTED[number], version=version.lower()))
        self.assertEqual(self.receipts(), expected)
        self.assertEqual(self.journal.recent(), [])

    def test_invalid_mixed_messages_leave_all_receipts_untouched(self):
        examples = dict(self.examples())
        self.assertEqual(self.post(examples[5])[0], "200 OK")
        fill, exit_alert = examples[7].split("\n\n")
        bad_exit = exit_alert.replace("Result: 1.00 R", "Result: invalid R")
        for label, body in (
            ("valid fill then malformed exit", fill + "\n\n" + bad_exit),
            ("malformed exit then valid fill", bad_exit + "\n\n" + fill),
            ("recognized events in reverse order", exit_alert + "\n\n" + fill),
            ("valid pair followed by extra event", examples[7] + "\n\n" + examples[15]),
        ):
            with self.subTest(message=label):
                status, response = self.post(body)
                self.assertEqual(status, "400 Bad Request", response)
                self.assertEqual(self.receipts(), [BUY_FILLED])
                self.assertEqual(self.journal.recent(), [])

    def test_legacy_test_json_is_still_recorded_without_queuing(self):
        body = {
            "event": "TEST",
            "signal_id": "legacy-test",
            "sent_at": datetime.now(timezone.utc).isoformat(),
        }
        status, response = self.post(json.dumps(body), "application/json")
        self.assertEqual((status, response["result"], response["mode"]), ("200 OK", "recorded", "record-only"))
        self.assertEqual([(row["id"], row["status"]) for row in self.journal.recent()], [("legacy-test", "recorded")])
        self.assertEqual(self.receipts(), [])

    def test_legacy_trade_json_is_still_queued_once(self):
        body = {
            "signal_id": "legacy-trade",
            "symbol": "GOLD",
            "side": "BUY",
            "sent_at": datetime.now(timezone.utc).isoformat(),
            "lots": "0.01",
            "sl": "2645.20",
            "tp": "2655.20",
        }
        for expected in ("queued", "duplicate"):
            status, response = self.post(json.dumps(body), "application/json")
            self.assertEqual((status, response["result"], response["mode"]), ("200 OK", expected, "demo"))
        self.assertEqual([(row["id"], row["status"]) for row in self.journal.recent()], [("legacy-trade", "queued")])
        self.assertEqual(self.receipts(), [])


if __name__ == "__main__":
    unittest.main()
