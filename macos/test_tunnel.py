"""Check native relay controls without a credential, network, or running ngrok."""
import errno
import socket
from unittest import TestCase
from unittest.mock import MagicMock, Mock, patch
import tunnel
from runtime import check_loopback_port, wine_env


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

    @patch("runtime.socket.socket")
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

    @patch("runtime.socket.socket")
    @patch("tunnel.subprocess.Popen")
    def test_foreign_agent_is_left_alone(self, launch, sock):
        sock.return_value.__enter__.return_value.bind.side_effect = OSError
        with self.assertRaises(RuntimeError):
            tunnel.launch()
        launch.assert_not_called()

    def test_restart_after_server_closes_connection(self):
        with socket.socket() as listener:
            listener.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            listener.bind(("127.0.0.1", 0))
            listener.listen(1)
            addr = listener.getsockname()
            with socket.create_connection(addr, timeout=1) as client:
                peer, _ = listener.accept()
                peer.close()
                self.assertEqual(client.recv(1), b"")
        # TIME_WAIT must not block a new session or an immediate update.
        check_loopback_port(addr[1])
        with socket.socket() as restarted:
            restarted.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            restarted.bind(addr)
            restarted.listen(1)

    def test_existing_listener_survives_probe(self):
        with socket.socket() as listener:
            listener.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            listener.bind(("127.0.0.1", 0))
            listener.listen(3)
            addr = listener.getsockname()
            with self.assertRaises(OSError) as caught:
                check_loopback_port(addr[1])
            self.assertEqual(caught.exception.errno, errno.EADDRINUSE)
            with socket.create_connection(addr, timeout=1):
                pass

    @patch("runtime.socket.socket")
    def test_only_retry_after_definite_refusal(self, factory):
        for status in (0, errno.ETIMEDOUT, errno.EACCES, errno.ECONNREFUSED):
            with self.subTest(status=status):
                first, probe, retry = [Mock() for _ in range(3)]
                first.bind.side_effect = OSError(errno.EADDRINUSE, "busy")
                probe.connect_ex.return_value = status
                factory.side_effect = [MagicMock(__enter__=Mock(return_value=s))
                                       for s in (first, probe, retry)]
                if status == errno.ECONNREFUSED:
                    check_loopback_port(4040)
                    retry.setsockopt.assert_called_once_with(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
                    retry.bind.assert_called_once_with(("127.0.0.1", 4040))
                else:
                    with self.assertRaises(OSError):
                        check_loopback_port(4040)
                    retry.bind.assert_not_called()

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
