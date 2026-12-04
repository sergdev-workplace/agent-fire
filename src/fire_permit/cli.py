"""Командная строка: пакетный прогон заявок (`run`) и разбор журнала (`journal show`).

Контракт Docker: `run --input /data/input.json --output /data/output.json --journal /data/journal`.
Вход — JSON-список `{"id", "text"}`, выход — список решений в том же порядке.

Коды выхода:
    0 — все заявки обработаны (эскалация из-за сбоя модели — тоже результат);
    1 — непредвиденная ошибка или запись не найдена (`journal show`);
    2 — плохой вход, аргументы или конфигурация (регламент, промпт);
    3 — журнал не записан: соответствующие решения заменены на ЭСКАЛИРОВАТЬ;
    4 — не удалось записать файл ответа.
"""

from __future__ import annotations

import argparse
import contextlib
import json
import os
import sys
import threading
import time
from collections import Counter
from collections.abc import Callable, Sequence
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from pathlib import Path
from typing import Any, TextIO

from dotenv import find_dotenv, load_dotenv
from pydantic import TypeAdapter

from fire_permit import __version__
from fire_permit.endpoints import EndpointError
from fire_permit.journal import Journal, JournalError, find_records, format_record, iter_records
from fire_permit.logic.decision import failure_evaluation
from fire_permit.models import Decision, Verdict
from fire_permit.pipeline import Agent, Outcome
from fire_permit.prompts import DEFAULT_PROMPT, PromptError
from fire_permit.regulation import RegulationError

EXIT_OK = 0
EXIT_ERROR = 1
EXIT_BAD_INPUT = 2
EXIT_JOURNAL = 3
EXIT_OUTPUT = 4

DEFAULT_INPUT = "data/input.json"
DEFAULT_OUTPUT = "data/output.json"
DEFAULT_JOURNAL = "data/journal"
DEFAULT_WORKERS = 4
MAX_WORKERS = 32

_DECISIONS = TypeAdapter(list[Decision])


class InputError(ValueError):
    """Входной файл нельзя разобрать целиком (нет файла, не JSON, не список)."""


# ---------------------------------------------------------------------------
# Вход
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class InputItem:
    index: int  # позиция во входном списке, с 0
    raw_id: Any  # id как во входе — так и уходит в ответ (число остаётся числом)
    id: str  # строковый id для агента и журнала
    text: Any  # как во входе; не строка — агент эскалирует


def _item_id(raw: Any, index: int) -> tuple[Any, str]:
    if raw is None or raw == "" or isinstance(raw, (dict, list)):
        fallback = f"#{index + 1}"
        return fallback, fallback
    if isinstance(raw, str):
        return raw, raw
    if isinstance(raw, bool) or not isinstance(raw, (int, float)):
        return raw, json.dumps(raw, ensure_ascii=False)
    return raw, str(raw)


def parse_requests(data: Any) -> tuple[list[InputItem], list[str]]:
    """Список заявок и предупреждения. Плохая запись — не повод остановить пакет."""
    if not isinstance(data, list):
        raise InputError(
            f'ожидался JSON-список заявок {{"id", "text"}}, получено: {type(data).__name__}'
        )
    items: list[InputItem] = []
    warnings: list[str] = []
    for index, entry in enumerate(data):
        where = f"запись {index + 1}"
        if not isinstance(entry, dict):
            warnings.append(f"{where}: не объект ({type(entry).__name__}) — заявка эскалируется")
            raw_id, item_id = _item_id(None, index)
            items.append(InputItem(index, raw_id, item_id, None))
            continue
        raw_id, item_id = _item_id(entry.get("id"), index)
        if raw_id != entry.get("id"):
            warnings.append(f"{where}: нет id — в ответе будет {item_id!r}")
        if "text" not in entry:
            warnings.append(f"{where} (id {item_id}): нет поля text — заявка эскалируется")
        items.append(InputItem(index, raw_id, item_id, entry.get("text")))
    seen = Counter(item.id for item in items)
    for item_id, count in seen.items():
        if count > 1:
            warnings.append(f"id {item_id!r} встречается {count} раза — обработаны все записи")
    return items, warnings


