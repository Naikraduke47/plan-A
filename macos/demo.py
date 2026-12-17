"""Run the operator-supervised demo acceptance in MT5's own Wine prefix."""
import argparse
import subprocess
import sys

from runtime import ROOT, command, wine_env


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--demo-once", action="store_true", help="Installation: one demo BUY 0.01 and verify closure")
    mode.add_argument("--demo-orders", action="store_true", help="Full test: four demo orders")
    parser.add_argument("--test-id", required=True, help="fresh TradingView TEST signal_id")
    args = parser.parse_args()
    flag = "--demo-orders" if args.demo_orders else "--demo-once"
    from install import exclusive, SUPPORT
    with exclusive(SUPPORT / "demo.lock"):
        return subprocess.call(command("-m", "agent_demo", flag, "--test-id", args.test_id),
                           cwd=ROOT, env=wine_env())


if __name__ == "__main__":
    sys.exit(main())
