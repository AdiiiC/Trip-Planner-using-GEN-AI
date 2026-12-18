"""Build the itinerary fine-tuning set by distilling the production teacher model.

Prompts are produced by `agents.planner.itinerary_requests`, the same function the
API uses, so the student is trained on exactly what it will be served. Teacher
outputs that fail `finetune.quality` are dropped rather than taught.

    cd backend
    python -m finetune.build_dataset --n 800 --out finetune/data

Re-running appends to raw.jsonl (already generated prompts are skipped) and then
rewrites the train/val/test splits. Splits are by destination, so no test city
is ever seen in training.
"""

from __future__ import annotations

import argparse
import asyncio
import hashlib
import json
import logging
import pathlib
import random
from collections.abc import Iterable
from datetime import date, timedelta

from langchain_core.messages import BaseMessage

from finetune.quality import score_itinerary

log = logging.getLogger("finetune.dataset")

CITIES = [
    "Tokyo",
    "Kyoto",
    "Osaka",
    "Seoul",
    "Busan",
    "Taipei",
    "Hong Kong",
    "Singapore",
    "Bangkok",
    "Chiang Mai",
    "Phuket",
    "Hanoi",
    "Ho Chi Minh City",
    "Da Nang",
    "Hoi An",
    "Bali",
    "Kuala Lumpur",
    "Penang",
    "Siem Reap",
    "Luang Prabang",
    "Kathmandu",
    "Colombo",
    "Male",
    "Dubai",
    "Abu Dhabi",
    "Doha",
    "Istanbul",
    "Cappadocia",
    "Cairo",
    "Marrakech",
    "Cape Town",
    "Nairobi",
    "Zanzibar",
    "Paris",
    "Nice",
    "London",
    "Edinburgh",
    "Dublin",
    "Amsterdam",
    "Brussels",
    "Berlin",
    "Munich",
    "Prague",
    "Vienna",
    "Budapest",
    "Krakow",
    "Zurich",
    "Interlaken",
    "Rome",
    "Florence",
    "Venice",
    "Barcelona",
    "Madrid",
    "Seville",
    "Lisbon",
    "Porto",
    "Athens",
    "Santorini",
    "Reykjavik",
    "Copenhagen",
    "Stockholm",
    "New York",
    "San Francisco",
    "Los Angeles",
    "Chicago",
    "Vancouver",
    "Toronto",
    "Mexico City",
    "Cusco",
    "Buenos Aires",
    "Rio de Janeiro",
    "Sydney",
    "Melbourne",
    "Queenstown",
    "Auckland",
    "Goa",
    "Jaipur",
    "Udaipur",
    "Varanasi",
    "Rishikesh",
    "Leh",
    "Munnar",
    "Pondicherry",
    "Mumbai",
    "Delhi",
    "Bengaluru",
    "Hampi",
    "Darjeeling",
]
INTERESTS = [
    "food",
    "street food",
    "museums",
    "history",
    "architecture",
    "temples",
    "nature",
    "hiking",
    "beaches",
    "nightlife",
    "shopping",
    "photography",
    "art",
    "markets",
    "wildlife",
    "cafes",
    "local culture",
    "adventure sports",
    "wellness",
    "music",
]
DIETARY = ["none", "none", "none", "vegetarian", "vegan", "halal", "gluten-free", "jain"]
CURRENCIES = ["USD", "USD", "INR", "INR", "EUR", "GBP", "SGD", "AUD"]
BUDGETS = ["low", "medium", "luxury"]
STYLES = ["relaxed", "balanced", "adventurous", "family-friendly"]
# Most requests are short trips; longer ones exercise the batched 2-day prompts.
DAY_WEIGHTS = {1: 2, 2: 4, 3: 4, 4: 2, 5: 2, 6: 1, 7: 1}

SPLIT_SALT = "tripmind-v1"


def sample_inputs(n: int, seed: int) -> list:
    from agents.planner import PlanInput

    rng = random.Random(seed)  # noqa: S311 — reproducible sampling, not security
    base = date(2027, 1, 1)
    days, weights = zip(*DAY_WEIGHTS.items(), strict=True)
    return [
        PlanInput(
            city=rng.choice(CITIES),
            days=rng.choices(days, weights)[0],
            interests=rng.sample(INTERESTS, rng.randint(1, 4)),
            budget=rng.choice(BUDGETS),
            travel_style=rng.choice(STYLES),
            dietary=rng.choice(DIETARY),
            travel_date=str(base + timedelta(days=rng.randint(0, 364))),
            currency=rng.choice(CURRENCIES),
        )
        for _ in range(n)
    ]


def _role(message: BaseMessage) -> str:
    return {"system": "system", "human": "user", "ai": "assistant"}[message.type]


def to_chat(messages: Iterable[BaseMessage]) -> list[dict[str, str]]:
    return [{"role": _role(m), "content": str(m.content)} for m in messages]


