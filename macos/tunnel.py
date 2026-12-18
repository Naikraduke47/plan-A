"""Native ngrok lifecycle. Keep credentials out of Wine, argv and the checkout."""
import os
from pathlib import Path
import socket
import subprocess
import sys
import time

from keyring.backends.macOS import Keyring
from runtime import CORE, ENV

sys.path.insert(0, str(CORE))
os.environ.setdefault("LOCALAPPDATA", str(Path.home() / "Library/Application Support"))
import receiver

SERVICE = "com.naikraduke.nong-zuus"
ACCOUNT = "ngrok"


def save_token(token):
    if not token or any(c.isspace() for c in token):
        raise ValueError("กรุณาตรวจ Authtoken")
    Keyring().set_password(SERVICE, ACCOUNT, token)


def launch():
    with socket.socket() as sock:
        try:
            sock.bind(("127.0.0.1", 4040))
        except OSError:
            raise RuntimeError("พอร์ต 4040 มีโปรแกรมอื่นใช้อยู่") from None
    token = Keyring().get_password(SERVICE, ACCOUNT)
    args = [str(ENV / "ngrok"), "http", "http://127.0.0.1:8765", "--inspect=false"]
    env = os.environ.copy()
    if token:
        args.append("--config=" + str(CORE / "ngrok-record-only.yml"))
        env["NGROK_AUTHTOKEN"] = token
    elif "NGROK_AUTHTOKEN" not in env and not (Path.home() / "Library/Application Support/ngrok/ngrok.yml").is_file():
        raise RuntimeError("กดตั้งค่า ngrok แล้วใส่ Authtoken บนเครื่องก่อน")
    return subprocess.Popen(args, env=env, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                            stderr=subprocess.DEVNULL)


def verify(process, mode="record-only", retries=20):
    for _ in range(retries):
        if process.poll() is not None:
            break
        try:
            url = receiver.receiver_public_url()
            receiver.verify_public_health(url, mode)
            if process.poll() is None:
                return url
        except (OSError, ValueError, RuntimeError, KeyError):
            pass
        time.sleep(0.5)
    raise RuntimeError("ตรวจ HTTPS ไม่ผ่าน กรุณาตรวจโทเคน ngrok และอินเทอร์เน็ต")


def record_health(agent, address):
    """Only the current panel-owned record-only endpoint, never a cached result."""
    for _ in range(2):
        try:
            if agent.poll() is not None or receiver.receiver_public_url() != address:
                return False
            receiver.verify_public_health(address, "record-only", timeout=3)
            return agent.poll() is None and receiver.receiver_public_url() == address
        except (OSError, ValueError, RuntimeError, KeyError, TypeError):
            continue
    return False
