"""Set up an unbound desktop installation without starting the receiver or worker."""
import argparse
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory

from demo_target import DemoTarget, SERVER, read_target, read_trade_target


def runtime_directory():
    return Path(os.environ["LOCALAPPDATA"]) / "MT5ScreenTrader"


def needs_setup(runtime):
    explicit = runtime / "trade-target.json"
    if explicit.exists():
        read_trade_target(explicit)
        return False
    demo = runtime / "demo-target.json"
    if not demo.exists():
        return True
    settings = json.loads(demo.read_text(encoding="utf-8-sig"))
    example = Path(__file__).with_name("demo-target.example.json")
    if settings == json.loads(example.read_text(encoding="utf-8-sig")) and type(settings["login"]) is int:
        return True
    read_target(demo)
    return False


def inspect_connected_account(terminal, *, demo_only=True, require_management=False):
    import MetaTrader5 as mt5

    if not terminal.is_absolute() or terminal.name.lower() != "terminal64.exe" or not terminal.is_file():
        raise ValueError("เลือกไฟล์ terminal64.exe ของ MetaTrader 5 ที่ต้องการใช้")
    try:
        if not mt5.initialize(path=str(terminal), timeout=8000):
            raise ValueError("เชื่อมกับ MT5 ไม่สำเร็จ กรุณาเปิดโปรแกรมและล็อกอินแล้วลองอีกครั้ง")
        info = mt5.terminal_info()
        if not info or not info.connected or Path(info.path) != terminal.parent:
            raise ValueError("ยังเชื่อมกับ MT5 ที่เลือกไม่ได้ กรุณาตรวจการล็อกอินและการเชื่อมต่อ")
        account = mt5.account_info()
        if not account or type(account.login) is not int or account.login <= 0:
            raise ValueError("กรุณาล็อกอินบัญชีใน MT5 แล้วลองอีกครั้ง")
        if demo_only and account.trade_mode != mt5.ACCOUNT_TRADE_MODE_DEMO:
            raise ValueError("กรุณาเลือกบัญชีเดโมใน MT5 สำหรับการผูกบัญชีครั้งแรก")
        kinds = {mt5.ACCOUNT_TRADE_MODE_DEMO: "demo", mt5.ACCOUNT_TRADE_MODE_REAL: "real"}
        if account.trade_mode not in kinds:
            raise ValueError("รองรับเฉพาะบัญชีเดโมและบัญชีจริงของ Castle Market")
        if account.server != SERVER:
            raise ValueError("รองรับเฉพาะ Castle Market กรุณาเลือก CastleMarket-Server แล้วเปิดกราฟ GOLD")
        if account.margin_mode != mt5.ACCOUNT_MARGIN_MODE_RETAIL_HEDGING or not account.trade_allowed:
            raise ValueError("เลือกบัญชีแบบ Hedging ที่มีสิทธิ์เทรด")
        if require_management and not (info.trade_allowed and not info.tradeapi_disabled and account.trade_expert):
            raise ValueError("ยังไม่มีสิทธิ์จัดการไม้ผ่าน API")
        return DemoTarget(account.login, terminal, account.server, kinds[account.trade_mode])
    finally:
        mt5.shutdown()


def inspect_demo_account(terminal):
    return inspect_connected_account(terminal, demo_only=True)


def save_confirmed_demo(target):
    runtime = runtime_directory()
    if inspect_demo_account(target.terminal) != target:
        raise ValueError("บัญชีใน MT5 เปลี่ยนแล้ว กรุณาตรวจและยืนยันบัญชีอีกครั้ง")
    with TemporaryDirectory(dir=runtime) as staging:
        staged = Path(staging) / "demo-target.json"
        staged.write_text(json.dumps({"login": target.login, "server": target.server,
                                      "terminal": str(target.terminal)}, indent=2) + "\n", encoding="utf-8")
        # Preserve any existing account binding, including a profile added while the dialog was open.
        if not needs_setup(runtime):
            raise ValueError("เครื่องนี้มีบัญชีที่ผูกไว้แล้ว กรุณาตรวจการตั้งค่าก่อนเริ่มบอท")
        os.replace(staged, runtime / "demo-target.json")


def bind_open_demo():
    """Bind only a single open demo during initial agent installation."""
    from first_run_ui import terminal_windows
    terminals = terminal_windows()
    if len(terminals) != 1:
        raise ValueError("Open only the intended Castle Market demo terminal")
    candidate = inspect_demo_account(next(iter(terminals)))
    runtime = runtime_directory()
    if needs_setup(runtime):
        save_confirmed_demo(candidate)
        return "bound"
    path = runtime / "trade-target.json"
    previous = read_trade_target(path) if path.exists() else read_target(runtime / "demo-target.json")
    if candidate.identity != previous.identity:
        raise ValueError("Existing demo setup differs. Do not overwrite it.")
    return "verified"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("status", "setup", "bind-open-demo"))
    args = parser.parse_args()
    try:
        unbound = needs_setup(runtime_directory())
        if args.action == "bind-open-demo":
            print(bind_open_demo())
        elif args.action == "status":
            print("unconfigured" if unbound else "configured")
        elif unbound:
            from first_run_ui import run_setup
            print("bound" if run_setup() else "cancelled")
        else:
            return 1
    except (OSError, ValueError, TypeError, KeyError):
        # No account fields or local paths on stdout. The desktop button supplies recovery text.
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
