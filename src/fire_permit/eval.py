"""Eval: прогон набора кейсов через агента, оценка, отчёт Markdown.

Ожидания кейсов — из регламента и трактовок `docs/ROADMAP.md` §2, а не из поведения агента.
Оценка и отчёт — чистые функции (тестируются без сети); прогон — `cli.py` (`eval`).
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import date, datetime
from enum import StrEnum
from pathlib import Path
from typing import Literal, Self

import yaml
from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator, model_validator

from fire_permit.models import Decision, Verdict

GROUPS = ("task", "control", "edge")
GROUP_TITLES = {
    "task": "заявки 1–8 (ответы из задания)",
    "control": "контрольные 9–11 (наша трактовка)",
    "edge": "свои граничные случаи",
}


class EvalError(ValueError):
    """Набор кейсов или цены не прошли проверку."""


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class Repeat(_Strict):
    text: str = Field(min_length=1)
    times: int = Field(ge=1, le=10_000)


class Expected(_Strict):
    decision: Verdict
    rules: list[str] = Field(default_factory=list)
    missing_contains: list[str] = Field(default_factory=list)


class EvalCase(_Strict):
    id: str = Field(min_length=1)
    group: Literal["task", "control", "edge"]
    text: str | None = None
    text_repeat: Repeat | None = None
    expected: Expected
    tags: list[str] = Field(default_factory=list)
    why: str = Field(min_length=1)

    @model_validator(mode="after")
    def _one_text(self) -> Self:
        if (self.text is None) == (self.text_repeat is None):
            raise ValueError("нужно ровно одно из полей text / text_repeat")
        return self

    @property
    def request_text(self) -> str:
        if self.text_repeat is not None:
            return self.text_repeat.text * self.text_repeat.times
        return self.text or ""


class CaseSet(_Strict):
    version: int
    cases: list[EvalCase] = Field(min_length=1)

    @model_validator(mode="after")
    def _unique(self) -> Self:
        ids = Counter(c.id for c in self.cases)
        dup = sorted(i for i, n in ids.items() if n > 1)
        if dup:
            raise ValueError(f"повторяются id кейсов: {', '.join(dup)}")
        return self


def default_cases_path() -> Path:
    from fire_permit.paths import find_resource

    return find_resource("data/eval/cases.yaml", env_var="EVAL_CASES_PATH")


def load_cases(path: Path | str | None = None) -> list[EvalCase]:
    file = Path(path) if path else default_cases_path()
    try:
        data = yaml.safe_load(file.read_text(encoding="utf-8"))
        return CaseSet.model_validate(data).cases
    except (OSError, yaml.YAMLError, ValidationError) as exc:
        raise EvalError(f"набор кейсов {file}: {exc}") from exc


# ---------------------------------------------------------------------------
# Цены
# ---------------------------------------------------------------------------


class Price(_Strict):
    input_per_1m: float = Field(ge=0)
    output_per_1m: float = Field(ge=0)
    currency: str = "USD"
    source: str | None = None
    checked: str | None = None

    @field_validator("checked", mode="before")
    @classmethod
    def _date_to_str(cls, value: object) -> object:
        # YAML читает `checked: 2026-12-03` без кавычек как дату.
        return value.isoformat() if isinstance(value, date) else value


def load_prices(path: Path | str | None) -> dict[str, Price]:
    """Цены за 1 млн токенов по моделям; нет файла или модели — стоимость «н/д»."""
    if path is None:
        return {}
    file = Path(path)
    if not file.is_file():
        return {}
    try:
        data = yaml.safe_load(file.read_text(encoding="utf-8")) or {}
        models = data.get("models") or {}
        return {str(name): Price.model_validate(p) for name, p in models.items()}
    except (OSError, yaml.YAMLError, ValidationError, AttributeError) as exc:
        raise EvalError(f"цены {file}: {exc}") from exc


# ---------------------------------------------------------------------------
# Оценка кейса
# ---------------------------------------------------------------------------


class ErrorKind(StrEnum):
    DANGEROUS = "опасная: допуск вместо отказа/эскалации"
    FALSE_REFUSAL = "лишний отказ"
    MISSED_REFUSAL = "эскалация вместо отказа"
    OVER_ESCALATION = "лишняя эскалация"
    MISSED_ESCALATION = "отказ вместо эскалации"
    WRONG_RULES = "решение верное, пункты не те"
    MISSING_INFO = "решение верное, не названы недостающие данные"


_KIND_BY_PAIR = {
    (Verdict.REFUSE, Verdict.ADMIT): ErrorKind.DANGEROUS,
    (Verdict.ESCALATE, Verdict.ADMIT): ErrorKind.DANGEROUS,
    (Verdict.ADMIT, Verdict.REFUSE): ErrorKind.FALSE_REFUSAL,
    (Verdict.REFUSE, Verdict.ESCALATE): ErrorKind.MISSED_REFUSAL,
    (Verdict.ADMIT, Verdict.ESCALATE): ErrorKind.OVER_ESCALATION,
    (Verdict.ESCALATE, Verdict.REFUSE): ErrorKind.MISSED_ESCALATION,
}


@dataclass(frozen=True)
class CaseScore:
    decision_ok: bool
    rules_ok: bool
    missing_ok: bool
    kind: ErrorKind | None  # None — кейс пройден
    detail: str = ""

    @property
    def passed(self) -> bool:
        return self.kind is None


def score_case(expected: Expected, got: Decision) -> CaseScore:
    """Решение должно совпасть; пункты — для ОТКАЗАТЬ множество нарушенных совпадает,
    для ЭСКАЛИРОВАТЬ ожидаемые входят в названные; недостающее — по подстрокам."""
    if got.decision != expected.decision:
        kind = _KIND_BY_PAIR[(expected.decision, got.decision)]
        return CaseScore(False, False, False, kind)
    want, have = set(expected.rules), set(got.rules)
    exact = expected.decision is Verdict.REFUSE and bool(want)
    rules_ok = want == have if exact else want <= have
    missing_text = " ".join(got.missing).lower()
    absent = [m for m in expected.missing_contains if m.lower() not in missing_text]
    if not rules_ok:
        detail = f"ожидались {', '.join(sorted(want))}, названы {', '.join(got.rules)}"
        return CaseScore(True, False, not absent, ErrorKind.WRONG_RULES, detail)
    if absent:
        detail = "в missing нет: " + ", ".join(absent)
        return CaseScore(True, True, False, ErrorKind.MISSING_INFO, detail)
    return CaseScore(True, True, True, None)


# ---------------------------------------------------------------------------
# Прогон одной модели
# ---------------------------------------------------------------------------


@dataclass
class CaseRun:
    case: EvalCase
    decision: Decision
    score: CaseScore
    duration_s: float | None = None
    prompt_tokens: int = 0
    completion_tokens: int = 0
    failed: bool = False  # сбой (модель, схема, журнал) — эскалация без проверки по существу
    error: str | None = None


@dataclass
class ModelRun:
    model: str
    runs: list[CaseRun]
    wall_s: float
    run_id: str | None = None
    journal_dir: str | None = None
    price: Price | None = None
    prompt_version: str = ""
    regulation_version: str = ""
    extra: dict[str, str] = field(default_factory=dict)


@dataclass(frozen=True)
class Summary:
    total: int
    passed: int
    decision_ok: int
    by_group: dict[str, tuple[int, int]]  # группа → (верных решений, всего)
    kinds: dict[ErrorKind, int]
    failures: int
    p50_s: float | None
    p95_s: float | None
    prompt_tokens: int
    completion_tokens: int
    llm_cases: int  # кейсов, где вызывалась модель
    cost_total: float | None
    currency: str | None

    @property
    def dangerous(self) -> int:
        return self.kinds.get(ErrorKind.DANGEROUS, 0)

    @property
    def cost_per_request(self) -> float | None:
        if self.cost_total is None or not self.llm_cases:
            return None
        return self.cost_total / self.llm_cases


def _percentile(values: Sequence[float], q: float) -> float | None:
    if not values:
        return None
    ordered = sorted(values)
    k = max(0, min(len(ordered) - 1, round(q * (len(ordered) - 1))))
    return ordered[k]


def summarize(run: ModelRun) -> Summary:
    runs = run.runs
    by_group: dict[str, tuple[int, int]] = {}
    for g in GROUPS:
        in_group = [r for r in runs if r.case.group == g]
        if in_group:
            by_group[g] = (sum(r.score.decision_ok for r in in_group), len(in_group))
    kinds = Counter(r.score.kind for r in runs if r.score.kind is not None)
    llm_runs = [r for r in runs if r.prompt_tokens or r.completion_tokens]
    durations = [r.duration_s for r in llm_runs if r.duration_s is not None]
    prompt_t = sum(r.prompt_tokens for r in runs)
    completion_t = sum(r.completion_tokens for r in runs)
    cost = None
    if run.price is not None:
        cost = (
            prompt_t * run.price.input_per_1m + completion_t * run.price.output_per_1m
        ) / 1_000_000
    return Summary(
        total=len(runs),
        passed=sum(r.score.passed for r in runs),
        decision_ok=sum(r.score.decision_ok for r in runs),
        by_group=by_group,
        kinds=dict(kinds),
        failures=sum(r.failed for r in runs),
        p50_s=_percentile(durations, 0.5),
        p95_s=_percentile(durations, 0.95),
        prompt_tokens=prompt_t,
        completion_tokens=completion_t,
        llm_cases=len(llm_runs),
        cost_total=cost,
        currency=run.price.currency if run.price else None,
    )


# ---------------------------------------------------------------------------
# Вывод
# ---------------------------------------------------------------------------


def _verdict(decision: Verdict | str, rules: Sequence[str]) -> str:
    return f"{decision} ({', '.join(rules)})" if rules else str(decision)


def format_errors(run: ModelRun) -> list[str]:
    """Строки «где агент ошибся» для печати."""
    lines = []
    for r in run.runs:
        if r.score.passed:
            continue
        exp = r.case.expected
        line = (
            f"✗ [{run.model}] {r.case.id}: {r.score.kind}. Ожидалось "
            f"{_verdict(exp.decision, exp.rules)}, получено "
            f"{_verdict(r.decision.decision, r.decision.rules)}"
        )
        if r.score.detail:
            line += f" — {r.score.detail}"
        lines.append(line)
        lines.append(f"    объяснение агента: {r.decision.explanation}")
        if r.error:
            lines.append(f"    сбой: {r.error}")
        lines.append(f"    зачем кейс: {r.case.why}")
    return lines


def _pct(n: int, total: int) -> str:
    return f"{n}/{total} ({100 * n / total:.0f} %)" if total else "—"


def _money(value: float | None, currency: str | None) -> str:
    if value is None:
        return "н/д"
    return f"{value:.5f} {currency or ''}".strip()


def _seconds(value: float | None) -> str:
    return "—" if value is None else f"{value:.1f} с"


def format_summary_line(run: ModelRun, s: Summary) -> str:
    return (
        f"[{run.model}] пройдено {_pct(s.passed, s.total)}, верных решений "
        f"{_pct(s.decision_ok, s.total)}; опасных ошибок: {s.dangerous}; сбоев: {s.failures}; "
        f"время p50 {_seconds(s.p50_s)}, p95 {_seconds(s.p95_s)}; "
        f"стоимость заявки {_money(s.cost_per_request, s.currency)}"
    )


def _cell(text: str) -> str:
    return text.replace("|", "\\|").replace("\n", " ")


def render_report(
    runs: Sequence[ModelRun], cases: Sequence[EvalCase], *, command: str, now: datetime
) -> str:
    out: list[str] = []
    first = runs[0]
    out.append("# Отчёт eval")
    out.append("")
    out.append(
        f"Прогон: {now:%Y-%m-%d %H:%M} · команда `{command}` · промпт `{first.prompt_version}` · "
        f"регламент `{first.regulation_version}` · кейсов: {len(cases)} "
        f"({', '.join(f'{GROUP_TITLES[g]} — {sum(c.group == g for c in cases)}' for g in GROUPS)})."
    )
    out.append("")
    out.append(
        "Пройден — решение совпало; для ОТКАЗАТЬ совпали нарушенные пункты, для ЭСКАЛИРОВАТЬ "
        "названы ожидаемые пункты. Опасная ошибка — ДОПУСТИТЬ там, где ожидался отказ или "
        "эскалация. Сбой — модель не ответила или ответ не прошёл схему: заявка ушла человеку "
        "без проверки по существу. Время — на заявку с вызовом модели; стоимость — по токенам "
        "из ответа API и ценам `data/eval/prices.yaml`."
    )
    out.append("")
    out.append("## Сводка")
    out.append("")
    header = ["Показатель", *[f"`{r.model}`" for r in runs]]
    out.append("| " + " | ".join(header) + " |")
    out.append("|" + "---|" * len(header))
    sums = [summarize(r) for r in runs]

    def row(title: str, values: Sequence[str]) -> None:
        out.append("| " + " | ".join([title, *values]) + " |")

    row("Пройдено кейсов", [_pct(s.passed, s.total) for s in sums])
    row("Верное решение", [_pct(s.decision_ok, s.total) for s in sums])
    for g in GROUPS:
        row(
            f"— {GROUP_TITLES[g]}",
            [_pct(*s.by_group[g]) if g in s.by_group else "—" for s in sums],
        )
    row("**Опасные ошибки**", [f"**{s.dangerous}**" for s in sums])
    for kind in ErrorKind:
        if kind is ErrorKind.DANGEROUS:
            continue
        row(kind.value.capitalize(), [str(s.kinds.get(kind, 0)) for s in sums])
    row("Сбои (эскалация без проверки)", [str(s.failures) for s in sums])
    row("Время заявки p50 / p95", [f"{_seconds(s.p50_s)} / {_seconds(s.p95_s)}" for s in sums])
    row("Время прогона (параллельно)", [_seconds(r.wall_s) for r in runs])
    row(
        "Токены на заявку (вход / выход)",
        [
            f"{s.prompt_tokens // s.llm_cases} / {s.completion_tokens // s.llm_cases}"
            if s.llm_cases
            else "—"
            for s in sums
        ],
    )
    row("Стоимость заявки", [_money(s.cost_per_request, s.currency) for s in sums])
    row(
        "Стоимость 1000 заявок",
        [
            _money(
                s.cost_per_request * 1000 if s.cost_per_request is not None else None, s.currency
            )
            for s in sums
        ],
    )
    out.append("")
    priced = [r for r in runs if r.price is not None]
    if priced:
        out.append(
            "Цены: "
            + "; ".join(
                f"`{r.model}` — {r.price.input_per_1m} / {r.price.output_per_1m} "  # type: ignore[union-attr]
                f"{r.price.currency} за 1 млн токенов вход/выход"  # type: ignore[union-attr]
                + (f", источник {r.price.source}" if r.price.source else "")  # type: ignore[union-attr]
                + (f", проверено {r.price.checked}" if r.price.checked else "")  # type: ignore[union-attr]
                for r in priced
            )
            + "."
        )
        out.append("")

    for r in runs:
        out.append(f"## Ошибки: `{r.model}`")
        out.append("")
        failed = [c for c in r.runs if not c.score.passed]
        if not failed:
            out.append("Ошибок нет.")
            out.append("")
        else:
            out.append("| Кейс | Ошибка | Ожидалось | Получено | Объяснение агента |")
            out.append("|---|---|---|---|---|")
            for c in failed:
                exp = c.case.expected
                got = _verdict(c.decision.decision, c.decision.rules)
                if c.score.detail:
                    got += f"; {c.score.detail}"
                out.append(
                    f"| {c.case.id} | {c.score.kind} | {_verdict(exp.decision, exp.rules)} | "
                    f"{_cell(got)} | {_cell(c.decision.explanation)} |"
                )
            out.append("")
        out.append("Матрица решений (строка — ожидалось, столбец — получено):")
        out.append("")
        verdicts = list(Verdict)
        out.append("| | " + " | ".join(str(v) for v in verdicts) + " |")
        out.append("|---|" + "---|" * len(verdicts))
        for want in verdicts:
            counts = Counter(
                c.decision.decision for c in r.runs if c.case.expected.decision is want
            )
            out.append(f"| {want} | " + " | ".join(str(counts.get(v, 0)) for v in verdicts) + " |")
        out.append("")
        if r.run_id:
            where = r.journal_dir or "<каталог журнала eval>"
            out.append(
                f"Журнал прогона: `{where}/run-{r.run_id}.jsonl`; разбор кейса — "
                f"`python -m fire_permit journal show <id> --journal {where} --run {r.run_id}`."
            )
            out.append("")

    out.append("## Кейсы")
    out.append("")
    out.append("| Кейс | Группа | Ожидается | Зачем |")
    out.append("|---|---|---|---|")
    for case in cases:
        verdict = _verdict(case.expected.decision, case.expected.rules)
        out.append(f"| {case.id} | {case.group} | {verdict} | {_cell(case.why)} |")
    out.append("")
    return "\n".join(out)
