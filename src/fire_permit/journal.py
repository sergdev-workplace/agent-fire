"""Журнал решений: по записи на заявку (JSONL) и снимок окружения на запуск.

Файлы в каталоге журнала (в Docker — `/data/journal/`):
- `run-<run_id>.jsonl` — по строке `JournalRecord` на каждую заявку, дописывается с fsync;
- `run-<run_id>.meta.json` — снимок запуска: полный текст промпта, регламент, настройки
  без ключа, версии ПО. По нему через месяц видно ровно то, что видела модель, даже если
  промпт или YAML в репозитории уже поменялись (сверка — по sha256 в каждой записи).

Ключ API в журнал не пишется: его нет в `Outcome`, а каждая строка дополнительно
проверяется на вхождение известных секретов.
"""

from __future__ import annotations

import dataclasses
import json
import os
import platform
import sys
import threading
import uuid
import warnings
from collections.abc import Callable, Iterable, Iterator
from datetime import UTC, date, datetime
from importlib import metadata
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit, urlunsplit

from pydantic import BaseModel, ConfigDict, ValidationError

from fire_permit import __version__
from fire_permit.models import Decision, Facts, RuleResult
from fire_permit.pipeline import Agent, Outcome
from fire_permit.prompts import sha256

SCHEMA_VERSION = 1
MAX_TEXT_CHARS = 20_000
RECORD_GLOB = "run-*.jsonl"


class JournalError(OSError):
    """Журнал не записан. Решение без записи в журнал считать недействительным."""


class _Model(BaseModel):
    model_config = ConfigDict(extra="forbid")


class RequestInfo(_Model):
    id: str
    type: str  # тип входа: str, NoneType, int…
    text: str | None  # как пришло (до MAX_TEXT_CHARS символов)
    length: int | None
    sha256: str | None  # от полного текста
    truncated: bool = False


class AttemptInfo(_Model):
    number: int
    model: str | None  # модель, которую назвал сервер
    finish_reason: str | None = None
    prompt_tokens: int | None = None
    completion_tokens: int | None = None
    latency_s: float | None = None
    request_params: dict[str, Any] = {}
    raw_text: str | None = None  # сырой ответ модели
    error: str | None = None  # почему ответ не принят / сбой вызова


class JournalRecord(_Model):
    schema_version: int = SCHEMA_VERSION
    run_id: str
    record_id: str
    started_at: str
    duration_s: float
    stage: str
    error: str | None
    request: RequestInfo
    app_version: str
    model_requested: str | None
    prompt_version: str
    prompt_sha256: str | None
    regulation_version: str
    regulation_sha256: str | None
    work_date: date
    attempts: list[AttemptInfo]
    facts_from_model: Facts | None
    facts_verified: Facts | None
    verification_notes: list[str]
    rule_trace: list[RuleResult]
    decision: Decision
    details: dict[str, Any] = {}

    @property
    def tokens(self) -> tuple[int, int]:
        return (
            sum(a.prompt_tokens or 0 for a in self.attempts),
            sum(a.completion_tokens or 0 for a in self.attempts),
        )


# ---------------------------------------------------------------------------
# Outcome → запись
# ---------------------------------------------------------------------------


def _request_info(request_id: str, text: Any) -> RequestInfo:
    if isinstance(text, str):
        return RequestInfo(
            id=request_id,
            type="str",
            text=text[:MAX_TEXT_CHARS],
            length=len(text),
            sha256=sha256(text),
            truncated=len(text) > MAX_TEXT_CHARS,
        )
    shown = repr(text)[:MAX_TEXT_CHARS]
    return RequestInfo(
        id=request_id, type=type(text).__name__, text=shown, length=None, sha256=None
    )


