"""Build the itinerary fine-tuning set by distilling a stronger teacher model.

Prompts are produced by `agents.planner.itinerary_requests`, the same function the
API uses, so the student is trained on exactly what it will be served. Teacher
outputs that fail `finetune.quality` are dropped rather than taught.

    cd backend
    python -m finetune.build_dataset --n 800 --out finetune/data

The teacher defaults to Groq `openai/gpt-oss-120b`, which has its own quota, so a
long run cannot starve the live planner (`gpt-oss-20b`). When the provider's daily
limit is hit the run stops cleanly; re-run it later and it resumes. Accepted and
rejected prompts are both recorded, so nothing is paid for twice. Splits are by
destination, so no test city is ever seen in training.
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


def make_teacher(provider: str, model: str, reasoning_effort: str | None = "low"):
    """A dedicated teacher client: no fallback, so every example has one known source."""
    from config import settings

    if provider == "groq":
        from langchain_groq import ChatGroq

        return ChatGroq(
            model_name=model,
            temperature=0.3,
            timeout=180,
            max_retries=6,  # the SDK waits out per-minute 429s using retry-after
            api_key=settings.groq_api_key or None,
            reasoning_format="parsed",
            # Measured on gpt-oss-120b: "low" cuts tokens/call ~35% (2563 -> 1666) and still passes.
            reasoning_effort=reasoning_effort,
        )
    from langchain_openai import ChatOpenAI

    return ChatOpenAI(
        model=model,
        temperature=0.3,
        timeout=180,
        max_retries=6,
        api_key=settings.openrouter_api_key,
        base_url="https://openrouter.ai/api/v1",
    )


def is_daily_limit(exc: BaseException) -> bool:
    """Per-minute 429s clear in seconds; a per-day one will not clear this run."""
    text = str(exc).lower()
    return "per day" in text or "(rpd)" in text or "(tpd)" in text


def is_rate_limit(exc: BaseException) -> bool:
    return type(exc).__name__ == "RateLimitError" or "429" in str(exc)


RATE_LIMIT_PAUSE_S = 60
RATE_LIMIT_ROUNDS = 3


def _load_ids(path: pathlib.Path) -> set[str]:
    if not path.exists():
        return set()
    return {json.loads(line)["id"] for line in path.read_text(encoding="utf-8").splitlines() if line.strip()}


def _append(path: pathlib.Path, record: dict) -> None:
    with path.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(record, ensure_ascii=False) + "\n")


async def _run(pending: list[dict], teacher, teacher_name: str, concurrency: int, out: pathlib.Path) -> dict:
    from langchain_core.messages import HumanMessage, SystemMessage

    try:
        await teacher.ainvoke([HumanMessage(content="Reply with OK.")])
    except Exception as exc:
        raise SystemExit(
            f"Teacher {teacher_name} unusable ({type(exc).__name__}: {str(exc)[:200]}). Check the API key, "
            "the daily quota, and that this network allows the provider (see SSL_CERT_FILE in the README)."
        ) from exc

    sem = asyncio.Semaphore(concurrency)
    stop = asyncio.Event()
    counts = {"kept": 0, "rejected": 0, "failed": 0}

    async def one(example: dict) -> None:
        if stop.is_set():
            return
        msgs = [
            SystemMessage(content=m["content"])
            if m["role"] == "system"
            else HumanMessage(content=m["content"])
            for m in example["prompt"]
        ]
        async with sem:
            if stop.is_set():
                return
            for attempt in range(RATE_LIMIT_ROUNDS + 1):
                try:
                    reply = await teacher.ainvoke(msgs)
                    break
                except Exception as exc:
                    if is_daily_limit(exc):
                        if not stop.is_set():
                            log.warning(
                                "daily limit reached for %s; stopping. Re-run later to resume.", teacher_name
                            )
                        stop.set()
                        return
                    # The SDK's own retries were not enough; let the minute window fully reset.
                    if is_rate_limit(exc) and attempt < RATE_LIMIT_ROUNDS:
                        await asyncio.sleep(RATE_LIMIT_PAUSE_S)
                        continue
                    counts["failed"] += 1
                    log.warning(
                        "teacher call failed for %s: %s: %s",
                        example["id"],
                        type(exc).__name__,
                        str(exc)[:160],
                    )
                    return
        text = reply.content if isinstance(reply.content, str) else str(reply.content)
        meta = example["meta"]
        score = score_itinerary(text, set(meta["expected_days"]), meta["currency"], meta["expects_logistics"])
        if score.passed:
            counts["kept"] += 1
            _append(
                out / "raw.jsonl",
                {
                    **example,
                    "completion": [{"role": "assistant", "content": text.strip()}],
                    "meta": {**meta, "teacher": teacher_name, "score": score.as_dict()},
                },
            )
        else:
            counts["rejected"] += 1
            _append(
                out / "rejected.jsonl",
                {"id": example["id"], "teacher": teacher_name, "score": score.as_dict()},
            )
        done = counts["kept"] + counts["rejected"]
        if done % 10 == 0:
            log.info(
                "progress: %d kept, %d rejected, %d failed",
                counts["kept"],
                counts["rejected"],
                counts["failed"],
            )

    await asyncio.gather(*(one(e) for e in pending))
    return counts


def write_splits(raw_path: pathlib.Path, out: pathlib.Path) -> dict[str, int]:
    splits: dict[str, list[str]] = {"train": [], "val": [], "test": []}
    if raw_path.exists():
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
    parser.add_argument("--provider", choices=["groq", "openrouter"], default="groq")
    parser.add_argument("--teacher-model", default="openai/gpt-oss-120b")
    parser.add_argument(
        "--reasoning-effort", choices=["low", "medium", "high"], default="low", help="Groq gpt-oss only"
    )
    # Groq's free tier allows 8,000 tokens/min (~4 calls); parallel calls only add 429 retries.
    parser.add_argument("--concurrency", type=int, default=1)
    parser.add_argument("--max-calls", type=int, help="cap teacher calls this run, e.g. to fit a daily quota")
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")
    logging.getLogger("httpx").setLevel(logging.WARNING)

    args.out.mkdir(parents=True, exist_ok=True)
    raw_path = args.out / "raw.jsonl"
    done = _load_ids(raw_path) | _load_ids(args.out / "rejected.jsonl")
    pending = [e for e in build_requests(sample_inputs(args.n, args.seed)) if e["id"] not in done]
    total = len(pending)
    if args.max_calls is not None:
        pending = pending[: args.max_calls]
    teacher_name = f"{args.provider}:{args.teacher_model}"
    if args.provider == "groq":
        teacher_name += f"@{args.reasoning_effort}"
    log.info("%d prompts left (%d done); sending %d to %s", total, len(done), len(pending), teacher_name)

    teacher = make_teacher(args.provider, args.teacher_model, args.reasoning_effort)
    counts = asyncio.run(_run(pending, teacher, teacher_name, args.concurrency, args.out))
    log.info("this run: %s", counts)
    log.info("splits: %s", write_splits(raw_path, args.out))


if __name__ == "__main__":
    main()
