"""Select the existing Mac installation inside the MetaQuotes prefix before imports."""
import os
from pathlib import Path
import runpy
import sys


def select_local(local, user):
    if local.parent.name != "AppData" or local.name != "Local":
        return local
    current = local.parents[1]
    if current.name.casefold() not in ("user", user.casefold()):
        return local
    alternate = user if current.name.casefold() == "user" else "user"
    if not alternate or Path(alternate).name != alternate or alternate in (".", ".."):
        return local
    previous = current.parent / alternate / "AppData/Local"

    def configured(folder):
        root = folder / "MT5ScreenTrader"
        return any((root / name).exists() for name in
                   ("demo-target.json", "trade-target.json", "receiver/route.key", "receiver/alerts.sqlite3"))

    if not configured(local) and configured(previous):
        return previous
    return local


if __name__ == "__main__":
    if sys.argv[1:3] not in (["-m", "bridge"], ["-m", "agent_demo"]):
        raise SystemExit("Missing application module")
    local = Path(os.environ["LOCALAPPDATA"])
    if local == Path(os.environ["USERPROFILE"]) / "AppData/Local":
        os.environ["LOCALAPPDATA"] = str(select_local(local, os.environ["NONG_ZUUS_MAC_USER"]))
    sys.argv = sys.argv[2:]
    runpy.run_module(sys.argv[0], run_name="__main__", alter_sys=True)
