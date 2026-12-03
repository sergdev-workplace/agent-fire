"""Поиск ресурсов проекта (`config/`, `prompts/`) локально, в worktree и в Docker."""

from __future__ import annotations

import os
from pathlib import Path

_SOURCE_ROOT = Path(__file__).resolve().parents[2]  # корень репозитория при запуске из исходников


class ResourceNotFoundError(FileNotFoundError):
    pass


def find_resource(relative: str | Path, *, env_var: str | None = None) -> Path:
    """`$env_var`, иначе `./<relative>`, иначе `<корень исходников>/<relative>`."""
    if env_var and (value := os.environ.get(env_var)):
        return Path(value)
    candidates = [Path.cwd() / relative, _SOURCE_ROOT / relative]
    for path in candidates:
        if path.exists():
            return path
    hint = f" Укажите путь в переменной {env_var}." if env_var else ""
    raise ResourceNotFoundError(
        f"не найден {relative}; искали: " + ", ".join(str(p) for p in candidates) + "." + hint
    )
