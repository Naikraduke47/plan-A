"""Build from an explicit source manifest. Never include runtime data or user profiles."""
from pathlib import Path
import hashlib
import os
import re
import subprocess
import sys
import tempfile
import zipfile

ROOT = Path(__file__).resolve().parents[1]
SOURCE = ROOT / "mt5-screen-trader"
FILES = """
activity.py agent_demo.py bot-control.ps1 bot_status.py
check_demo.py demo_pending_once.py demo_target.py desktop_panel.py
enable-planb-check.ps1 entry_price.py first_run.py first_run_ui.py
install-agent.ps1 link-ngrok-private.ps1 mt5_accounts.py mt5_screen.py mt5_worker.py
order_management.py panel_state.py planb_actions.py planb_demo_check.py
planb_order_once.py planb_pending.py planb.py planb_rehearsal.py
preview_orders.py receiver.py releases.py session_confirmation.py
setup-assistant.ps1 setup_panel.py setup-windows.ps1 signals.py
start-receiver.ps1 status-shortcut.ps1 test_agent_demo.py test_bot_status.py
test_castle_preview.py test_demo_target.py test_desktop_pending.py test_desktop_worker.py
test_desktop_recheck.py test_entry_price.py test_first_run_button.py test_first_run.py test_first_run_ui.py
test_mt5_accounts.py test_order_form.py test_panel.py test_planb_demo_check.py test_planb_examples.py
test_planb_order_once.py test_planb.py test_portable_policy.py test_session_start.py
test_terminal_ready.py test_trading_clock.py test_worker.py trade_policy.py
trading_clock.py watch_entry.py windows_power.py test_releases.py test_setup_panel.py
requirements-windows.txt VERSION TradingView-test.json demo-target.example.json
ngrok-record-only.yml test_fixtures/planb_examples.txt QUICKSTART-2.md
""".split()


def build(test=False):
    version = (SOURCE / "VERSION").read_text(encoding="ascii").strip()
    assert re.fullmatch(r"[0-9]+\.[0-9]+\.[0-9]+", version)
    compiler = Path(os.environ["SystemRoot"]) / "Microsoft.NET/Framework64/v4.0.30319/csc.exe"
    destination = ROOT / "dist/NONG-ZUUS-Setup.exe"
    destination.parent.mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory() as tmp:
        archive = Path(tmp) / "kit.zip"
        with zipfile.ZipFile(archive,"w",zipfile.ZIP_DEFLATED) as kit:
            for name in FILES:
                src = SOURCE / name
                if src.is_symlink() or not src.resolve().is_relative_to(SOURCE.resolve()):
                    raise ValueError(name)
                kit.write(src,name)
        with zipfile.ZipFile(archive) as kit:
            if kit.testzip() or set(kit.namelist()) != set(FILES):
                raise ValueError("bad payload")
            if test:
                scratch = Path(tmp) / "test"
                kit.extractall(scratch)
                subprocess.run([sys.executable,"-B","-m","unittest","discover","-q"],
                               cwd=scratch,check=True)
        cs = Path(__file__).with_name("Setup.cs").read_text(encoding="utf-8")
        cs = cs.replace("@@HASH@@",hashlib.sha256(archive.read_bytes()).hexdigest().upper())
        (Path(tmp)/"Setup.cs").write_text(cs.replace("@@VERSION@@",version),encoding="utf-8-sig")
        subprocess.run([compiler,"/nologo","/target:exe","/platform:x64","/optimize+",
                        "/r:System.IO.Compression.dll","/r:System.Windows.Forms.dll",
                        "/resource:kit.zip,payload.zip","/out:"+str(destination),"Setup.cs"],
                       cwd=tmp,check=True)
    subprocess.run([destination,"--verify"],check=True)
    print(destination,hashlib.sha256(destination.read_bytes()).hexdigest())


if __name__ == "__main__":
    build("--test" in sys.argv[1:])
