from __future__ import annotations

import pytest
from agents.fx_quotes import (
    FxQuoteBundle,
    parse_malaysia_johor,
    parse_mid_market,
    parse_thailand_phuket,
    parse_vietnam_bank,
    parse_vietnam_market,
    select_planning_quotes,
)


def test_parse_vietnam_market_uses_narrative_buying_rate():
    quote = parse_vietnam_market(
        "<p>Giá Đô la Mỹ hiện đang được mua vào là 25.876 và bán ra là 25.996.</p>",
        "2026-09-11T08:00:00+07:00",
    )
    assert quote.rate == 25_876
    assert quote.confidence == "survey"


def test_parse_vietnam_bank_cash_rate():
    quote = parse_vietnam_bank(
        "<p>Vietcombank niêm yết USD mua tiền mặt ở mức 25.710 VND, mua chuyển khoản 25.740 VND.</p>"
    )
    assert quote.rate == 25_710
    assert quote.confidence == "official"


def test_parse_johor_filters_non_johor_branches():
    markup = """
      <div>Max Money (Mid Valley Megamall) Kuala Lumpur You have: USD 1
      Rate: 0.2465 You will get approximately MYR 4.05</div>
      <div>Max Money (CIQ) Johor You have: USD 1 Rate: 0.2481
      You will get approximately MYR 4.03</div>
      <div>Max Money (Kulai) Johor You have: USD 1 Rate: 0.2478
      You will get approximately MYR 4.03</div>
    """
    quotes = parse_malaysia_johor(markup)
    assert {quote.provider for quote in quotes} == {"Max Money (CIQ)", "Max Money (Kulai)"}
    assert all(quote.rate == 4.03 for quote in quotes)


def test_parse_johor_ignores_previous_day_quotes():
        markup = """
            <div>TODAY</div>
            <div>Merchantrade Asia Sdn. Bhd. (Paradigm Mall Johor) Johor
            You have: USD 1 Rate: 0.2528 You will get approximately MYR 3.95</div>
            <div>Previous Days</div>
            <div>Max Money (CIQ) Johor You have: USD 1 Rate: 0.2481
            You will get approximately MYR 4.03</div>
        """
        quotes = parse_malaysia_johor(markup)
        assert [(quote.provider, quote.rate) for quote in quotes] == [
                ("Merchantrade Asia Sdn. Bhd. (Paradigm Mall Johor)", 3.95),
        ]


def test_parse_phuket_rates_by_note_size():
    markup = """
      <div>Last Updated: 11-09-2026 12:56</div>
      <div>USD 50-100 32.93 33.08</div>
      <div>MYR 50-100 8.05 8.14</div>
      <div>MYR 5-20 7.79 8.04</div>
      <div>MYR 1-2 7.13 7.84</div>
    """
    quotes = parse_thailand_phuket(markup)
    assert next(q for q in quotes if q.base_currency == "USD").rate == 32.93
    myr_quotes = [q for q in quotes if q.base_currency == "MYR"]
    assert [q.rate for q in myr_quotes] == [8.05, 7.79, 7.13]


def test_parse_phuket_embedded_records_accept_variable_decimal_places():
        markup = '''
            <div>Last Updated: 11-09-2026 12:56</div>
            <script>const __ALL_EXCHANGE_RATES = JSON.parse(`{
                "USD-1":{"currency":"USD","denomination":"50-100","buying_rate":"32.9"},
                "MYR-1":{"currency":"MYR","denomination":"50-100","buying_rate":"8.05"},
                "GBP-1":{"currency":"GBP","denomination":"5-20","buying_rate":"44.4"},
                "EUR-1":{"currency":"EUR","denomination":"100-500","buying_rate":"38.1"},
                "AUD-1":{"currency":"AUD","denomination":"5-100","buying_rate":"23.4"}
            }`);</script>
        '''
        quotes = parse_thailand_phuket(markup)
        assert next(q for q in quotes if q.base_currency == "USD").rate == 32.9
        assert next(q for q in quotes if q.base_currency == "MYR").rate == 8.05
        assert next(q for q in quotes if q.base_currency == "GBP").rate == 44.4
        assert next(q for q in quotes if q.base_currency == "EUR").rate == 38.1
        assert next(q for q in quotes if q.base_currency == "AUD").rate == 23.4


def test_planning_quote_prefers_best_destination_rate_and_large_myr_notes():
    quotes = [
        parse_vietnam_market("mua vào là 25.876 và bán ra là 25.996"),
        parse_vietnam_bank("mua tiền mặt ở mức 25.710 VND"),
        *parse_thailand_phuket(
            "Last Updated: 11-09-2026 12:56 USD 50-100 32.93 33.08 "
            "MYR 50-100 8.05 8.14 MYR 5-20 7.79 8.04"
        ),
    ]
    selected = select_planning_quotes(quotes)
    assert selected["USD/VND"].rate == 25_876
    assert selected["USD/THB"].rate == 32.93
    assert selected["MYR/THB"].rate == 8.05


def test_parse_mid_market_cross_rate():
    quotes = parse_mid_market({"rates": {"VND": 25_918.5, "MYR": 4.07, "THB": 33.07}})
    cross = next(q for q in quotes if q.base_currency == "MYR")
    assert cross.rate == pytest.approx(33.07 / 4.07)


def test_fx_quotes_endpoint_combines_destination_and_india_rates(client, monkeypatch):
    import main
    from agents.forex import ForexRates

    quote = parse_vietnam_market("mua vào là 25.876 và bán ra là 25.996")

    async def fake_destination_quotes(force=False):
        assert force is False
        return FxQuoteBundle(
            fetched_at="2026-09-11T12:00:00+00:00",
            quotes=[quote],
            planning_quotes={"USD/VND": quote},
            warnings=[],
        )

    async def fake_india_rates(_currencies):
        return ForexRates({"USD": 96.48, "VND": 0.00395}, "test-provider")

    monkeypatch.setattr(main, "fetch_destination_quotes", fake_destination_quotes)
    monkeypatch.setattr(main, "fetch_inr_rates", fake_india_rates)

    response = client.get("/api/fx/quotes")

    assert response.status_code == 200
    body = response.json()
    assert body["planning_quotes"]["USD/VND"]["rate"] == 25_876
    assert body["india_retail"]["rates"]["USD"] == 96.48
    assert body["india_retail"]["provider"] == "test-provider"