def record_from_outcome(outcome: Outcome, run_id: str) -> JournalRecord:
    extraction = outcome.extraction
    attempts: list[AttemptInfo] = []
    if extraction is not None:
        for a in extraction.attempts:
            r = a.reply
            attempts.append(
                AttemptInfo(
                    number=a.number,
                    model=r.model if r else None,
                    finish_reason=r.finish_reason if r else None,
                    prompt_tokens=r.prompt_tokens if r else None,
                    completion_tokens=r.completion_tokens if r else None,
                    latency_s=r.latency_s if r else None,
                    request_params=dict(r.request_params) if r else {},
                    raw_text=r.text if r else None,
                    error=a.error,
                )
            )
    return JournalRecord(
        run_id=run_id,
        record_id=uuid.uuid4().hex,
        started_at=outcome.started_at,
        duration_s=outcome.duration_s,
        stage=outcome.stage,
        error=outcome.error,
        request=_request_info(outcome.request_id, outcome.text),
        app_version=__version__,
        model_requested=outcome.model_requested,
        prompt_version=outcome.prompt_version,
        prompt_sha256=outcome.prompt_sha256,
        regulation_version=outcome.regulation_version,
        regulation_sha256=outcome.regulation_sha256,
        work_date=outcome.work_date,
        attempts=attempts,
        facts_from_model=extraction.raw_facts if extraction else None,
        facts_verified=extraction.facts if extraction else None,
        verification_notes=list(extraction.notes) if extraction else [],
        rule_trace=list(outcome.evaluation.trace),
        decision=outcome.decision,
        details=dict(outcome.details),
    )


# ---------------------------------------------------------------------------
# Снимок запуска
# ---------------------------------------------------------------------------


def scrub_url(url: str) -> str:
    """Убрать логин/пароль и query из URL (в них бывают ключи)."""
    try:
        parts = urlsplit(url)
    except ValueError:
        return "<некорректный URL>"
    host = parts.hostname or ""
    if parts.port:
        host = f"{host}:{parts.port}"
    return urlunsplit((parts.scheme, host, parts.path, "", ""))


def _package_version(name: str) -> str | None:
    try:
        return metadata.version(name)
    except metadata.PackageNotFoundError:
        return None


def run_snapshot(agent: Agent, run_id: str, *, work_date: date | None = None) -> dict[str, Any]:
    work = work_date or agent.regulation.work_date
    system_prompt = agent.prompt.render_system(work)
    settings: dict[str, Any] | None = None
    if agent.settings is not None:
        settings = {k: v for k, v in dataclasses.asdict(agent.settings).items() if k != "api_key"}
        settings["base_url"] = scrub_url(agent.settings.base_url)
    return {
        "schema_version": SCHEMA_VERSION,
        "run_id": run_id,
        "started_at": datetime.now(UTC).isoformat(timespec="seconds"),
        "app_version": __version__,
        "python": sys.version.split()[0],
        "platform": platform.platform(),
        "packages": {p: _package_version(p) for p in ("openai", "pydantic", "pyyaml")},
        "model_requested": getattr(agent.client, "model", None),
        "model_configured": agent.client is not None,
        "model_error": None if agent.client is not None else agent.client_error,
        "settings": settings,
        "work_date": work.isoformat(),
        "prompt_version": agent.prompt.version,
        "prompt_sha256": sha256(system_prompt),
        "system_prompt": system_prompt,
        "regulation_version": agent.regulation.version,
        "regulation_sha256": agent.regulation_sha256,
        "regulation": agent.regulation.model_dump(mode="json"),
    }


# ---------------------------------------------------------------------------
# Запись
# ---------------------------------------------------------------------------


def new_run_id() -> str:
    return f"{datetime.now(UTC):%Y%m%dT%H%M%SZ}-{uuid.uuid4().hex[:8]}"


class Journal:
    def __init__(
        self, directory: Path | str, *, run_id: str | None = None, secrets: Iterable[str] = ()
    ) -> None:
        self.directory = Path(directory)
        self.run_id = run_id or new_run_id()
        self.path = self.directory / f"run-{self.run_id}.jsonl"
        self.meta_path = self.directory / f"run-{self.run_id}.meta.json"
        self._secrets = [s for s in secrets if s and len(s) >= 4]
        self._lock = threading.Lock()  # заявки пишутся из нескольких потоков
        try:
            self.directory.mkdir(parents=True, exist_ok=True)
        except OSError as exc:
            raise JournalError(
                f"не удалось создать каталог журнала {self.directory}: {exc}"
            ) from exc

    @classmethod
    def for_agent(cls, directory: Path | str, agent: Agent, **kwargs: Any) -> Journal:
        secrets = [agent.settings.api_key] if agent.settings else []
        return cls(directory, secrets=secrets, **kwargs)

    def _redact(self, text: str) -> str:
        for secret in self._secrets:
            text = text.replace(secret, "***")
        return text

    def _append(self, path: Path, text: str, mode: str) -> None:
        try:
            with self._lock, path.open(mode, encoding="utf-8", newline="\n") as fh:
                fh.write(text)
                fh.flush()
                os.fsync(fh.fileno())
        except OSError as exc:
            raise JournalError(f"не удалось записать журнал {path}: {exc}") from exc

    def write_meta(self, agent: Agent, *, work_date: date | None = None) -> Path:
        snapshot = run_snapshot(agent, self.run_id, work_date=work_date)
        text = json.dumps(snapshot, ensure_ascii=False, indent=2, default=str)
        self._append(self.meta_path, self._redact(text) + "\n", "w")
        return self.meta_path

    def write(self, outcome: Outcome) -> JournalRecord:
        record = record_from_outcome(outcome, self.run_id)
        line = self._redact(record.model_dump_json())
        self._append(self.path, line + "\n", "a")
        return record


