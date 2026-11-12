"""Invented Yahoo and SEC payloads for the company-card tests.

Tickers are real so the CLI paths read naturally; every price, share count
and amount below is made up. Nothing here reads the private dataset or the
network (``fake_http`` stands in for it and counts calls).
"""

from __future__ import annotations

import datetime as dt
import json

TODAY = dt.date(2026, 11, 1)
LAST_DAY = dt.date(2026, 10, 30)  # a Friday
NOW = dt.datetime(2026, 11, 1, 6, 0, tzinfo=dt.timezone.utc)
NOW_ISO = "2026-11-01T06:00:00+00:00"


def _business_days(end: dt.date, n: int) -> list[dt.date]:
    days: list[dt.date] = []
    cursor = end
    while len(days) < n:
        if cursor.weekday() < 5:
            days.append(cursor)
        cursor -= dt.timedelta(days=1)
    return sorted(days)


def _stamp(day: dt.date) -> int:
    return int(dt.datetime(day.year, day.month, day.day, 13, 30, tzinfo=dt.timezone.utc).timestamp())


def yahoo_payload(
    symbol: str,
    drops: dict[str, float] | None = None,
    *,
    splits: list[tuple[str, int, int]] | None = None,
    dividends: list[tuple[str, float]] | None = None,
    end: dt.date = LAST_DAY,
    n_days: int = 520,
    base: float = 100.0,
    fetched: str = "2026-10-31T20:00:00+00:00",
) -> dict:
    """Quiet series (moves within +-0.4%) with the given {iso date: percent move} injected."""
    drops = drops or {}
    days = _business_days(end, n_days)
    closes: list[float] = []
    price = base
    for i, day in enumerate(days):
        move = drops.get(day.isoformat())
        if move is None:
            move = (0.3 if i % 3 else -0.3) * (1 if i % 2 else 0.5)
        price = price * (1 + move / 100.0) if i else price
        closes.append(round(price, 4))
    result = {
        "meta": {"symbol": symbol, "longName": f"{symbol} Fixture Corp", "currency": "USD"},
        "timestamp": [_stamp(d) for d in days],
        "events": {
            "splits": {
                str(_stamp(dt.date.fromisoformat(d))): {"date": _stamp(dt.date.fromisoformat(d)), "numerator": a, "denominator": b}
                for d, a, b in (splits or [])
            },
            "dividends": {
                str(_stamp(dt.date.fromisoformat(d))): {"date": _stamp(dt.date.fromisoformat(d)), "amount": amount}
                for d, amount in (dividends or [])
            },
        },
        "indicators": {"quote": [{"close": closes, "volume": [1_000_000] * len(days)}], "adjclose": [{"adjclose": closes}]},
    }
    return {"fetched": fetched, "symbol": symbol, "raw": {"chart": {"result": [result], "error": None}}}


def entry(end: str, val: float, form: str = "10-Q", filed: str | None = None, start: str | None = None, fp: str = "Q1") -> dict:
    out = {"end": end, "val": val, "form": form, "filed": filed or end, "fp": fp}
    if start:
        out["start"] = start
    return out


def fy(tag_vals: float, form: str = "10-K") -> dict:
    return entry("2025-12-31", tag_vals, form=form, filed="2026-02-10", start="2025-01-01", fp="FY")


def sec_payload(facts: dict, cik: str = "0000000001", fetched: str = "2026-10-30T20:00:00+00:00") -> dict:
    return {"fetched": fetched, "cik": cik, "entity": "Fixture Corp", "facts": facts}


def shares_facts(*points: tuple[str, float, str], tag: str = "dei:EntityCommonStockSharesOutstanding") -> dict:
    """(period end, shares, filed date) points."""
    return {tag: {"shares": [entry(end, val, filed=filed) for end, val, filed in points]}}


