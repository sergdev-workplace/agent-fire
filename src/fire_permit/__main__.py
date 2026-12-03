"""Точка входа CLI: `python -m fire_permit ...` (команды — в `fire_permit.cli`)."""

from __future__ import annotations

import sys

from fire_permit.cli import main

if __name__ == "__main__":
    sys.exit(main())
