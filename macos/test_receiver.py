"""Isolated integration test under Wine. No ngrok, MT5, or production journal."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from datetime import datetime, timezone
from urllib.request import Request, urlopen
from urllib.error import HTTPError
import unittest
from unittest.mock import patch
import os


class LocalIngress(unittest.TestCase):
    def test_local(self):
        with TemporaryDirectory() as tmp:
            os.environ["LOCALAPPDATA"] = tmp
            import bridge
            import receiver
            self.assertTrue(bridge.STATE.is_relative_to(Path(tmp)))
            self.enterContext(patch("bridge.bot_status.clock_status", return_value=(1, "test")))
            service = bridge.Bridge()
            self.assertFalse(service.status()["active"])
            self.assertIsNone(service.serving)
            service.receive()
            root = "http://127.0.0.1:8765"
            with urlopen(root + "/healthz", timeout=3) as response:
                self.assertEqual(json.load(response)["mode"], "record-only")
            with patch.object(receiver, "receiver_public_url", return_value="https://test.invalid"):
                test_id = service.handle(dict(action="link", public="https://test.invalid", save=True))
            self.assertFalse(service.status()["test"])
            req = Request(root + receiver.route(bridge.STATE),
                          json.dumps(dict(event="TEST", signal_id=test_id,
                                          sent_at=datetime.now(timezone.utc).isoformat())).encode(),
                          {"Content-Type":"application/json"})
            with self.assertRaises(HTTPError) as denied:
                urlopen(req, timeout=3)
            self.assertEqual(denied.exception.code, 403)
            denied.exception.close()
            req.add_header("X-Forwarded-For", sorted(receiver.SENDERS)[0])
            req.add_header("X-Forwarded-Proto", "https")
            for status in ("recorded", "duplicate"):
                with urlopen(req, timeout=3) as response:
                    self.assertEqual(json.load(response)["result"], status)
            self.assertTrue(service.status()["test"])
            with patch.object(receiver, "receiver_public_url", return_value="https://test.invalid"):
                other = service.handle(dict(action="link", public="https://test.invalid", save=True))
            self.assertNotEqual(other, test_id)
            self.assertFalse(service.status()["test"])
            self.assertTrue(bridge.STOP.is_file())
            with patch.object(receiver, "receiver_public_url", return_value="https://test.invalid"), self.assertRaises(ValueError):
                service.start("a" * 64)
            with self.assertRaises(ValueError):
                service.handle(dict(action="approve", challenge=""))
            service.close()
            self.assertFalse(service.serving.is_alive())
            self.assertFalse(service.channels)


if __name__ == "__main__":
    unittest.main()
