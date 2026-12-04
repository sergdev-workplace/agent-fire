"""Сводка по журналу решений: что агент решал, сколько сбоев и почему, время, токены, стоимость.

Нужна для эксплуатации (docs/OPERATIONS.md): доля эскалаций и сбоев — первый сигнал, что с
моделью или провайдером что-то не так. Функции здесь чистые: на вход — записи журнала,
на выход — `Stats`; чтение файлов и печать — в CLI (`journal stats`).
"""

from __future__ import annotations

import statistics
from collections import Counter
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from typing import Any

from fire_permit.eval import Price
from fire_permit.journal import JournalRecord

# Категории сбоев: заявка ушла людям без проверки по существу.
FAILURE_LABELS = {
    "input": "пустая заявка или не текст",
    "too_long": "заявка длиннее предела",
    "not_configured": "модель не настроена",
    "llm_timeout": "модель не ответила вовремя",
    "llm_rate_limit": "лимит запросов провайдера (429)",
    "llm_auth": "ключ отвергнут",
    "llm_connection": "нет соединения с провайдером",
    "llm_bad_request": "сервер отверг запрос",
    "llm_http": "ошибка сервера провайдера (5xx и др.)",
    "llm_other": "другая ошибка API",
    "bad_output": "ответ модели не прошёл схему",
    "internal_error": "внутренняя ошибка агента",
}

_LLM_PREFIX = "модель недоступна — "


def failure_category(record: JournalRecord) -> str | None:
    """None — заявка проверена по существу (этап `done`)."""
    if record.stage == "done":
        return None
    if record.stage == "internal_error":
        return "internal_error"
    error = record.error or ""
    if record.stage == "guard":
        if error.startswith(_LLM_PREFIX):
            return "not_configured"
        if "слишком длинная" in error:
            return "too_long"
        return "input"
    if error.startswith(_LLM_PREFIX):  # stage == "llm": вызов модели не удался
        kind = error[len(_LLM_PREFIX) :].split(":", 1)[0].strip()
        if kind.startswith("http_"):
            return "llm_http"
        category = f"llm_{kind}"
        return category if category in FAILURE_LABELS else "llm_other"
    return "bad_output"


def _percentile(values: list[float], q: float) -> float | None:
    if not values:
        return None
    if len(values) == 1:
        return values[0]
    return statistics.quantiles(values, n=100, method="inclusive")[int(q) - 1]


@dataclass
class Stats:
    records: int = 0
    runs: int = 0
    first: str | None = None
    last: str | None = None
    decisions: Counter[str] = field(default_factory=Counter)
    failures: Counter[str] = field(default_factory=Counter)
    refused_by: Counter[str] = field(default_factory=Counter)  # пункты в ОТКАЗАТЬ
    escalated_by: Counter[str] = field(default_factory=Counter)  # пункты в ЭСКАЛИРОВАТЬ по существу
    missing: Counter[str] = field(default_factory=Counter)
    corrected_by_code: int = 0  # код поправил факты модели
    models: Counter[str] = field(default_factory=Counter)
    prompts: Counter[str] = field(default_factory=Counter)
    regulations: Counter[str] = field(default_factory=Counter)
    app_versions: Counter[str] = field(default_factory=Counter)
    latency_p50_s: float | None = None
    latency_p95_s: float | None = None
    prompt_tokens: int = 0
    completion_tokens: int = 0
    cost: float | None = None
    cost_currency: str | None = None
    cost_unpriced_models: list[str] = field(default_factory=list)

    @property
    def failed(self) -> int:
        return sum(self.failures.values())

    def share(self, n: int) -> float:
        return n / self.records if self.records else 0.0

    def to_json(self) -> dict[str, Any]:
        return {
            "records": self.records,
            "runs": self.runs,
            "period": {"first": self.first, "last": self.last},
            "decisions": dict(self.decisions),
            "escalation_share": round(self.share(self.decisions["ЭСКАЛИРОВАТЬ"]), 4),
            "failures": dict(self.failures),
            "failure_share": round(self.share(self.failed), 4),
            "refused_by": dict(self.refused_by),
            "escalated_by": dict(self.escalated_by),
            "missing_top": dict(self.missing.most_common(10)),
            "corrected_by_code": self.corrected_by_code,
            "models": dict(self.models),
            "prompt_versions": dict(self.prompts),
            "regulation_versions": dict(self.regulations),
            "app_versions": dict(self.app_versions),
            "latency_s": {"p50": self.latency_p50_s, "p95": self.latency_p95_s},
            "tokens": {"prompt": self.prompt_tokens, "completion": self.completion_tokens},
            "cost": None if self.cost is None else round(self.cost, 6),
            "cost_currency": self.cost_currency,
            "cost_unpriced_models": self.cost_unpriced_models,
        }