DEBT_FACTS = {
    "us-gaap:LongTermDebtNoncurrent": {"USD": [entry("2026-09-30", 2_000_000_000.0)]},
    "us-gaap:LongTermDebtCurrent": {"USD": [entry("2026-09-30", 100_000_000.0)]},
}
#: Operating cash flow 1,000m, capex 200m -> free cash flow 800m.
CASHFLOW_FACTS = {
    "us-gaap:NetCashProvidedByUsedInOperatingActivities": {"USD": [fy(1_000_000_000.0)]},
    "us-gaap:PaymentsToAcquirePropertyPlantAndEquipment": {"USD": [fy(200_000_000.0)]},
}
#: Dividend per share 2.0 on 100m diluted shares -> 200m estimated; cover 4.0x.
ESTIMATE_DIVIDEND_FACTS = {
    "us-gaap:CommonStockDividendsPerShareCashPaid": {"USD/shares": [fy(2.0)]},
    "us-gaap:WeightedAverageNumberOfDilutedSharesOutstanding": {"shares": [fy(100_000_000.0)]},
}
#: Cash dividends paid 400m -> cover 2.0x on the 800m free cash flow.
REPORTED_DIVIDEND_FACTS = {"us-gaap:PaymentsOfDividendsCommonStock": {"USD": [fy(400_000_000.0)]}}


def merge(*parts: dict) -> dict:
    out: dict = {}
    for part in parts:
        out.update(part)
    return out


def zts_facts() -> dict:
    return merge(
        shares_facts(("2026-02-06", 422_000_000, "2026-02-12"), ("2026-05-01", 419_000_000, "2026-05-07"), ("2026-07-31", 413_000_000, "2026-08-06")),
        DEBT_FACTS, CASHFLOW_FACTS, ESTIMATE_DIVIDEND_FACTS,
    )


def xyl_facts() -> dict:
    return merge(
        shares_facts(("2026-02-06", 243_000_000, "2026-02-12"), ("2026-07-31", 242_000_000, "2026-08-06")),
        DEBT_FACTS, CASHFLOW_FACTS, REPORTED_DIVIDEND_FACTS,
    )


def nvo_facts() -> dict:
    """Foreign filer: IFRS cash-flow and dividend tags, no debt tag, no share history."""
    return {
        "ifrs-full:CashFlowsFromUsedInOperatingActivities": {"DKK": [fy(80_000_000_000.0, form="20-F")]},
        "ifrs-full:PurchaseOfPropertyPlantAndEquipmentClassifiedAsInvestingActivities": {"DKK": [fy(20_000_000_000.0, form="20-F")]},
        "ifrs-full:DividendsPaidClassifiedAsFinancingActivities": {"DKK": [fy(30_000_000_000.0, form="20-F")]},
    }


def hon_facts() -> dict:
    """Shares halve between the 31 Mar and 30 Jun 2026 filings (reverse split 29 Jun 2026)."""
    return merge(
        shares_facts(
            ("2026-01-23", 636_000_000, "2026-02-17"),
            ("2026-03-31", 634_000_000, "2026-04-23"),
            ("2026-06-30", 317_000_000, "2026-07-23"),
            ("2026-09-30", 317_500_000, "2026-10-22"),
        ),
        DEBT_FACTS, CASHFLOW_FACTS, REPORTED_DIVIDEND_FACTS,
    )


def fake_http(routes: dict[str, object], calls: list[str] | None = None):
    """Return an ``http_get`` serving ``{url substring: payload}``; unknown URLs return None.

    A cached-shape Yahoo payload (``{"fetched", "symbol", "raw"}``) is served as
    its ``raw`` body, which is what the real endpoint returns.
    """
    log = calls if calls is not None else []

    def http_get(url: str, user_agent: str):
        log.append(url)
        for needle, body in routes.items():
            if needle in url:
                if isinstance(body, dict) and "raw" in body and "fetched" in body:
                    body = body["raw"]
                return body if isinstance(body, bytes) else json.dumps(body).encode()
        return None

    http_get.calls = log  # type: ignore[attr-defined]
    return http_get


def edgar_document(facts: dict) -> dict:
    """Wrap filtered-style facts into the shape EDGAR companyfacts returns."""
    out: dict = {"entityName": "Fixture Corp", "facts": {"us-gaap": {}, "dei": {}, "ifrs-full": {}}}
    for key, units in facts.items():
        taxonomy, tag = key.split(":")
        out["facts"][taxonomy][tag] = {"units": units}
    out["facts"]["us-gaap"]["Revenues"] = {"units": {"USD": [entry("2026-09-30", 1.0)]}}  # must be dropped
    return out
