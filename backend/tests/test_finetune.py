"""Fine-tuning pipeline: prompt parity, quality filter, leakage-free splits, serving route."""

from __future__ import annotations

from types import SimpleNamespace

import pytest
from agents import llm
from agents.planner import PlanInput, itinerary_requests
from finetune.build_dataset import build_requests, is_daily_limit, sample_inputs, split_for, to_chat
from finetune.evaluate import summarise, to_markdown
from finetune.quality import rouge_l_f1, score_itinerary

GOOD = (
    """## Day 1 – Old Town
- 09:00 AM Castle visit — entry 250 CZK (~$11). Tip: go early.
- 12:30 PM Lunch at a beer hall — 300 CZK (~$13).

## Day 2 – River and Hills
- 10:00 AM Vltava cruise — 400 CZK (~$17). Tip: book online.
- 03:00 PM Petrin Hill — free. Tip: take the funicular.

## Logistics & Packing Tips
Use the 72-hour transit pass (USD 15). Pack layers.
"""
    + "Extra practical detail. " * 30
)


# ── quality filter ────────────────────────────────────────────────────────────


def test_complete_itinerary_passes():
    s = score_itinerary(GOOD, {1, 2}, "USD", expects_logistics=True)
    assert s.passed
    assert s.day_coverage == 1.0 and s.cost_coverage == 1.0


def test_missing_day_is_rejected():
    s = score_itinerary(GOOD, {1, 2, 3}, "USD", expects_logistics=True)
    assert not s.passed
    assert s.day_coverage == pytest.approx(2 / 3, abs=1e-3)


def test_logistics_in_a_middle_batch_is_rejected():
    """Batched prompts forbid logistics until the last batch; the student must learn that."""
    assert not score_itinerary(GOOD, {1, 2}, "USD", expects_logistics=False).passed


def test_unpriced_days_are_rejected():
    no_prices = GOOD.replace("250 CZK (~$11)", "").replace("300 CZK (~$13)", "")
    assert score_itinerary(no_prices, {1, 2}, "USD", True).cost_coverage == 0.5


def test_reply_without_day_headings_is_rejected_not_crashed():
    s = score_itinerary("I'm sorry, I can't plan that trip.", {1}, "USD", True)
    assert not s.passed and s.day_coverage == 0.0 and s.cost_coverage == 0.0


def test_ordinary_words_are_not_mistaken_for_currency_codes():
    s = score_itinerary("## Day 1 – Walk\nWalk 2 for fun and see the sea.\n", {1}, "USD", False)
    assert s.cost_coverage == 0.0


def test_rouge_l_bounds():
    assert rouge_l_f1("a b c", "a b c") == 1.0
    assert rouge_l_f1("a b c", "x y z") == 0.0
    assert 0 < rouge_l_f1("a b c d", "a c") < 1


# ── dataset ───────────────────────────────────────────────────────────────────


def test_short_trip_is_one_request_ending_in_logistics():
    reqs = itinerary_requests(PlanInput(city="Prague", days=2))
    assert [(days, logistics) for _, days, logistics in reqs] == [({1, 2}, True)]


def test_long_trip_is_batched_with_logistics_only_last():
    reqs = itinerary_requests(PlanInput(city="Prague", days=5))
    assert [(days, logistics) for _, days, logistics in reqs] == [
        ({1, 2}, False),
        ({3, 4}, False),
        ({5}, True),
    ]


def test_training_prompts_are_the_served_prompts():
    inp = PlanInput(city="Hanoi", days=2, currency="INR")
    served = to_chat(itinerary_requests(inp)[0][0])
    [example] = build_requests([inp])
    assert example["prompt"] == served
    assert [m["role"] for m in served] == ["system", "user"]


def test_only_a_daily_quota_stops_the_build():
    per_day = "Rate limit reached ... on requests per day (RPD): Limit 100, Used 100"
    per_min = "Rate limit reached ... on tokens per minute (TPM): Limit 8000, Used 7900"
    assert is_daily_limit(RuntimeError(per_day))
    assert not is_daily_limit(RuntimeError(per_min))


def test_sampling_is_reproducible_and_valid():
    a = sample_inputs(20, seed=1)
    assert [i.model_dump() for i in a] == [i.model_dump() for i in sample_inputs(20, seed=1)]
    assert all(1 <= i.days <= 7 for i in a)


def test_a_city_never_spans_two_splits():
    inputs = sample_inputs(300, seed=3)
    by_city: dict[str, set[str]] = {}
    for e in build_requests(inputs):
        by_city.setdefault(e["meta"]["city"], set()).add(split_for(e["meta"]["city"]))
    assert all(len(s) == 1 for s in by_city.values())
    assert {"train"} < set().union(*by_city.values())


# ── evaluation report ─────────────────────────────────────────────────────────


def test_summary_reports_rates_and_latency():
    row = {
        **score_itinerary(GOOD, {1, 2}, "USD", True).as_dict(),
        "rouge_l": 1.0,
        "expects_logistics": True,
        "latency_s": 2.0,
        "tokens_per_s": 50.0,
    }
    summary = summarise([row, {**row, "latency_s": 4.0}])
    assert summary["pass_rate"] == 1.0 and summary["logistics_ok"] == 1.0
    assert summary["p50_latency_s"] in (2.0, 4.0)
    assert "| m | 2 |" in to_markdown({"m": summary})


# ── serving route ─────────────────────────────────────────────────────────────


class FakeModel:
    def __init__(self, reply=None, error=None):
        self.reply, self.error, self.calls = reply, error, 0

    async def ainvoke(self, messages):
        self.calls += 1
        if self.error:
            raise self.error
        return SimpleNamespace(content=self.reply)


@pytest.mark.asyncio
async def test_itinerary_uses_finetuned_model_first(monkeypatch):
    tuned, groq = FakeModel("tuned"), FakeModel("groq")
    monkeypatch.setattr(llm, "_get_finetuned_llm", lambda **_: tuned)
    monkeypatch.setattr(llm, "get_llm", lambda **_: groq)
    assert (await llm.ainvoke_with_fallback([], prefer_finetuned=True)).content == "tuned"
    assert groq.calls == 0


@pytest.mark.asyncio
async def test_finetuned_outage_falls_back_to_groq(monkeypatch):
    monkeypatch.setattr(llm, "_get_finetuned_llm", lambda **_: FakeModel(error=TimeoutError()))
    monkeypatch.setattr(llm, "get_llm", lambda **_: FakeModel("groq"))
    assert (await llm.ainvoke_with_fallback([], prefer_finetuned=True)).content == "groq"


@pytest.mark.asyncio
async def test_other_agents_never_reach_the_finetuned_model(monkeypatch):
    tuned = FakeModel("tuned")
    monkeypatch.setattr(llm, "_get_finetuned_llm", lambda **_: tuned)
    monkeypatch.setattr(llm, "get_llm", lambda **_: FakeModel("groq"))
    await llm.ainvoke_with_fallback([])
    await llm.ainvoke_with_fallback([], json_mode=True, prefer_finetuned=True)
    assert tuned.calls == 0
