"""Destination cash exchange-rate aggregation.

The existing forex agent answers a different question: what does an Indian
retail counter charge for one unit of foreign currency? This module collects
what a traveler receives when selling clean foreign banknotes overseas.
"""
from __future__ import annotations

import asyncio
import html
import json
import re
import time
from datetime import UTC, datetime
from html.parser import HTMLParser
from typing import Literal
from zoneinfo import ZoneInfo

import httpx
from pydantic import BaseModel, Field

QuoteKind = Literal["mid_market", "destination_cash"]
Confidence = Literal["official", "aggregator", "survey"]


class FxQuote(BaseModel):
    base_currency: str
    quote_currency: str
    rate: float
    quote_kind: QuoteKind
    customer_action: Literal["sell_base"] = "sell_base"
    provider: str
    location: str
    denominations: list[str] = Field(default_factory=list)
    observed_at: str
    source_url: str
    confidence: Confidence
    is_stale: bool = False
    note: str = ""


class FxQuoteBundle(BaseModel):
    fetched_at: str
    quotes: list[FxQuote]
    planning_quotes: dict[str, FxQuote]
    warnings: list[str]


_MID_MARKET_URL = "https://api.exchangerate-api.com/v4/latest/USD"
_VIETNAM_MARKET_URL = "https://chogia.vn/ngoai-te/usd-cho-den/"
_VIETNAM_BANK_URL = "https://webgia.vn/ty-gia-usd"
_MALAYSIA_JOHOR_URL = "https://cashchanger.co/malaysia/city-johor-bahru/usd-to-myr"
_THAILAND_PHUKET_URL = "https://mamyexchange.com/exchange-rates/"

_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
        "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124 Safari/537.36"
    ),
    "Accept": "text/html,application/json;q=0.9,*/*;q=0.8",
    "Accept-Language": "en-US,en;q=0.9,vi;q=0.7,th;q=0.6",
}
_TIMEOUT_S = 10
_CACHE_TTL_S = 15 * 60
_cache: tuple[float, FxQuoteBundle] | None = None
_cache_lock = asyncio.Lock()


