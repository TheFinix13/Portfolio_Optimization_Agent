"""Analysis maths, checked against hand-worked numbers."""

from __future__ import annotations

import math

import pytest

from app.core.analysis import (
    book_backcast,
    build_basic,
    concentration,
    correlation,
    max_drawdown,
    pearson,
    statement_risk,
)
from app.core.price_history import PriceSeries


def _row(symbol, value, cost, broker="alpha", cls="Equity — Common stock"):
    return {
        "symbol": symbol,
        "broker": broker,
        "instrument_class": cls,
        "value_usd": value,
        "cost_usd": cost,
        "gain_usd": round(value - cost, 2),
        "gain_pct": round((value - cost) / cost * 100, 2),
        "weight_pct": 0.0,
    }


def test_hhi_and_effective_n_on_the_fixture(payload):
    conc = concentration(payload["assets"]["rows"])
    # Weights 150, 100, 80, 60 over 390.
    expected = sum((v / 390) ** 2 for v in (150, 100, 80, 60))
    assert conc["hhi"] == round(expected, 4)
    assert conc["effective_n"] == round(1 / expected, 1)
    assert conc["below_cost"] == {"count": 2, "share_pct": 50.0}
    assert [r["symbol"] for r in conc["losers"]] == ["ZZLONGTICKERNAME", "ZZB"]


def test_equal_weights_give_effective_n_equal_to_count():
    rows = [_row(s, 100.0, 90.0) for s in ("A", "B", "C", "D", "E")]
    conc = concentration(rows)
    assert conc["hhi"] == 0.2
    assert conc["effective_n"] == 5.0


def test_top_three_share_is_of_winners_gain_only():
    rows = [
        _row("A", 160, 100),  # +60
        _row("B", 130, 100),  # +30
        _row("C", 110, 100),  # +10
        _row("D", 100, 90),   # +10
        _row("E", 50, 100),   # -50, ignored by the share
    ]
    top = concentration(rows)["top3_gain"]
    assert top["symbols"] == ["A", "B", "C"]
    assert top["winners_gain_usd"] == 110.0
    assert top["share_pct"] == round(100 / 110 * 100, 2)
    # Same three names against net gain (60+30+10+10-50 = 60).
    assert top["net_gain_usd"] == 60.0
    assert top["net_share_pct"] == round(100 / 60 * 100, 2)


def test_broker_and_class_shares_sum_to_100(payload):
    conc = concentration(payload["assets"]["rows"])
    assert round(sum(s["share_pct"] for s in conc["broker_shares"])) == 100
    assert round(sum(s["share_pct"] for s in conc["class_shares"])) == 100


def test_pearson_known_cases():
    assert pearson([1, 2, 3, 4], [2, 4, 6, 8]) == pytest.approx(1.0)
    assert pearson([1, 2, 3, 4], [8, 6, 4, 2]) == pytest.approx(-1.0)
    assert pearson([1, 2, 3], [5, 5, 5]) is None
    assert pearson([1, 2], [1, 2]) is None


def test_max_drawdown_uses_the_running_peak():
    assert max_drawdown([100, 120, 90, 130, 117]) == pytest.approx(-25.0)
    assert max_drawdown([100, 101, 102]) == 0.0
    assert max_drawdown([100]) is None


def test_statement_returns_net_out_deposits(dataset):
    risk = statement_risk(dataset)
    # Sep 2025 has no beginning value and is skipped; Jan 2026 is 1000 -> 900.
    assert risk["months"] == [
        {"month": "2026-01", "return_pct": -10.0, "funding_usd": 0.0}
    ]
    assert risk["n"] == 1
    assert risk["vol_annual_pct"] is None
    assert risk["max_drawdown_pct"] == -10.0
    assert risk["method"] == "net of funding journals"


def test_statement_volatility_is_annualised_by_root_twelve(dataset):
    from dataclasses import replace

    base = dataset.alder_month_ends[-1]
    months = [
        replace(base, month="2026-01", beginning_value_usd=1000, ending_value_usd=1100, deposits_usd=50),
        replace(base, month="2026-02", beginning_value_usd=1100, ending_value_usd=1045, deposits_usd=0),
    ]
    risk = statement_risk(replace(dataset, alder_month_ends=months))
    assert [m["return_pct"] for m in risk["months"]] == [5.0, -5.0]
    sd = math.sqrt(((0.05) ** 2 + (0.05) ** 2) / 1)
    assert risk["vol_annual_pct"] == round(sd * math.sqrt(12) * 100, 2)