def compute_stats(
    records: Iterable[JournalRecord], prices: Mapping[str, Price] | None = None
) -> Stats:
    prices = prices or {}
    s = Stats()
    runs: set[str] = set()
    latencies: list[float] = []
    cost = 0.0
    currencies: set[str] = set()
    unpriced: set[str] = set()
    for r in records:
        s.records += 1
        runs.add(r.run_id)
        s.first = min(s.first or r.started_at, r.started_at)
        s.last = max(s.last or r.started_at, r.started_at)
        decision = r.decision.decision
        s.decisions[decision] += 1
        category = failure_category(r)
        if category:
            s.failures[category] += 1
        elif decision == "ОТКАЗАТЬ":
            s.refused_by.update(t.rule_id for t in r.rule_trace if t.status == "violated")
        elif decision == "ЭСКАЛИРОВАТЬ":
            s.escalated_by.update(
                t.rule_id for t in r.rule_trace if t.status in ("unknown", "needs_human")
            )
        s.missing.update(r.decision.missing)
        s.corrected_by_code += bool(r.verification_notes)
        model = r.model_requested or "—"
        s.models[model] += 1
        s.prompts[r.prompt_version] += 1
        s.regulations[r.regulation_version] += 1
        s.app_versions[r.app_version] += 1
        if r.attempts:  # время модели: только где модель вызывалась
            latencies.append(r.duration_s)
        p_tokens, c_tokens = r.tokens
        s.prompt_tokens += p_tokens
        s.completion_tokens += c_tokens
        if p_tokens or c_tokens:
            price = prices.get(model)
            if price is None:
                unpriced.add(model)
            else:
                cost += (p_tokens * price.input_per_1m + c_tokens * price.output_per_1m) / 1e6
                currencies.add(price.currency)
    s.runs = len(runs)
    latencies.sort()
    s.latency_p50_s = _percentile(latencies, 50)
    s.latency_p95_s = _percentile(latencies, 95)
    if currencies and len(currencies) == 1:
        s.cost, s.cost_currency = cost, currencies.pop()
    s.cost_unpriced_models = sorted(unpriced)
    return s


def _pct(part: int, total: int) -> str:
    return f"{part} ({100 * part / total:.0f} %)" if total else str(part)


def _counter_line(counter: Counter[str]) -> str:
    return ", ".join(f"{k}: {v}" for k, v in counter.most_common()) or "—"


def format_stats(s: Stats) -> str:
    if not s.records:
        return "Записей в журнале нет."
    n = s.records
    lines = [
        f"Записей: {n}; запусков: {s.runs}; период: {s.first} — {s.last} (UTC)",
        "",
        "Решения:",
    ]
    for d in ("ДОПУСТИТЬ", "ОТКАЗАТЬ", "ЭСКАЛИРОВАТЬ"):
        lines.append(f"  {d}: {_pct(s.decisions[d], n)}")
    lines.append("")
    lines.append(f"Сбои (заявка ушла людям без проверки по существу): {_pct(s.failed, n)}")
    for cat, cnt in s.failures.most_common():
        lines.append(f"  {FAILURE_LABELS.get(cat, cat)} [{cat}]: {cnt}")
    lines += [
        "",
        f"Отказы по пунктам: {_counter_line(s.refused_by)}",
        f"Эскалации по существу, пункты: {_counter_line(s.escalated_by)}",
        "Чего чаще всего не хватает: "
        + ("; ".join(f"{k} — {v}" for k, v in s.missing.most_common(5)) or "—"),
        f"Код поправил факты модели: {_pct(s.corrected_by_code, n)}",
        "",
        f"Модели: {_counter_line(s.models)}",
        f"Промпты: {_counter_line(s.prompts)}; регламент: {_counter_line(s.regulations)}; "
        f"версия агента: {_counter_line(s.app_versions)}",
    ]
    if s.latency_p50_s is not None:
        p95 = s.latency_p95_s or 0.0
        lines.append(f"Время заявки с вызовом модели: p50 {s.latency_p50_s:.1f} с, p95 {p95:.1f} с")
    lines.append(f"Токены: {s.prompt_tokens} вход + {s.completion_tokens} выход")
    if s.cost is not None:
        lines.append(f"Стоимость: {s.cost:.4f} {s.cost_currency} ({s.cost / n:.5f} на заявку)")
    if s.cost_unpriced_models:
        lines.append(
            "Нет цены для: " + ", ".join(s.cost_unpriced_models) + " (data/eval/prices.yaml)"
        )
    return "\n".join(lines)