class _TextExtractor(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.parts: list[str] = []

    def handle_data(self, data: str) -> None:
        if data.strip():
            self.parts.append(data.strip())


def _visible_text(markup: str) -> str:
    parser = _TextExtractor()
    parser.feed(html.unescape(markup))
    return re.sub(r"\s+", " ", " ".join(parser.parts))


def _number(value: str) -> float:
    cleaned = value.strip().replace(",", "")
    # Vietnamese rate pages use periods as thousands separators.
    if re.fullmatch(r"\d{1,3}(?:\.\d{3})+", cleaned):
        cleaned = cleaned.replace(".", "")
    return float(cleaned)


def _now() -> str:
    return datetime.now(UTC).isoformat()


def _local_timestamp(value: str, timezone: str) -> str:
    for pattern in ("%d-%m-%Y %H:%M", "%d/%m/%Y %H:%M"):
        try:
            return datetime.strptime(value, pattern).replace(tzinfo=ZoneInfo(timezone)).isoformat()
        except ValueError:
            continue
    return _now()


def parse_vietnam_market(markup: str, observed_at: str | None = None) -> FxQuote:
    """Parse the market-survey narrative, avoiding its occasionally inverted chart labels."""
    text = _visible_text(markup)
    match = re.search(
        r"(?:được\s+)?mua\s+vào\s+là\s*([\d.,]+).*?bán\s+ra\s+là\s*([\d.,]+)",
        text,
        re.IGNORECASE,
    )
    if not match:
        raise ValueError("Vietnam market buying rate not found")
    rate = _number(match.group(1))
    if not 20_000 <= rate <= 35_000:
        raise ValueError("Vietnam market buying rate is implausible")
    return FxQuote(
        base_currency="USD",
        quote_currency="VND",
        rate=rate,
        quote_kind="destination_cash",
        provider="Cho Gia market survey",
        location="Vietnam market survey",
        denominations=["50", "100"],
        observed_at=observed_at or _now(),
        source_url=_VIETNAM_MARKET_URL,
        confidence="survey",
        note="Market survey, not a guaranteed quote from a named HCMC counter.",
    )


def parse_vietnam_bank(markup: str, observed_at: str | None = None) -> FxQuote:
    text = _visible_text(markup)
    match = re.search(r"mua\s+tiền\s+mặt\s+(?:ở\s+mức\s*)?([\d.,]+)\s*VND", text, re.IGNORECASE)
    if not match:
        raise ValueError("Vietnam bank cash buying rate not found")
    rate = _number(match.group(1))
    if not 20_000 <= rate <= 35_000:
        raise ValueError("Vietnam bank cash buying rate is implausible")
    return FxQuote(
        base_currency="USD",
        quote_currency="VND",
        rate=rate,
        quote_kind="destination_cash",
        provider="Vietcombank",
        location="Vietnam",
        denominations=["50", "100"],
        observed_at=observed_at or _now(),
        source_url=_VIETNAM_BANK_URL,
        confidence="official",
        note="Licensed-bank cash buying benchmark.",
    )


def parse_malaysia_johor(markup: str, observed_at: str | None = None) -> list[FxQuote]:
    text = _visible_text(markup)
    current_rates = re.split(r"Previous\s+Days", text, maxsplit=1, flags=re.IGNORECASE)[0]
    pattern = re.compile(
        r"(?P<provider>(?:Max\s+Money|Merchantrade\s+Asia\s+Sdn\.?\s+Bhd\.?)\s*\([^)]+\))"
        r"\s+(?P<area>Johor|[A-Za-z ]+?)\s+You\s+have:\s*USD\s*1\b.*?"
        r"You\s+will\s+get\s+approximately\s+MYR\s*(?P<rate>\d+(?:\.\d+)?)",
        re.IGNORECASE,
    )
    quotes: list[FxQuote] = []
    for match in pattern.finditer(current_rates):
        provider = re.sub(r"\s+", " ", match.group("provider")).strip()
        if not any(token in provider.lower() for token in ("ciq", "kulai", "gelang patah", "johor", "senai")):
            continue
        rate = float(match.group("rate"))
        if not 2.5 <= rate <= 6:
            continue
        quotes.append(FxQuote(
            base_currency="USD",
            quote_currency="MYR",
            rate=rate,
            quote_kind="destination_cash",
            provider=provider,
            location="Johor",
            denominations=["50", "100"],
            observed_at=observed_at or _now(),
            source_url=_MALAYSIA_JOHOR_URL,
            confidence="aggregator",
            note="Indicative licensed money-changer rate; confirm stock and board rate.",
        ))
    if not quotes:
        raise ValueError("Johor USD buying rates not found")
    return quotes


def parse_thailand_phuket(markup: str) -> list[FxQuote]:
    text = _visible_text(markup)
    updated = re.search(r"Last\s+Updated:\s*(\d{2}-\d{2}-\d{4}\s+\d{2}:\d{2})", text, re.IGNORECASE)
    observed_at = _local_timestamp(updated.group(1), "Asia/Bangkok") if updated else _now()

    embedded = re.search(
        r"const\s+__ALL_EXCHANGE_RATES\s*=\s*JSON\.parse\(`(?P<data>.*?)`\)",
        markup,
        re.DOTALL,
    )
    records: list[dict] = []
    if embedded:
        parsed = json.loads(embedded.group("data"))
        if isinstance(parsed, dict):
            records = [record for record in parsed.values() if isinstance(record, dict)]

    def buying_rate(currency: str, denomination: str) -> float | None:
        record = next(
            (
                item for item in records
                if item.get("currency") == currency and item.get("denomination") == denomination
            ),
            None,
        )
        if record:
            try:
                return float(record["buying_rate"])
            except (KeyError, TypeError, ValueError):
                return None
        match = re.search(
            rf"{currency}\s*{denomination.replace('-', r'\s*-\s*')}\s*(\d+(?:\.\d+)?)\s*(\d+(?:\.\d+)?)",
            text,
            re.IGNORECASE,
        )
        return float(match.group(1)) if match else None

    usd_rate = buying_rate("USD", "50-100")
    if usd_rate is None:
        raise ValueError("Phuket USD 50-100 buying rate not found")
    if not 20 <= usd_rate <= 50:
        raise ValueError("Phuket USD buying rate is implausible")

    quotes = [FxQuote(
        base_currency="USD",
        quote_currency="THB",
        rate=usd_rate,
        quote_kind="destination_cash",
        provider="Mamy Exchange",
        location="Phuket",
        denominations=["50", "100"],
        observed_at=observed_at,
        source_url=_THAILAND_PHUKET_URL,
        confidence="official",
        note="Phuket benchmark; compare the live board at a Patong branch before exchanging.",
    )]

    for denomination, denominations in (
        ("50-100", ["50", "100"]),
        ("5-20", ["5", "10", "20"]),
        ("1-2", ["1", "2"]),
    ):
        rate = buying_rate("MYR", denomination)
        if rate is not None:
            quotes.append(FxQuote(
                base_currency="MYR",
                quote_currency="THB",
                rate=rate,
                quote_kind="destination_cash",
                provider="Mamy Exchange",
                location="Phuket",
                denominations=denominations,
                observed_at=observed_at,
                source_url=_THAILAND_PHUKET_URL,
                confidence="official",
                note="Rate depends on MYR banknote denomination.",
            ))

    for currency, denomination, denominations in (
        ("GBP", "5-20", ["5", "10", "20"]),
        ("EUR", "100-500", ["100", "200", "500"]),
        ("AUD", "5-100", ["5", "10", "20", "50", "100"]),
    ):
        rate = buying_rate(currency, denomination)
        if rate is not None:
            quotes.append(FxQuote(
                base_currency=currency,
                quote_currency="THB",
                rate=rate,
                quote_kind="destination_cash",
                provider="Mamy Exchange",
                location="Phuket",
                denominations=denominations,
                observed_at=observed_at,
                source_url=_THAILAND_PHUKET_URL,
                confidence="official",
                note="Cash buying rate matched to the carried banknote denomination.",
            ))
    return quotes


def parse_mid_market(payload: dict, observed_at: str | None = None) -> list[FxQuote]:
    rates = payload.get("rates") if isinstance(payload, dict) else None
    if not isinstance(rates, dict):
        raise ValueError("Mid-market rates missing")
    timestamp = observed_at or _now()
    quotes: list[FxQuote] = []
    for currency in ("VND", "MYR", "THB"):
        value = rates.get(currency)
        if isinstance(value, (int, float)) and value > 0:
            quotes.append(FxQuote(
                base_currency="USD",
                quote_currency=currency,
                rate=float(value),
                quote_kind="mid_market",
                provider="ExchangeRate-API",
                location="Reference market",
                observed_at=timestamp,
                source_url=_MID_MARKET_URL,
                confidence="official",
                note="Reference rate only; not a cash-counter quote.",
            ))
    if rates.get("MYR") and rates.get("THB"):
        quotes.append(FxQuote(
            base_currency="MYR",
            quote_currency="THB",
            rate=float(rates["THB"]) / float(rates["MYR"]),
            quote_kind="mid_market",
            provider="ExchangeRate-API",
            location="Reference market",
            observed_at=timestamp,
            source_url=_MID_MARKET_URL,
            confidence="official",
            note="Reference cross-rate only; not a cash-counter quote.",
        ))
    return quotes


def select_planning_quotes(quotes: list[FxQuote]) -> dict[str, FxQuote]:
    selected: dict[str, FxQuote] = {}
    for pair in ("USD/VND", "USD/MYR", "USD/THB", "MYR/THB"):
        base, quote = pair.split("/")
        candidates = [
            item for item in quotes
            if item.base_currency == base
            and item.quote_currency == quote
            and item.quote_kind == "destination_cash"
        ]
        if not candidates:
            continue
        if pair == "MYR/THB":
            candidates = [item for item in candidates if "50" in item.denominations] or candidates
        selected[pair] = max(candidates, key=lambda item: item.rate)
    return selected


async def _get_text(client: httpx.AsyncClient, url: str) -> str:
    response = await client.get(url, headers=_HEADERS, follow_redirects=True, timeout=_TIMEOUT_S)
    response.raise_for_status()
    return response.text


async def _get_json(client: httpx.AsyncClient, url: str) -> dict:
    response = await client.get(url, headers=_HEADERS, follow_redirects=True, timeout=_TIMEOUT_S)
    response.raise_for_status()
    data = response.json()
    if not isinstance(data, dict):
        raise ValueError("Expected JSON object")
    return data


async def fetch_destination_quotes(force: bool = False) -> FxQuoteBundle:
    global _cache
    now_monotonic = time.monotonic()
    if not force and _cache and now_monotonic - _cache[0] < _CACHE_TTL_S:
        return _cache[1]

    async with _cache_lock:
        now_monotonic = time.monotonic()
        if not force and _cache and now_monotonic - _cache[0] < _CACHE_TTL_S:
            return _cache[1]

        async with httpx.AsyncClient() as client:
            results = await asyncio.gather(
                _get_json(client, _MID_MARKET_URL),
                _get_text(client, _VIETNAM_MARKET_URL),
                _get_text(client, _VIETNAM_BANK_URL),
                _get_text(client, _MALAYSIA_JOHOR_URL),
                _get_text(client, _THAILAND_PHUKET_URL),
                return_exceptions=True,
            )

        parsers = (
            ("mid-market", parse_mid_market),
            ("Vietnam market", parse_vietnam_market),
            ("Vietnam bank", parse_vietnam_bank),
            ("Johor money changers", parse_malaysia_johor),
            ("Phuket money changer", parse_thailand_phuket),
        )
        quotes: list[FxQuote] = []
        warnings: list[str] = []
        for result, (label, parser) in zip(results, parsers, strict=True):
            if isinstance(result, Exception):
                warnings.append(f"{label} source unavailable")
                continue
            try:
                parsed = parser(result)
                quotes.extend(parsed if isinstance(parsed, list) else [parsed])
            except (TypeError, ValueError):
                warnings.append(f"{label} response could not be parsed")

        if _cache:
            live_pairs = {
                (quote.base_currency, quote.quote_currency)
                for quote in quotes
                if quote.quote_kind == "destination_cash"
            }
            stale_pairs: set[tuple[str, str]] = set()
            for old_quote in _cache[1].quotes:
                pair = (old_quote.base_currency, old_quote.quote_currency)
                if old_quote.quote_kind != "destination_cash" or pair in live_pairs:
                    continue
                quotes.append(old_quote.model_copy(update={"is_stale": True}))
                stale_pairs.add(pair)
            for base, quote in sorted(stale_pairs):
                warnings.append(f"{base}/{quote} live source failed; showing the last successful cash quote.")

        if not quotes and _cache:
            stale_quotes = [quote.model_copy(update={"is_stale": True}) for quote in _cache[1].quotes]
            return FxQuoteBundle(
                fetched_at=_now(),
                quotes=stale_quotes,
                planning_quotes=select_planning_quotes(stale_quotes),
                warnings=[*warnings, "All live sources failed; showing the last successful quotes."],
            )
        if not quotes:
            raise RuntimeError("No FX quote providers returned usable data")

        bundle = FxQuoteBundle(
            fetched_at=_now(),
            quotes=quotes,
            planning_quotes=select_planning_quotes(quotes),
            warnings=warnings,
        )
        _cache = (time.monotonic(), bundle)
        return bundle
