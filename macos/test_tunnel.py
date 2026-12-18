"""Check native relay controls without a credential, network, or running ngrok."""
from unittest import TestCase
from unittest.mock import Mock, patch
import tunnel
from runtime import wine_env


class TunnelTests(TestCase):
    @patch("tunnel.receiver.receiver_public_url", return_value="https://example.invalid")
    @patch("tunnel.receiver.verify_public_health")
    def test_native_record_health_matches_current_agent_and_url(self, check, url):
        agent = Mock()
        agent.poll.return_value = None
        addr = url.return_value
        check.side_effect = [RuntimeError(), None]
        self.assertTrue(tunnel.record_health(agent, addr))
        check.assert_called_with(addr, "record-only", timeout=3)
        check.side_effect = None
        url.side_effect = [addr, "https://changed.invalid"]
        self.assertFalse(tunnel.record_health(agent, addr))
        agent.poll.return_value = 1
        self.assertFalse(tunnel.record_health(agent, addr))

    @patch("tunnel.socket.socket")
    @patch("tunnel.Keyring")
    @patch("tunnel.subprocess.Popen")
    def test_token_only_in_ngrok_child_environment(self, launch, keyring, sock):
        keyring.return_value.get_password.return_value = "fake-token"
        tunnel.launch()
        args = launch.call_args.args[0]
        self.assertIn("--inspect=false", args)
        self.assertNotIn("fake-token", str(args))
        self.assertEqual(launch.call_args.kwargs["env"]["NGROK_AUTHTOKEN"], "fake-token")
        with patch.dict("os.environ", NGROK_AUTHTOKEN="fake-token", NONG_ZUUS_MANAGE="1"):
            self.assertNotIn("NONG_ZUUS_MANAGE", wine_env())
            self.assertNotIn("NGROK_AUTHTOKEN", wine_env())

    @patch("tunnel.socket.socket")
    @patch("tunnel.subprocess.Popen")
    def test_foreign_agent_is_left_alone(self, launch, sock):
        sock.return_value.__enter__.return_value.bind.side_effect = OSError
        with self.assertRaises(RuntimeError):
            tunnel.launch()
        launch.assert_not_called()

    @patch("tunnel.receiver.receiver_public_url", return_value="https://example.invalid")
    @patch("tunnel.receiver.verify_public_health")
    def test_checks_record_only_and_agent_liveness_before_publish(self, health, url):
        agent = Mock()
        agent.poll.return_value = None
        self.assertEqual(tunnel.verify(agent), url.return_value)
        health.assert_called_once_with(url.return_value, "record-only")
        agent.poll.return_value = 1
        with self.assertRaises(RuntimeError):
            tunnel.verify(agent)
