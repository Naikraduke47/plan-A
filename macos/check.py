"""Run software tests from the checkout. No account required."""
import os
import subprocess
import sys
from runtime import command, wine_env, ROOT

if __name__ == "__main__":
    for module in ("tests_wine", "test_receiver"):
        subprocess.run(command("-m", module), env=wine_env(), cwd=ROOT, check=True, timeout=120)
    subprocess.run([sys.executable, "-B", "-m", "unittest", "test_update_kit"],
                   cwd=ROOT / "mt5-screen-trader", check=True, timeout=60)
    subprocess.run([sys.executable, "-B", "-m", "unittest", "test_panel_mac", "test_tunnel", "test_demo", "test_updates"],
                   cwd=ROOT / "macos",
                   env=dict(os.environ, QT_QPA_PLATFORM="offscreen"), check=True, timeout=60)
