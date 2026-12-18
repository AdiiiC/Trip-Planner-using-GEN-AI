"""Structural checks on a generated itinerary.

Shared by dataset filtering (only teacher outputs that pass are trained on) and
evaluation (the same bar is applied to the base and fine-tuned models), so the
two can never drift apart.
"""

from __future__ import annotations

import re
from dataclasses import asdict, dataclass

from agents.planner import itinerary_days

_DAY_HEADING = re.compile(r"^##\s+Day\s*\d+.*$", re.MULTILINE)
_LOGISTICS = re.compile(r"^##\s+Logistics", re.MULTILINE | re.IGNORECASE)
_TIME_SLOT = re.compile(r"\b\d{1,2}(?::\d{2})?\s?(?:AM|PM|am|pm)\b|\b\d{1,2}:\d{2}\b")
_COST = re.compile(r"[$€£¥₹฿₫]\s?\d|\d[\d,.]*\s?(?:[$€£¥₹฿₫]|\b[A-Z]{3}\b)|\b[A-Z]{3}\s?\d|\b(?i:free)\b")

MIN_CHARS = 600
MAX_CHARS = 20_000
MIN_COST_COVERAGE = 0.8


@dataclass(frozen=True)
class ItineraryScore:
    day_coverage: float  # share of requested days that have a `## Day N` section
    extra_days: int  # day sections that were not requested
    has_logistics: bool
    cost_coverage: float  # share of day sections quoting at least one price
    currency_ok: bool  # the requested display currency appears
    time_slots_per_day: float
    chars: int
    passed: bool

    def as_dict(self) -> dict:
        return asdict(self)


def _day_sections(markdown: str) -> list[str]:
    starts = [m.start() for m in _DAY_HEADING.finditer(markdown)]
    if not starts:
        return []
    ends = [*starts[1:], len(markdown)]
    return [markdown[s:e] for s, e in zip(starts, ends, strict=True)]


def score_itinerary(
    markdown: str,
    expected_days: set[int],
    currency: str,
    expects_logistics: bool,
) -> ItineraryScore:
    found = itinerary_days(markdown)
    sections = _day_sections(markdown)
    day_coverage = len(found & expected_days) / len(expected_days) if expected_days else 0.0
    extra_days = len(found - expected_days)
    has_logistics = bool(_LOGISTICS.search(markdown))
    cost_coverage = sum(bool(_COST.search(s)) for s in sections) / len(sections) if sections else 0.0
    currency_ok = currency.upper() in markdown.upper()
    time_slots = sum(len(_TIME_SLOT.findall(s)) for s in sections) / len(sections) if sections else 0.0
    chars = len(markdown)

    passed = (
        day_coverage == 1.0
        and extra_days == 0
        and has_logistics == expects_logistics
        and cost_coverage >= MIN_COST_COVERAGE
        and currency_ok
        and MIN_CHARS <= chars <= MAX_CHARS
    )
    return ItineraryScore(
        day_coverage=round(day_coverage, 3),
        extra_days=extra_days,
        has_logistics=has_logistics,
        cost_coverage=round(cost_coverage, 3),
        currency_ok=currency_ok,
        time_slots_per_day=round(time_slots, 2),
        chars=chars,
        passed=passed,
    )


def rouge_l_f1(candidate: str, reference: str) -> float:
    """Word-level ROUGE-L F1. Small enough to avoid a dependency for one metric."""
    a, b = candidate.lower().split(), reference.lower().split()
    if not a or not b:
        return 0.0
    prev = [0] * (len(b) + 1)
    for x in a:
        cur = [0] * (len(b) + 1)
        for j, y in enumerate(b, start=1):
            cur[j] = prev[j - 1] + 1 if x == y else max(prev[j], cur[j - 1])
        prev = cur
    lcs = prev[-1]
    if lcs == 0:
        return 0.0
    precision, recall = lcs / len(a), lcs / len(b)
    return round(2 * precision * recall / (precision + recall), 4)
