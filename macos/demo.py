"""Run the operator-supervised demo acceptance in MT5's own Wine prefix."""
import argparse
import subprocess
import sys

from runtime import ROOT, command, wine_env


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--demo-orders", required=True, action="store_true",
                        help="send the four Castle Market demo orders when the matching alerts arrive")
    parser.add_argument("--test-id", required=True, help="fresh TradingView TEST signal_id")
    args = parser.parse_args()
    return subprocess.call(command("-m", "agent_demo", "--demo-orders", "--test-id", args.test_id),
                           cwd=ROOT, env=wine_env())


if __name__ == "__main__":
    sys.exit(main())
