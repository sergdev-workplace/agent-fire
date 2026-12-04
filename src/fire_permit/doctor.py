"""`check`: готово ли окружение к работе — до первого пакета заявок, а не после него.

Проверяет то, из-за чего на практике все заявки молча уходят в ЭСКАЛИРОВАТЬ: регламент и промпт,
переменные модели, запись журнала и — одним настоящим вызовом — что модель отвечает и держит схему.
Пробная заявка проходит весь конвейер (схема, проверка цитат, правила) и должна получить ДОПУСТИТЬ.
Значения ключей не печатаются.
"""

from __future__ import annotations

import os
import uuid
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import date
from pathlib import Path

from fire_permit import __version__
from fire_permit.endpoints import EndpointError, model_label, settings_for
from fire_permit.journal import scrub_url
from fire_permit.llm import LLMClient, OpenAICompatibleClient
from fire_permit.models import Regulation
from fire_permit.pipeline import Agent
from fire_permit.prompts import Prompt, PromptError, load_prompt
from fire_permit.regulation import RegulationError, default_regulation_path, load_regulation
from fire_permit.settings import Settings, SettingsError, read_env_value

# Пробная заявка (вымышленная, как заявка 1 задания): все пункты выполнены при дате работ ниже.
SAMPLE_TEXT = (
    "Наряд НД-114. Иванов А.П., сварщик, инструктаж по ПБ 03.09.2026. Ремонт кузова самосвала "
    "в боксе ремонтной мастерской. Огнетушитель ОП-5 на месте, наблюдающий — слесарь Петров."
)
SAMPLE_WORK_DATE = date(2026, 10, 15)
SAMPLE_EXPECTED = "ДОПУСТИТЬ"


@dataclass(frozen=True)
class CheckResult:
    name: str
    status: str  # ok | fail | skip
    detail: str

    @property
    def ok(self) -> bool:
        return self.status != "fail"


def _ok(name: str, detail: str) -> CheckResult:
    return CheckResult(name, "ok", detail)


def _fail(name: str, detail: str) -> CheckResult:
    return CheckResult(name, "fail", detail)


def _skip(name: str, detail: str) -> CheckResult:
    return CheckResult(name, "skip", detail)


def _check_journal(directory: Path) -> CheckResult:
    probe = directory / f".check-{uuid.uuid4().hex[:8]}"
    try:
        directory.mkdir(parents=True, exist_ok=True)
        probe.write_text("ok", encoding="utf-8")
        probe.unlink()
    except OSError as exc:
        return _fail("журнал", f"нельзя писать в {directory}: {exc}")
    return _ok("журнал", f"запись в {directory} возможна")


def _check_model(agent: Agent) -> CheckResult:
    out = agent.decide("check", SAMPLE_TEXT, work_date=SAMPLE_WORK_DATE)
    attempts = out.extraction.attempts if out.extraction else []
    answered = sorted({a.reply.model for a in attempts if a.reply and a.reply.model})
    tokens = sum(
        (a.reply.prompt_tokens or 0) + (a.reply.completion_tokens or 0) for a in attempts if a.reply
    )
    info = f"{out.duration_s:.1f} с, {tokens} токенов, ответила {', '.join(answered) or '—'}"
    if out.stage != "done":
        return _fail("модель", f"пробная заявка не проверена: {out.error} ({info})")
    if out.decision.decision != SAMPLE_EXPECTED:
        return _fail(
            "модель",
            f"пробная заявка: {out.decision.decision} вместо {SAMPLE_EXPECTED} — модель извлекает "
            f"факты неверно: {out.decision.explanation} ({info})",
        )
    retries = f", повторов из-за схемы: {len(attempts) - 1}" if len(attempts) > 1 else ""
    return _ok("модель", f"пробная заявка → {SAMPLE_EXPECTED} ({info}{retries})")


def run_checks(
    *,
    model: str | None = None,
    prompt_version: str,
    journal: str | Path | None = None,
    offline: bool = False,
    env: Mapping[str, str] | None = None,
    client: LLMClient | None = None,
) -> list[CheckResult]:
    """`client` — подмена модели в тестах; иначе клиент из настроек."""
    env = os.environ if env is None else env
    results: list[CheckResult] = []

    regulation: Regulation | None = None
    try:
        regulation = load_regulation()
        results.append(
            _ok(
                "регламент",
                f"{default_regulation_path()}: версия {regulation.version}, "
                f"пунктов {len(regulation.rules)}, дата работ {regulation.work_date:%d.%m.%Y}",
            )
        )
    except (RegulationError, OSError) as exc:
        results.append(_fail("регламент", str(exc)))

    prompt: Prompt | None = None
    try:
        prompt = load_prompt(prompt_version)
        results.append(_ok("промпт", f"{prompt.version}"))
    except PromptError as exc:
        results.append(_fail("промпт", str(exc)))

    settings: Settings | None = None
    spec = model or read_env_value(env, "LLM_MODEL")
    try:
        settings = settings_for(spec, env=env) if spec else Settings.from_env(env)
        results.append(
            _ok(
                "настройки модели",
                f"модель {model_label(settings.model, settings)}, адрес "
                f"{scrub_url(settings.base_url)}, ключ задан, таймаут {settings.timeout_s:g} с",
            )
        )
    except (SettingsError, EndpointError) as exc:
        results.append(_fail("настройки модели", str(exc)))

    if journal is not None:
        results.append(_check_journal(Path(journal)))

    if offline:
        results.append(_skip("модель", "--offline: вызов модели пропущен"))
    elif regulation is None or prompt is None or settings is None:
        results.append(_skip("модель", "не проверялась: сначала исправьте ошибки выше"))
    else:
        agent = Agent(
            regulation=regulation,
            prompt=prompt,
            client=client or OpenAICompatibleClient(settings),
            settings=settings,
        )
        results.append(_check_model(agent))
    return results


_MARK = {"ok": "✓", "fail": "✗", "skip": "–"}


def format_checks(results: list[CheckResult]) -> str:
    lines = [f"Агент {__version__}"]
    lines += [f"{_MARK[r.status]} {r.name}: {r.detail}" for r in results]
    failed = [r.name for r in results if not r.ok]
    lines.append("")
    lines.append("Готово к работе." if not failed else "Не готово: " + ", ".join(failed) + ".")
    return "\n".join(lines)
