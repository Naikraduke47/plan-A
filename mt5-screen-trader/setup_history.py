"""Installation milestones, independent of release, session and trading consent."""
import hashlib
import json
import os
import re
from tempfile import NamedTemporaryFile
import time

FORMS = ("BUY", "SELL", "BUY STOP", "SELL STOP")
STEPS = (*FORMS, "system", "test", "demo", "skip", "bound", "price", "ngrok", "checked", "connected", "cli")


def valid_identity(value):
    return isinstance(value, str) and bool(re.fullmatch("[0-9a-f]{64}", value))


class Progress:
    """Only store timestamps. A new-format record, even empty, supersedes all legacy files."""
    keys = STEPS

    def __init__(self, state, identity):
        self.identity = identity
        root = state.parent / "setup-history"
        self.path = root / "shared" / ((identity if valid_identity(identity) else "invalid") + ".json")
        self.times = {}
        if not valid_identity(identity):
            return
        try:
            self.times = self._read(self.path)
        except FileNotFoundError:
            self.times = self._legacy(root)
        except (OSError, ValueError):
            pass

    def _read(self, path):
        data = json.loads(path.read_text(encoding="ascii"))
        if not isinstance(data, dict):
            raise ValueError("invalid history")
        now = time.time()
        return {k: v for k, v in data.items() if k in self.keys and type(v) is int and 0 < v <= now}

    def _legacy(self, root):
        # Old Mac builds cleared the scoped TEST file just by opening the receiver.
        # A newer empty file does not undo a prior receipt for the exact same route.
        result = {}
        try:
            versions = sorted((d for d in root.iterdir() if re.fullmatch(r"\d{1,6}\.\d{1,6}\.\d{1,6}", d.name)),
                              key=lambda d: tuple(map(int, d.name.split("."))))
            for directory in versions:
                try:
                    row = self._read(directory / self.path.name)
                except FileNotFoundError:
                    continue
                # Never combine separate incomplete rehearsals into a full pass.
                for group in (FORMS, ("demo", "skip"), ("test", "cli"), ("checked", "system", "price", "connected")):
                    if any(k in row for k in group):
                        for key in group:
                            result.pop(key, None)
                result.update(row)
        except (OSError, ValueError):
            return {}
        return result

    def recent(self, key, seconds=86400):
        return key in self.times and 0 <= time.time() - self.times[key] <= seconds

    def rehearsed(self):
        return all(form in self.times for form in FORMS)

    def save(self, passed=(), clear=()):
        if not valid_identity(self.identity):
            return False
        data = {k: v for k, v in self.times.items() if k not in clear}
        data.update({k: int(time.time()) for k in passed if k in self.keys})
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            with NamedTemporaryFile("w", dir=self.path.parent, delete=False) as f:
                json.dump(data, f)
            os.replace(f.name, self.path)
        except OSError:
            return False
        self.times = data
        return True


def test_proof(state, identity):
    """Keep the original Mac binding so a verified endpoint survives upgrades."""
    if not valid_identity(identity):
        return None
    try:
        url = (state / "webhook-url.txt").read_bytes()
        route = (state / "route.key").read_bytes()
    except OSError:
        return None
    if not url or not route:
        return None
    scope = hashlib.sha256(b"mac-test-v1\0" + identity.encode() + b"\0" + url + b"\0" + route)
    return Progress(state, scope.hexdigest())


def windows_receipt(state, history):
    proof = test_proof(state, history.identity)
    if not proof:
        return None
    if proof.path.exists() or "test" in proof.times:
        return proof.times.get("test")
    # Old Windows panels only recorded a per-account timestamp. Accept it only
    # when both existing endpoint files predate that check. New checks are scoped.
    stamp = history.times.get("test")
    try:
        if not stamp or any((state / name).stat().st_mtime > stamp for name in ("webhook-url.txt", "route.key")):
            return None
        url = (state / "webhook-url.txt").read_text(encoding="ascii")
        key = (state / "route.key").read_text(encoding="ascii")
        if re.fullmatch(r"https://[a-zA-Z0-9.-]+/tv/[a-zA-Z0-9_-]{43}", url) and url.endswith("/"+key):
            return stamp
    except (OSError, UnicodeError):
        pass
    return None
