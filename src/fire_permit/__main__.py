"""Точка входа CLI: `python -m fire_permit ...`.

Каркас (задание BOOTSTRAP). Команды run/eval появятся в заданиях CLI_DOCKER и EVAL
(см. docs/ROADMAP.md).
"""

from __future__ import annotations

import argparse
import sys

from fire_permit import __version__


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="fire-permit",
        description="Проверка заявок на огневые работы по регламенту.",
    )
    parser.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    parser.parse_args(argv)
    parser.print_help()
    return 0


if __name__ == "__main__":
    sys.exit(main())
