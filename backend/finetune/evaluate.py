"""Compare models on the held-out test cities.

Serve the base model and the adapter from one vLLM process, so both are measured
on the same hardware:

    vllm serve Qwen/Qwen2.5-1.5B-Instruct --enable-lora --max-lora-rank 16 \\
        --lora-modules tripmind-itinerary=finetune/runs/qwen2.5-1.5b/adapter

    cd backend
    python -m finetune.evaluate --base-url http://localhost:8000/v1 \\
        --models Qwen/Qwen2.5-1.5B-Instruct tripmind-itinerary

The teacher's stored completions are scored too, as the reference row. Every
model is held to the structural bar in `finetune.quality`; ROUGE-L is measured
against the teacher.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import pathlib
import statistics
import time

import httpx

from finetune.quality import rouge_l_f1, score_itinerary

TEACHER = "teacher (reference)"


def load_split(path: pathlib.Path, limit: int | None = None) -> list[dict]:
    rows = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]
    return rows[:limit] if limit else rows


def score_row(example: dict, output: str) -> dict:
    meta = example["meta"]
    score = score_itinerary(output, set(meta["expected_days"]), meta["currency"], meta["expects_logistics"])
    return {**score.as_dict(), "rouge_l": rouge_l_f1(output, example["completion"][0]["content"])}


def _pct(values: list[float], q: float) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    return ordered[min(len(ordered) - 1, round(q * (len(ordered) - 1)))]


def summarise(rows: list[dict]) -> dict:
    """Aggregate per-example scores (plus optional latency/tokens) into one table row."""
    n = len(rows)
    if n == 0:
        return {"n": 0}

    def mean(key: str) -> float:
        return round(statistics.fmean(float(r[key]) for r in rows), 3)

    latencies = [r["latency_s"] for r in rows if "latency_s" in r]
    tps = [r["tokens_per_s"] for r in rows if r.get("tokens_per_s")]
    return {
        "n": n,
        "pass_rate": mean("passed"),
        "day_coverage": mean("day_coverage"),
        "cost_coverage": mean("cost_coverage"),
        "logistics_ok": round(sum(r["has_logistics"] == r["expects_logistics"] for r in rows) / n, 3),
        "currency_ok": mean("currency_ok"),
        "rouge_l": mean("rouge_l"),
        "p50_latency_s": round(_pct(latencies, 0.5), 2) if latencies else None,
        "p95_latency_s": round(_pct(latencies, 0.95), 2) if latencies else None,
        "tokens_per_s": round(statistics.fmean(tps), 1) if tps else None,
        "errors": sum(r.get("error", False) for r in rows),
    }


async def _generate(
    client: httpx.AsyncClient, model: str, example: dict, max_tokens: int, sem: asyncio.Semaphore
) -> dict:
    async with sem:
        started = time.perf_counter()
        try:
            r = await client.post(
                "/chat/completions",
                json={
                    "model": model,
                    "messages": example["prompt"],
                    "temperature": 0.3,
                    "max_tokens": max_tokens,
                },
            )
            r.raise_for_status()
        except httpx.HTTPError:
            return {
                **score_row(example, ""),
                "error": True,
                "expects_logistics": example["meta"]["expects_logistics"],
            }
        elapsed = time.perf_counter() - started
    body = r.json()
    text = body["choices"][0]["message"]["content"] or ""
    tokens = body.get("usage", {}).get("completion_tokens") or 0
    return {
        **score_row(example, text),
        "expects_logistics": example["meta"]["expects_logistics"],
        "latency_s": elapsed,
        "tokens_per_s": tokens / elapsed if elapsed and tokens else None,
    }


async def evaluate(
    examples: list[dict], base_url: str, models: list[str], api_key: str, max_tokens: int, concurrency: int
) -> dict[str, dict]:
    results = {
        TEACHER: summarise(
            [
                {
                    **score_row(e, e["completion"][0]["content"]),
                    "expects_logistics": e["meta"]["expects_logistics"],
                }
                for e in examples
            ]
        )
    }
    headers = {"Authorization": f"Bearer {api_key}"} if api_key else {}
    async with httpx.AsyncClient(base_url=base_url, headers=headers, timeout=300) as client:
        sem = asyncio.Semaphore(concurrency)
        for model in models:
            rows = await asyncio.gather(*(_generate(client, model, e, max_tokens, sem) for e in examples))
            results[model] = summarise(list(rows))
    return results


def to_markdown(results: dict[str, dict]) -> str:
    cols = [
        "n",
        "pass_rate",
        "day_coverage",
        "cost_coverage",
        "logistics_ok",
        "currency_ok",
        "rouge_l",
        "p50_latency_s",
        "p95_latency_s",
        "tokens_per_s",
        "errors",
    ]
    lines = ["| model | " + " | ".join(cols) + " |", "|---" * (len(cols) + 1) + "|"]
    for model, row in results.items():
        lines.append(
            f"| {model} | " + " | ".join("–" if row.get(c) is None else str(row.get(c)) for c in cols) + " |"
        )
    return "\n".join(lines)


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--data", type=pathlib.Path, default=pathlib.Path("finetune/data"))
    p.add_argument("--split", default="test")
    p.add_argument("--base-url", default="http://localhost:8000/v1")
    p.add_argument("--api-key", default="")
    p.add_argument("--models", nargs="+", required=True)
    p.add_argument("--limit", type=int)
    p.add_argument("--max-tokens", type=int, default=3072)
    p.add_argument("--concurrency", type=int, default=8)
    p.add_argument("--report", type=pathlib.Path, default=pathlib.Path("finetune/runs/eval_report.json"))
    args = p.parse_args()

    examples = load_split(args.data / f"{args.split}.jsonl", args.limit)
    results = asyncio.run(
        evaluate(examples, args.base_url, args.models, args.api_key, args.max_tokens, args.concurrency)
    )
    args.report.parent.mkdir(parents=True, exist_ok=True)
    args.report.write_text(json.dumps(results, indent=2))
    print(to_markdown(results))


if __name__ == "__main__":
    main()