def load_requests(path: Path | str) -> tuple[list[InputItem], list[str]]:
    file = Path(path)
    try:
        raw = file.read_bytes()
    except OSError as exc:
        raise InputError(f"не удалось прочитать {file}: {exc.strerror or exc}") from exc
    try:
        data = json.loads(raw.decode("utf-8-sig"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise InputError(f"{file}: не JSON в UTF-8 ({exc})") from exc
    return parse_requests(data)


# ---------------------------------------------------------------------------
# Пакетная обработка
# ---------------------------------------------------------------------------


@dataclass
class BatchResult:
    item: InputItem
    decision: Decision
    outcome: Outcome | None  # None — агент не вызывался (журнал недоступен)
    journal_error: str | None = None

    def output(self) -> dict[str, Any]:
        data = self.decision.model_dump(mode="json")
        data["id"] = self.item.raw_id
        return data


def _failure(item: InputItem, reason: str) -> Decision:
    return failure_evaluation(reason).to_decision(item.id)


def _process(agent: Agent, item: InputItem, journal: Journal | None) -> BatchResult:
    if journal is None:
        reason = "журнал решений недоступен — решение без записи не выносится"
        return BatchResult(item, _failure(item, reason), None, reason)
    try:
        outcome = agent.decide(item.id, item.text)
    except Exception as exc:  # decide() не бросает; страховка, чтобы пакет не упал
        reason = f"внутренняя ошибка агента: {type(exc).__name__}: {exc}"
        return BatchResult(item, _failure(item, reason), None)
    try:
        journal.write(outcome)
    except JournalError as exc:
        reason = f"решение не записано в журнал ({exc}) — нужен человек"
        return BatchResult(item, _failure(item, reason), outcome, str(exc))
    return BatchResult(item, outcome.decision, outcome)


def run_batch(
    agent: Agent,
    items: Sequence[InputItem],
    journal: Journal | None,
    *,
    workers: int = 1,
    on_done: Callable[[BatchResult], None] | None = None,
) -> list[BatchResult]:
    """Решения в порядке входа. Заявки обрабатываются параллельно, одна не мешает другим."""

    def task(item: InputItem) -> BatchResult:
        result = _process(agent, item, journal)
        if on_done is not None:
            on_done(result)
        return result

    workers = max(1, min(workers, MAX_WORKERS, len(items) or 1))
    if workers == 1:
        return [task(item) for item in items]
    with ThreadPoolExecutor(max_workers=workers, thread_name_prefix="request") as pool:
        return list(pool.map(task, items))


def outputs(results: Sequence[BatchResult]) -> list[dict[str, Any]]:
    """Ответ по контракту; каждое решение ещё раз проверяется схемой `Decision`."""
    _DECISIONS.validate_python([r.decision.model_dump() for r in results])
    return [r.output() for r in results]


def write_output(path: Path | str, data: list[dict[str, Any]]) -> None:
    """Атомарно: файл ответа либо старый, либо целиком новый."""
    file = Path(path)
    file.parent.mkdir(parents=True, exist_ok=True)
    tmp = file.with_name(file.name + ".tmp")
    text = json.dumps(data, ensure_ascii=False, indent=2) + "\n"
    with tmp.open("w", encoding="utf-8", newline="\n") as fh:
        fh.write(text)
        fh.flush()
        os.fsync(fh.fileno())
    os.replace(tmp, file)


# ---------------------------------------------------------------------------
# Вывод
# ---------------------------------------------------------------------------


def _short(text: str, limit: int = 110) -> str:
    return text if len(text) <= limit else text[: limit - 1] + "…"


class Reporter:
    """Прогресс и итог — в stderr (stdout остаётся чистым)."""

    def __init__(self, total: int, stream: TextIO) -> None:
        self.total = total
        self.stream = stream
        self.done = 0
        self._lock = threading.Lock()

    def say(self, message: str) -> None:
        with self._lock:
            print(message, file=self.stream, flush=True)

    def progress(self, result: BatchResult) -> None:
        with self._lock:
            self.done += 1
            d = result.decision
            took = f"{result.outcome.duration_s:.1f} с" if result.outcome else "—"
            note = ""
            if result.outcome and result.outcome.error:
                note = f" — {_short(result.outcome.error)}"
            if result.journal_error:
                note = f" — ЖУРНАЛ: {result.journal_error}"
            print(
                f"[{self.done}/{self.total}] {d.id}: {d.decision} ({', '.join(d.rules)}), "
                f"{took}{note}",
                file=self.stream,
                flush=True,
            )


def summary(results: Sequence[BatchResult], wall_s: float) -> str:
    counts = Counter(r.decision.decision for r in results)
    failures = sum(1 for r in results if r.outcome is None or r.outcome.error)
    prompt_t = completion_t = 0
    for r in results:
        if r.outcome and r.outcome.extraction:
            for a in r.outcome.extraction.attempts:
                if a.reply:
                    prompt_t += a.reply.prompt_tokens or 0
                    completion_t += a.reply.completion_tokens or 0
    verdicts = ", ".join(f"{v}: {counts.get(v, 0)}" for v in Verdict)
    return (
        f"Итого {len(results)} заявок за {wall_s:.1f} с — {verdicts}. "
        f"Сбоев (эскалация без проверки по существу): {failures}. "
        f"Токены: {prompt_t} вход + {completion_t} выход."
    )


# ---------------------------------------------------------------------------
# Команды
# ---------------------------------------------------------------------------


def load_env_file(path: str) -> bool:
    """Переменные из файла (локальный запуск). Уже заданные в окружении — главнее."""
    if not path:
        return False
    file = Path(path)
    if not file.is_absolute() and not file.exists():
        found = find_dotenv(path, usecwd=True)
        if not found:
            return False
        file = Path(found)
    if not file.is_file():
        return False
    return load_dotenv(file, override=False)


def cmd_run(args: argparse.Namespace, agent: Agent | None, err: TextIO) -> int:
    try:
        items, warnings = load_requests(args.input)
    except InputError as exc:
        print(f"Ошибка входа: {exc}", file=err)
        return EXIT_BAD_INPUT
    reporter = Reporter(len(items), err)
    for w in warnings:
        reporter.say(f"Предупреждение: {w}")

    if agent is None:
        load_env_file(args.env_file)
        try:
            agent = Agent.from_env(prompt_version=args.prompt, model=args.model)
        except (RegulationError, PromptError, EndpointError, OSError) as exc:
            print(f"Ошибка конфигурации агента: {exc}", file=err)
            return EXIT_BAD_INPUT
    if agent.client is None:
        reporter.say(
            f"ВНИМАНИЕ: модель не настроена ({agent.client_error}) — "
            "все заявки будут ЭСКАЛИРОВАТЬ без проверки по существу."
        )

    journal: Journal | None = None
    try:
        journal = Journal.for_agent(args.journal, agent)
        journal.write_meta(agent)
        reporter.say(f"Журнал: {journal.path}")
    except JournalError as exc:
        reporter.say(f"ОШИБКА ЖУРНАЛА: {exc} — заявки не проверяются, все ЭСКАЛИРОВАТЬ.")
        journal = None

    started = time.perf_counter()
    results = run_batch(agent, items, journal, workers=args.workers, on_done=reporter.progress)
    wall = time.perf_counter() - started

    try:
        write_output(args.output, outputs(results))
    except OSError as exc:
        print(f"Не удалось записать {args.output}: {exc}", file=err)
        return EXIT_OUTPUT
    reporter.say(summary(results, wall))
    reporter.say(f"Ответ: {args.output}")

    if journal is None or any(r.journal_error for r in results):
        return EXIT_JOURNAL
    return EXIT_OK


def cmd_journal_show(args: argparse.Namespace, out: TextIO, err: TextIO) -> int:
    directory = Path(args.journal)
    if not directory.is_dir():
        print(f"Каталог журнала не найден: {directory}", file=err)
        return EXIT_ERROR
    records = find_records(directory, args.request_id)
    if args.run:
        records = [r for r in records if r.run_id == args.run]
    if not records:
        print(f"В журнале {directory} нет записей по заявке {args.request_id!r}", file=err)
        return EXIT_ERROR
    if args.last:
        records = records[-1:]
    if args.json:
        for r in records:
            print(r.model_dump_json(indent=2), file=out)
        return EXIT_OK
    for n, r in enumerate(records):
        if n:
            print("\n" + "-" * 72 + "\n", file=out)
        print(format_record(r), file=out)
    return EXIT_OK


def _share(value: str) -> float:
    try:
        x = float(value)
    except ValueError as exc:
        raise argparse.ArgumentTypeError("ожидалось число от 0 до 1") from exc
    if not 0 <= x <= 1:
        raise argparse.ArgumentTypeError("от 0 до 1")
    return x


def cmd_check(args: argparse.Namespace, out: TextIO) -> int:
    from fire_permit.doctor import format_checks, run_checks

    load_env_file(args.env_file)
    results = run_checks(
        model=args.model, prompt_version=args.prompt, journal=args.journal, offline=args.offline
    )
    print(format_checks(results), file=out)
    return EXIT_OK if all(r.ok for r in results) else EXIT_ERROR


def cmd_journal_stats(args: argparse.Namespace, out: TextIO, err: TextIO) -> int:
    from fire_permit.eval import EvalError, load_prices
    from fire_permit.journal_stats import compute_stats, format_stats

    directory = Path(args.journal)
    if not directory.is_dir():
        print(f"Каталог журнала не найден: {directory}", file=err)
        return EXIT_ERROR
    try:
        prices = load_prices(args.prices) if args.prices else {}
    except EvalError as exc:
        print(f"Цены не загружены ({exc}) — стоимость не считается", file=err)
        prices = {}
    records = iter_records(directory, on_error=lambda m: print(m, file=err))
    if args.run:
        records = (r for r in records if r.run_id == args.run)
    if args.since:
        since = args.since
        records = (r for r in records if r.started_at >= since)
    s = compute_stats(records, prices)
    if args.json:
        print(json.dumps(s.to_json(), ensure_ascii=False, indent=2), file=out)
    else:
        print(format_stats(s), file=out)
    if args.max_failure_share is not None and s.share(s.failed) > args.max_failure_share:
        print(
            f"ТРЕВОГА: доля сбоев {s.share(s.failed):.1%} выше порога {args.max_failure_share:.1%}",
            file=err,
        )
        return EXIT_ERROR
    return EXIT_OK


def _workers(value: str) -> int:
    try:
        n = int(value)
    except ValueError as exc:
        raise argparse.ArgumentTypeError("ожидалось целое число") from exc
    if not 1 <= n <= MAX_WORKERS:
        raise argparse.ArgumentTypeError(f"от 1 до {MAX_WORKERS}")
    return n


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="fire-permit",
        description="Проверка заявок на огневые работы по регламенту.",
    )
    parser.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    sub = parser.add_subparsers(dest="command", metavar="КОМАНДА")

    run = sub.add_parser("run", help="проверить заявки из файла и записать решения")
    run.add_argument("--input", default=DEFAULT_INPUT, help=f"JSON-список заявок ({DEFAULT_INPUT})")
    run.add_argument("--output", default=DEFAULT_OUTPUT, help=f"файл решений ({DEFAULT_OUTPUT})")
    run.add_argument(
        "--journal", default=DEFAULT_JOURNAL, help=f"каталог журнала ({DEFAULT_JOURNAL})"
    )
    run.add_argument(
        "--workers",
        type=_workers,
        default=DEFAULT_WORKERS,
        help=f"сколько заявок обрабатывать параллельно ({DEFAULT_WORKERS})",
    )
    run.add_argument("--prompt", default=DEFAULT_PROMPT, help=f"версия промпта ({DEFAULT_PROMPT})")
    run.add_argument(
        "--model",
        default=None,
        help="модель вместо LLM_MODEL; «модель@endpoint» — endpoint из config/endpoints.yaml",
    )
    run.add_argument(
        "--env-file",
        default=".env",
        help="файл с LLM_* для локального запуска; переменные окружения главнее; '' — не читать",
    )

    ev = sub.add_parser(
        "eval", help="прогнать набор кейсов eval, напечатать ошибки, записать отчёт"
    )
    ev.add_argument("--cases", default=None, help="набор кейсов (data/eval/cases.yaml)")
    ev.add_argument(
        "--models",
        default=None,
        help="модели через запятую; «модель@endpoint» — endpoint из config/endpoints.yaml "
        "со своим ключом; без @ — LLM_BASE_URL и LLM_API_KEY; по умолчанию LLM_MODEL",
    )
    ev.add_argument("--report", default="eval_report.md", help="отчёт Markdown; '' — не писать")
    ev.add_argument("--journal", default="tmp/eval-journal", help="каталог журнала прогона")
    ev.add_argument(
        "--prices", default="data/eval/prices.yaml", help="цены моделей за 1 млн токенов"
    )
    ev.add_argument(
        "--only", default=None, help="только эти кейсы (id через запятую); отчёт не пишется"
    )
    ev.add_argument("--workers", type=_workers, default=DEFAULT_WORKERS, help="параллельно")
    ev.add_argument("--prompt", default=DEFAULT_PROMPT, help=f"версия промпта ({DEFAULT_PROMPT})")
    ev.add_argument("--env-file", default=".env", help="файл с LLM_*; '' — не читать")
    ev.add_argument("--strict", action="store_true", help="код 1, если агент ошибся хоть раз")
    ev.add_argument(
        "--fail-on-dangerous",
        action="store_true",
        help="код 1 только при опасной ошибке (допуск вместо отказа/эскалации) — для CI",
    )

    check = sub.add_parser(
        "check", help="готово ли окружение: регламент, промпт, переменные, журнал, вызов модели"
    )
    check.add_argument(
        "--model", default=None, help="модель вместо LLM_MODEL (можно «модель@endpoint»)"
    )
    check.add_argument(
        "--prompt", default=DEFAULT_PROMPT, help=f"версия промпта ({DEFAULT_PROMPT})"
    )
    check.add_argument("--journal", default=None, help="проверить запись в этот каталог журнала")
    check.add_argument("--offline", action="store_true", help="без вызова модели")
    check.add_argument("--env-file", default=".env", help="файл с LLM_*; '' — не читать")

    journal = sub.add_parser("journal", help="журнал решений")
    jsub = journal.add_subparsers(dest="journal_command", metavar="КОМАНДА", required=True)
    show = jsub.add_parser("show", help="сводка по заявке для разбора спорного случая")
    show.add_argument("request_id", help="id заявки")
    show.add_argument(
        "--journal", default=DEFAULT_JOURNAL, help=f"каталог журнала ({DEFAULT_JOURNAL})"
    )
    show.add_argument("--run", help="только запуск с этим run_id")
    show.add_argument("--last", action="store_true", help="только последняя запись")
    show.add_argument("--json", action="store_true", help="записи целиком, JSON")

    stats = jsub.add_parser(
        "stats", help="сводка: решения, сбои по причинам, время, токены, стоимость"
    )
    stats.add_argument(
        "--journal", default=DEFAULT_JOURNAL, help=f"каталог журнала ({DEFAULT_JOURNAL})"
    )
    stats.add_argument("--run", help="только запуск с этим run_id")
    stats.add_argument(
        "--since", help="только записи с этого момента, UTC: 2026-10-15 или 2026-10-15T08:00"
    )
    stats.add_argument(
        "--prices", default="data/eval/prices.yaml", help="цены моделей; '' — без стоимости"
    )
    stats.add_argument("--json", action="store_true", help="машиночитаемый вывод")
    stats.add_argument(
        "--max-failure-share",
        type=_share,
        default=None,
        help="порог доли сбоев 0–1: выше — код выхода 1 (для мониторинга)",
    )
    return parser


def _safe_streams() -> None:
    """Вывод в файл или канал — UTF-8 (на Windows иначе кодовая страница ANSI); на консоль
    Python пишет Юникод сам. Непредставимые символы не роняют вывод."""
    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if reconfigure is None:
            continue
        with contextlib.suppress(ValueError, OSError):
            if stream.isatty():
                reconfigure(errors="backslashreplace")
            else:
                reconfigure(encoding="utf-8", errors="backslashreplace")


def main(
    argv: Sequence[str] | None = None,
    *,
    agent: Agent | None = None,
    agent_factory: Callable[[str | None], Agent] | None = None,
    out: TextIO | None = None,
    err: TextIO | None = None,
) -> int:
    """`agent` (run) и `agent_factory` (eval: модель → агент) подставляются в тестах;
    иначе агент собирается из окружения (и `.env`)."""
    if out is None or err is None:
        _safe_streams()
    out = out or sys.stdout
    err = err or sys.stderr
    parser = build_parser()
    argv = list(sys.argv[1:] if argv is None else argv)
    args = parser.parse_args(argv)
    try:
        if args.command == "run":
            return cmd_run(args, agent, err)
        if args.command == "eval":
            from fire_permit.eval_runner import cmd_eval

            return cmd_eval(args, agent_factory, out, err, argv=argv, load_env=load_env_file)
        if args.command == "check":
            return cmd_check(args, out)
        if args.command == "journal" and args.journal_command == "stats":
            return cmd_journal_stats(args, out, err)
        if args.command == "journal":
            return cmd_journal_show(args, out, err)
    except KeyboardInterrupt:
        print("Прервано.", file=err)
        return EXIT_ERROR
    parser.print_help(out)
    return EXIT_OK