def test_statement_nets_out_alder_jnlc_funding(dataset):
    """December-style funding month: +708 JNLC turns a +20.3 headline into about -0.8."""
    from dataclasses import replace

    from app.core.private_loader import Transaction

    base = dataset.alder_month_ends[-1]
    months = [
        replace(
            base,
            month="2025-12",
            beginning_value_usd=3500.0,
            ending_value_usd=4180.0,
            deposits_usd=0.0,
            withdrawals_usd=0.0,
        )
    ]
    funding = Transaction(
        broker="alder",
        date="2025-12-08",
        type="JNLC",
        symbol="",
        qty=None,
        price=None,
        amount_usd=708.0,
        source="statement",
    )
    risk = statement_risk(replace(dataset, alder_month_ends=months, transactions=[funding]))
    assert risk["months"][0]["return_pct"] == pytest.approx(-0.8, abs=0.05)
    assert risk["months"][0]["funding_usd"] == 708.0


def _series(symbol, closes):
    dates = [f"2026-01-{i + 1:02d}" for i in range(len(closes))]
    return PriceSeries(symbol=symbol, dates=dates, closes=closes, source="synthetic")


def test_backcast_holds_weights_fixed():
    rows = [_row("A", 300, 300), _row("B", 100, 100)]
    hist = {
        "A": _series("A", [100, 110, 110, 110, 110, 110, 110]),
        "B": _series("B", [100, 100, 100, 100, 100, 100, 90]),
    }
    out = book_backcast(rows, hist)
    # Day 2: 0.75 * 10% = +7.5%; last day: 0.25 * -10% = -2.5%.
    assert out["n_days"] == 6
    assert out["index"][-1]["value"] == round(100 * 1.075 * 0.975, 2)
    assert out["coverage_pct"] == 100.0


def test_backcast_skips_days_with_thin_coverage():
    rows = [_row("A", 300, 300), _row("B", 100, 100)]
    hist = {
        "A": _series("A", [100, 101]),
        "B": _series("B", [100, 101, 102, 103, 104, 105, 106]),
    }
    # After day 2 only B (25% of the book) has prices, below the 60% floor.
    assert book_backcast(rows, hist)["n_days"] == 0


def test_correlation_uses_single_names_only():
    up = [100 + i + (i % 3) for i in range(40)]
    rows = [_row("QVFX", 300, 200), _row("QFJX", 200, 200), _row("QZWX", 500, 400, cls="Equity ETF — Broad market")]
    hist = {
        "QVFX": _series("QVFX", up),
        "QFJX": _series("QFJX", [v * 2 for v in up]),
        "QZWX": _series("QZWX", up),
    }
    out = correlation(rows, hist)
    assert out["symbols"] == ["QVFX", "QFJX"]
    assert out["matrix"][0][1] == pytest.approx(1.0)
    assert out["mean_pair"] == pytest.approx(1.0)


def test_behaviour_notes_are_one_sentence_each(dataset, payload):
    basic = build_basic(dataset, payload["assets"])
    ids = [note["id"] for note in basic["behaviour"]]
    assert ids == ["basket", "no_recent_buy", "gain_concentration", "cash_floor"]
    for note in basic["behaviour"]:
        sentence = note["sentence"].strip()
        assert sentence.endswith(".")
        assert sentence.count(". ") == 0, sentence
    cash = basic["behaviour"][-1]
    assert cash["status"] == "breach"
    assert "as of" in cash["sentence"]
    recent = next(n for n in basic["behaviour"] if n["id"] == "no_recent_buy")
    assert recent["status"] == "note"
    gain = next(n for n in basic["behaviour"] if n["id"] == "gain_concentration")
    assert "disposition" not in gain["sentence"].lower()
    assert "thesis break" in gain["sentence"]


def test_basket_counts_distinct_buy_dates_not_tickets(dataset):
    from dataclasses import replace

    from app.core.analysis import behaviour, concentration
    from app.core.private_loader import Transaction

    # Two same-day tickets for ZZA must still count as one buy date.
    extra = [
        Transaction(
            broker="alpha",
            date="2025-03-05",
            type="BUY",
            symbol="ZZA",
            qty=0.1,
            price=10.0,
            amount_usd=-1.0,
            source="statement",
        ),
        Transaction(
            broker="alpha",
            date="2025-06-01",
            type="BUY",
            symbol="ZZB",
            qty=1.0,
            price=20.0,
            amount_usd=-20.0,
            source="statement",
        ),
    ]
    enriched = replace(dataset, transactions=list(dataset.transactions) + extra)
    from app.core.assets_hub import build_assets

    assets = build_assets(enriched)
    note = next(n for n in behaviour(enriched, assets["rows"], concentration(assets["rows"])) if n["id"] == "basket")
    # ZZA one date, QRDX one date, ZZB one date → 3 of 3.
    assert note["figure"] == "3 of 3"
    assert "single date" in note["sentence"]