# ---------------------------------------------------------------------------
# Чтение и разбор
# ---------------------------------------------------------------------------


def _warn(message: str) -> None:
    warnings.warn(message, stacklevel=3)


def iter_records(
    directory: Path | str, *, on_error: Callable[[str], None] = _warn
) -> Iterator[JournalRecord]:
    """Все записи каталога по порядку файлов. Повреждённые строки пропускаются с сообщением."""
    for file in sorted(Path(directory).glob(RECORD_GLOB)):
        with file.open(encoding="utf-8") as fh:
            for lineno, line in enumerate(fh, start=1):
                if not line.strip():
                    continue
                try:
                    yield JournalRecord.model_validate_json(line)
                except ValidationError:
                    on_error(f"{file.name}:{lineno}: повреждённая запись пропущена")


def find_records(directory: Path | str, request_id: str) -> list[JournalRecord]:
    found = [r for r in iter_records(directory) if r.request.id == request_id]
    return sorted(found, key=lambda r: r.started_at)


def load_meta(directory: Path | str, run_id: str) -> dict[str, Any] | None:
    path = Path(directory) / f"run-{run_id}.meta.json"
    if not path.is_file():
        return None
    data: dict[str, Any] = json.loads(path.read_text(encoding="utf-8"))
    return data


_STATUS = {
    "ok": "выполнен",
    "not_applicable": "не применяется",
    "violated": "НАРУШЕН",
    "unknown": "неясно",
    "needs_human": "решает человек",
}


def format_record(record: JournalRecord) -> str:
    """Сводка записи для разбора спорного случая."""
    r = record
    lines = [
        f"Заявка {r.request.id} — {r.decision.decision} ({', '.join(r.decision.rules)})",
        f"Время: {r.started_at} UTC, {r.duration_s} с; запуск {r.run_id}; этап: {r.stage}",
        f"Модель: запрошена {r.model_requested or '—'}; "
        f"ответила {', '.join(sorted({a.model for a in r.attempts if a.model})) or '—'}",
        f"Промпт: {r.prompt_version} (sha256 {str(r.prompt_sha256)[:12]}…); "
        f"регламент: {r.regulation_version} (sha256 {str(r.regulation_sha256)[:12]}…); "
        f"дата работ {r.work_date.isoformat()}",
        "",
        "Текст заявки:" + (" (обрезан)" if r.request.truncated else ""),
        f"  {r.request.text}",
        "",
        f"Попытки обращения к модели: {len(r.attempts)}",
    ]
    for a in r.attempts:
        tokens = f"{a.prompt_tokens}+{a.completion_tokens} ток." if a.prompt_tokens else "токены —"
        status = f"ошибка: {a.error}" if a.error else "принят"
        lines.append(f"  #{a.number}: {a.model or '—'}, {a.latency_s} с, {tokens}; {status}")
        if a.raw_text:
            lines.append(f"     ответ: {a.raw_text[:500]}")
    if r.verification_notes:
        lines.append("")
        lines.append("Код поправил факты модели:")
        lines.extend(f"  - {n}" for n in r.verification_notes)
    lines.append("")
    lines.append("Пункты регламента:")
    lines.extend(
        f"  {t.rule_id}: {_STATUS.get(t.status, t.status)} — {t.reason}" for t in r.rule_trace
    )
    lines.append("")
    lines.append(f"Объяснение: {r.decision.explanation}")
    if r.decision.missing:
        lines.append("Не хватает: " + "; ".join(r.decision.missing))
    if r.error:
        lines.append(f"Сбой: {r.error}")
    return "\n".join(lines)