def example_id(prompt: list[dict[str, str]]) -> str:
    return hashlib.sha256(json.dumps(prompt, sort_keys=True).encode()).hexdigest()[:16]


def split_for(city: str, val_frac: float = 0.1, test_frac: float = 0.1) -> str:
    """Deterministic, city-level split so destinations never leak across splits."""
    bucket = int(hashlib.sha256(f"{SPLIT_SALT}:{city.lower()}".encode()).hexdigest(), 16) % 1000 / 1000
    if bucket < test_frac:
        return "test"
    if bucket < test_frac + val_frac:
        return "val"
    return "train"


def build_requests(inputs: list) -> list[dict]:
    """One pending example per LLM call the planner would make, deduplicated."""
    from agents.planner import itinerary_requests

    pending: dict[str, dict] = {}
    for inp in inputs:
        for msgs, days, ends_with_logistics in itinerary_requests(inp):
            prompt = to_chat(msgs)
            pending.setdefault(
                example_id(prompt),
                {
                    "id": example_id(prompt),
                    "prompt": prompt,
                    "meta": {
                        "city": inp.city,
                        "expected_days": sorted(days),
                        "currency": inp.currency,
                        "expects_logistics": ends_with_logistics,
                    },
                },
            )
    return list(pending.values())


async def _preflight() -> None:
    from agents.llm import ainvoke_with_fallback
    from langchain_core.messages import HumanMessage

    await ainvoke_with_fallback([HumanMessage(content="Reply with OK.")])


async def _distil(pending: list[dict], concurrency: int, raw_path: pathlib.Path) -> tuple[int, int]:
    from agents.llm import ainvoke_with_fallback, primary_model_name
    from langchain_core.messages import HumanMessage, SystemMessage

    sem = asyncio.Semaphore(concurrency)
    kept = rejected = 0
    lock = asyncio.Lock()

    async def one(example: dict) -> None:
        nonlocal kept, rejected
        msgs = [
            SystemMessage(content=m["content"])
            if m["role"] == "system"
            else HumanMessage(content=m["content"])
            for m in example["prompt"]
        ]
        async with sem:
            try:
                reply = await ainvoke_with_fallback(msgs)
            except Exception as exc:
                log.warning("teacher call failed for %s: %s", example["id"], type(exc).__name__)
                return
        text = reply.content if isinstance(reply.content, str) else str(reply.content)
        meta = example["meta"]
        score = score_itinerary(
            text,
            set(meta["expected_days"]),
            meta["currency"],
            meta["expects_logistics"],
        )
        async with lock:
            if not score.passed:
                rejected += 1
                return
            kept += 1
            record = {
                **example,
                "completion": [{"role": "assistant", "content": text.strip()}],
                "meta": {**meta, "teacher": primary_model_name(), "score": score.as_dict()},
            }
            with raw_path.open("a", encoding="utf-8") as fh:
                fh.write(json.dumps(record, ensure_ascii=False) + "\n")

    await asyncio.gather(*(one(e) for e in pending))
    return kept, rejected


def write_splits(raw_path: pathlib.Path, out: pathlib.Path) -> dict[str, int]:
    splits: dict[str, list[str]] = {"train": [], "val": [], "test": []}
    for line in raw_path.read_text(encoding="utf-8").splitlines():
        if line.strip():
            splits[split_for(json.loads(line)["meta"]["city"])].append(line)
    for name, lines in splits.items():
        (out / f"{name}.jsonl").write_text("\n".join(lines) + ("\n" if lines else ""), encoding="utf-8")
    return {name: len(lines) for name, lines in splits.items()}


def main() -> None:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument(
        "--n", type=int, default=800, help="trip requests to sample (each may yield several prompts)"
    )
    parser.add_argument("--out", type=pathlib.Path, default=pathlib.Path("finetune/data"))
    parser.add_argument("--seed", type=int, default=7)
    parser.add_argument("--concurrency", type=int, default=4)
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")

    args.out.mkdir(parents=True, exist_ok=True)
    raw_path = args.out / "raw.jsonl"
    done = set()
    if raw_path.exists():
        done = {
            json.loads(line)["id"]
            for line in raw_path.read_text(encoding="utf-8").splitlines()
            if line.strip()
        }

    pending = [e for e in build_requests(sample_inputs(args.n, args.seed)) if e["id"] not in done]
    log.info("%d prompts to distil (%d already on disk)", len(pending), len(done))
    try:
        asyncio.run(_preflight())
    except Exception as exc:
        raise SystemExit(
            f"Teacher model unreachable ({type(exc).__name__}). Check GROQ_API_KEY and that "
            "this network allows api.groq.com (and openrouter.ai for the fallback)."
        ) from exc
    kept, rejected = asyncio.run(_distil(pending, args.concurrency, raw_path))
    log.info("kept %d, rejected %d by quality filter", kept, rejected)
    log.info("splits: %s", write_splits(raw_path, args.out))


if __name__ == "__main__":
    main()
