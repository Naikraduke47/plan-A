"""Build and check the portable developer kit, including tests but no user state."""
from pathlib import Path
import subprocess
import sys
import tempfile
import zipfile

ROOT = Path(__file__).resolve().parents[1]
FILES = """signals.py planb.py entry_price.py trade_policy.py order_management.py receiver.py
releases.py update_kit.py VERSION QUICKSTART-2.md test_portable_policy.py test_planb.py test_planb_examples.py
test_releases.py test_fixtures/planb_examples.txt""".split()


def main():
    out = ROOT / "dist/NONG-ZUUS-Mac-Core.zip"
    out.parent.mkdir(exist_ok=True)
    with zipfile.ZipFile(out,"w",zipfile.ZIP_DEFLATED) as kit:
        for name in FILES:
            kit.write(ROOT / "mt5-screen-trader" / name,"mt5-screen-trader/"+name)
        kit.write(ROOT / 'macos/CORE.md', 'macos/README.md')
        for name in ['test_core.py', 'package_core.py']:
            kit.write(ROOT / "macos" / name,"macos/"+name)
    with tempfile.TemporaryDirectory() as temp, zipfile.ZipFile(out) as kit:
        kit.extractall(temp)
        subprocess.run([sys.executable,"-I","-B","-S","macos/test_core.py"],cwd=temp,check=True)
    print(out)


if __name__ == "__main__":
    main()
