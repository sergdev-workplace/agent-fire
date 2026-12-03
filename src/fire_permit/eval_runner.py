"""Прогон eval: агент на каждую модель → `run_batch()` с журналом → оценка → отчёт."""

from __future__ import annotations

import argparse
import dataclasses
import shlex
import time
from collections.abc import Callable, Sequence
from datetime import datetime
from pathlib import Path
from typing import TextIO

from fire_permit.eval import (
    CaseRun,
    EvalCase,
    EvalError,
    ModelRun,
    format_errors,
    format_summary_line,
    load_cases,
    load_prices,
    render_report,
    score_case,
    summarize,
)
from fire_permit.journal import Journal, JournalError
from fire_permit.llm import OpenAICompatibleClient
from fire_permit.pipeline import Agent

AgentFactory = Callable[[str | None], Agent]

EXIT_OK = 0
EXIT_ERRORS = 1  # только с --strict: агент ошибся хотя бы в одном кейсе
EXIT_CONFIG = 2
EXIT_JOURNAL = 3

FAILED_STAGES = {"llm", "internal_error"}


def env_agent_factory(prompt_version: str) -> AgentFactory:
    """Агент из окружения; другая модель — те же URL и ключ, другое `model`."""
    base = Agent.from_env(prompt_version=prompt_version)

    def factory(model: str | None) -> Agent:
        if base.settings is None or model is None or model == base.settings.model:
            return base
        settings = dataclasses.replace(base.settings, model=model)
        return Agent(
            regulation=base.regulation,
            prompt=base.prompt,
            client=OpenAICompatibleClient(settings),
            settings=settings,
        )

    return factory


def run_model(
    agent: Agent,
    cases: Sequence[EvalCase],
    journal: Journal,
    *,
    workers: int,
    on_done: Callable[..., None] | None = None,
) -> ModelRun:
    from fire_permit.cli import InputItem, run_batch  # cli импортирует этот модуль

    items = [InputItem(i, c.id, c.id, c.request_text) for i, c in enumerate(cases)]
    started = time.perf_counter()
    results = run_batch(agent, items, journal, workers=workers, on_done=on_done)
    wall = time.perf_counter() - started
    runs: list[CaseRun] = []
    for case, result in zip(cases, results, strict=True):
        outcome = result.outcome
        prompt_t = completion_t = 0
        if outcome and outcome.extraction:
            for a in outcome.extraction.attempts:
                if a.reply:
                    prompt_t += a.reply.prompt_tokens or 0
                    completion_t += a.reply.completion_tokens or 0
        failed = outcome is None or outcome.stage in FAILED_STAGES or bool(result.journal_error)
        error = result.journal_error or (outcome.error if outcome else None)
        runs.append(
            CaseRun(
                case=case,
                decision=result.decision,
                score=score_case(case.expected, result.decision),
                duration_s=outcome.duration_s if outcome else None,
                prompt_tokens=prompt_t,
                completion_tokens=completion_t,
                failed=failed,
                error=error,
            )
        )
    return ModelRun(
        model=getattr(agent.client, "model", None) or "—",
        runs=runs,
        wall_s=wall,
        run_id=journal.run_id,
        prompt_version=agent.prompt.version,
        regulation_version=agent.regulation.version,
    )


def cmd_eval(
    args: argparse.Namespace,
    factory: AgentFactory | None,
    out: TextIO,
    err: TextIO,
    *,
    argv: Sequence[str],
    load_env: Callable[[str], bool],
) -> int:
    from fire_permit.cli import Reporter
    from fire_permit.prompts import PromptError
    from fire_permit.regulation import RegulationError

    try:
        cases = load_cases(args.cases)
        prices = load_prices(args.prices)
    except EvalError as exc:
        print(f"Ошибка eval: {exc}", file=err)
        return EXIT_CONFIG
    if args.only:
        wanted = {x.strip() for x in args.only.split(",") if x.strip()}
        unknown = wanted - {c.id for c in cases}
        if unknown:
            print(f"Нет кейсов: {', '.join(sorted(unknown))}", file=err)
            return EXIT_CONFIG
        cases = [c for c in cases if c.id in wanted]

    if factory is None:
        load_env(args.env_file)
        try:
            factory = env_agent_factory(args.prompt)
        except (RegulationError, PromptError, OSError) as exc:
            print(f"Ошибка конфигурации агента: {exc}", file=err)
            return EXIT_CONFIG
    models: list[str | None] = (
        [m.strip() for m in args.models.split(",")] if args.models else [None]
    )
    agents = [factory(m) for m in models]
    for agent in agents:
        if agent.client is None:
            print(
                f"Eval без модели не имеет смысла: {agent.client_error}. "
                "Задайте LLM_BASE_URL, LLM_API_KEY, LLM_MODEL (или .env).",
                file=err,
            )
            return EXIT_CONFIG

    runs: list[ModelRun] = []
    for agent in agents:
        model = getattr(agent.client, "model", "—")
        try:
            journal = Journal.for_agent(args.journal, agent)
            journal.write_meta(agent)
        except JournalError as exc:
            print(f"Ошибка журнала: {exc}", file=err)
            return EXIT_JOURNAL
        reporter = Reporter(len(cases), err)
        reporter.say(f"Модель {model}: {len(cases)} кейсов, журнал {journal.path}")
        run = run_model(agent, cases, journal, workers=args.workers, on_done=reporter.progress)
        run.price = prices.get(model)
        run.journal_dir = Path(args.journal).as_posix()
        runs.append(run)

    for run in runs:
        for line in format_errors(run):
            print(line, file=out)
    for run in runs:
        print(format_summary_line(run, summarize(run)), file=out)

    if args.only:
        print("Отчёт не перезаписан: прогон по части кейсов (--only).", file=err)
    elif args.report:
        command = "python -m fire_permit " + shlex.join(argv)
        text = render_report(runs, cases, command=command, now=datetime.now())
        path = Path(args.report)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(text.encode("utf-8"))
        print(f"Отчёт: {path}", file=err)

    if args.strict and any(not r.score.passed for run in runs for r in run.runs):
        return EXIT_ERRORS
    return EXIT_OK
