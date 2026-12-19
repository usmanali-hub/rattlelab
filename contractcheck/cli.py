"""Command line: python -m contractcheck check module.py"""

from __future__ import annotations

import argparse
import sys

from .checker import check


def main(argv=None):
    parser = argparse.ArgumentParser(
        prog="contractcheck",
        description="Runtime contract checking in the style of Rattle's "
        "requires/ensures. Checking is not proving.",
    )
    subparsers = parser.add_subparsers(dest="command", required=True)
    check_parser = subparsers.add_parser(
        "check", help="run a module's example_* contract examples"
    )
    check_parser.add_argument("module", help="path to a Python module file")

    args = parser.parse_args(argv)
    if args.command == "check":
        passed, report = check(args.module)
        print(report)
        return 0 if passed else 1
    return 2


if __name__ == "__main__":
    sys.exit(main())
