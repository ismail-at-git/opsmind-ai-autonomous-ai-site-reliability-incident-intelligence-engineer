"""Command-line entry point. Commands are added when the feature behind them exists."""

import argparse
from collections.abc import Sequence

from opsmind.doctor import Status, run_checks


def doctor() -> int:
    checks = run_checks()
    for check in checks:
        print(f"[{check.status:<11}] {check.name:<15} {check.detail}")
    problems = [check.name for check in checks if check.status is not Status.OK]
    if problems:
        print(f"\nNot ready: {', '.join(problems)}")
        return 1
    print("\nAll checks passed.")
    return 0


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="opsmind")
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("doctor", help="check local prerequisites without changing anything")
    parser.parse_args(argv)
    return doctor()
