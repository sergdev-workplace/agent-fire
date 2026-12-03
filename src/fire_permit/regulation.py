"""Загрузка регламента из YAML и сверка с зарегистрированными проверками."""

from __future__ import annotations

import os
from pathlib import Path

import yaml
from pydantic import ValidationError

from fire_permit.logic.rules import CHECKS
from fire_permit.models import Regulation

ENV_VAR = "REGULATION_PATH"
_RELATIVE = Path("config") / "regulation.yaml"


class RegulationError(ValueError):
    """Регламент не прочитан или не согласован с кодом. Сообщение — для человека."""


def default_regulation_path() -> Path:
    """`$REGULATION_PATH`, иначе `./config/regulation.yaml`, иначе рядом с исходниками."""
    if env := os.environ.get(ENV_VAR):
        return Path(env)
    candidates = [Path.cwd() / _RELATIVE, Path(__file__).resolve().parents[2] / _RELATIVE]
    for path in candidates:
        if path.is_file():
            return path
    raise RegulationError(
        "не найден файл регламента; искали: "
        + ", ".join(str(p) for p in candidates)
        + f". Укажите путь в переменной {ENV_VAR}."
    )


def check_against_registry(regulation: Regulation) -> list[str]:
    """Расхождения между YAML и кодом: пункты без проверок, проверки без пунктов, параметры."""
    errors: list[str] = []
    config_ids = {r.id for r in regulation.rules}
    for spec in regulation.rules:
        check = CHECKS.get(spec.id)
        if check is None:
            errors.append(f"для пункта {spec.id} нет функции проверки в logic/rules.py")
            continue
        missing = [p for p in check.params if p not in spec.params]
        if missing:
            errors.append(f"у пункта {spec.id} не заданы параметры: {', '.join(missing)}")
        extra = sorted(set(spec.params) - set(check.params))
        if extra:
            errors.append(f"у пункта {spec.id} неизвестные параметры: {', '.join(extra)}")
    errors.extend(
        f"проверка {rule_id} есть в коде, но пункта нет в регламенте "
        "(чтобы отключить пункт, используйте enabled: false)"
        for rule_id in sorted(set(CHECKS) - config_ids)
    )
    return errors


def parse_regulation(text: str, *, source: str = "<строка>") -> Regulation:
    try:
        data = yaml.safe_load(text)
    except yaml.YAMLError as exc:
        raise RegulationError(f"{source}: некорректный YAML: {exc}") from exc
    if not isinstance(data, dict):
        raise RegulationError(f"{source}: ожидался словарь с полями регламента")
    try:
        regulation = Regulation.model_validate(data)
    except ValidationError as exc:
        raise RegulationError(f"{source}: регламент не прошёл проверку:\n{exc}") from exc
    errors = check_against_registry(regulation)
    if errors:
        raise RegulationError(f"{source}: " + "; ".join(errors))
    return regulation


def load_regulation(path: Path | str | None = None) -> Regulation:
    file = Path(path) if path is not None else default_regulation_path()
    try:
        text = file.read_text(encoding="utf-8")
    except OSError as exc:
        raise RegulationError(f"не удалось прочитать регламент {file}: {exc}") from exc
    return parse_regulation(text, source=str(file))
