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
            identity = "a"*64
            inspect = bridge.bot_status.inspect_state
            def snapshot(state):
                s = inspect(state)
                from dataclasses import replace
                return replace(s, terminal=bridge.bot_status.TerminalStatus("", "demo", False, identity))
            self.enterContext(patch("bridge.bot_status.inspect_state",side_effect=snapshot))
            self.enterContext(patch("bridge.receiver.check_tunnel",return_value="ready"))
            service = bridge.Bridge()
            self.assertFalse(service.status()["active"])
            self.assertIsNone(service.serving)
            service.receive()
            root = "http://127.0.0.1:8765"
            with urlopen(root + "/healthz", timeout=3) as response:
                self.assertEqual(json.load(response)["mode"], "record-only")
            with patch.object(receiver, "receiver_public_url", return_value="https://test.invalid"):
                with self.assertRaises(ValueError):
                    service.handle(dict(action="link",public="https://test.invalid",save=True,identity="b"*64))
                test_id = service.handle(dict(action="link",public="https://test.invalid",save=True,identity=identity))
            self.assertFalse(service.status()["test"])
            req = Request(root + receiver.route(bridge.STATE),
                          json.dumps(dict(event="TEST", signal_id=test_id,
                                          sent_at=datetime.now(timezone.utc).isoformat(),
                                          entry="3000.15",sl="2994.00",tp="3006.15")).encode(),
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
            service.update_tunnel("unavailable")
            paused = service.status()
            self.assertEqual(paused["test_id"], test_id)
            self.assertTrue(paused["retrying"])
            self.assertFalse(paused["test"] or paused["connected"])
            service.update_tunnel("ready")
            self.assertTrue(service.status()["test"])
            with patch.object(receiver, "receiver_public_url", return_value="https://test.invalid"):
                self.assertTrue(service.status()["progress"]["tested"])
                other = service.handle(dict(action="link",public="https://test.invalid",save=True,identity=identity))
                self.assertFalse(service.status()["progress"]["tested"])
            self.assertNotEqual(other, test_id)
            self.assertFalse(service.status()["test"])
            self.assertTrue(bridge.STOP.is_file())
            with patch.object(receiver, "receiver_public_url", return_value="https://test.invalid"), self.assertRaises(ValueError):
                service.start("a" * 64)
            with self.assertRaises(ValueError):
                service.handle(dict(action="approve", challenge=""))
            service.update_tunnel("url-changed")
            stale = service.status()
            self.assertFalse(stale["test_id"])
            self.assertIn("Webhook",stale["test_error"])
            service.close()
            self.assertFalse(service.serving.is_alive())
            self.assertFalse(service.channels)


if __name__ == "__main__":
    unittest.main()
