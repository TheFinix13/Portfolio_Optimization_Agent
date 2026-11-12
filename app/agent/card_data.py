"""Pure calculations for the company-card refresh. No network, no file I/O.

Spec: ``company-card-spec-2026-10.md`` (sections 5, 6, 7, 9).

Inputs are the Yahoo chart payload and the filtered SEC companyfacts dict
(shapes in ``card_sources.py``). Everything returned is a plain dict or list,
ready to be merged into ``cards/<TICKER>.json``. Nothing here reads holdings,
so nothing here can leak a balance.

Thresholds are placeholders from the spec, not calibrated:

* SHARE_COUNT_BREAK: shares outstanding (or a Yahoo split) change by more
  than 30% either way within 400 days (a halved or doubled count; QKRX).
* Share-count change worth a verdict re-check: 5% or more.
* Single-day move worth a verdict re-check: 8% or more.
"""

from __future__ import annotations

import datetime as dt
from dataclasses import dataclass, field

ISO = dt.date.fromisoformat

WORST_N = 6
WORST_WINDOW_DAYS = 400
RANGE_WINDOW_DAYS = 365
BREAK_WINDOW_DAYS = 400
#: ratio below this, or above its inverse, is a split-sized change.
BREAK_RATIO_LOW = 0.7
SHARE_CHANGE_PCT = 5.0
BIG_MOVE_PCT = 8.0
DIVIDEND_CHANGE_PCT = 1.0

REASON_NOT_FOUND = "reason not found"

SHARE_HISTORY_TAGS = (
    "dei:EntityCommonStockSharesOutstanding",
    "us-gaap:CommonStockSharesOutstanding",
    "ifrs-full:NumberOfSharesOutstanding",
)
DEBT_TAGS = (
    "us-gaap:LongTermDebt",
    "us-gaap:LongTermDebtNoncurrent",
    "us-gaap:LongTermDebtCurrent",
    "us-gaap:DebtCurrent",
    "us-gaap:ShortTermBorrowings",
    "us-gaap:ConvertibleNotesPayable",
    "us-gaap:LongTermDebtAndCapitalLeaseObligations",
    "us-gaap:NotesPayable",
    "us-gaap:SeniorNotes",
    "us-gaap:DebtInstrumentCarryingAmount",
    "ifrs-full:Borrowings",
    "ifrs-full:NoncurrentBorrowings",
    "ifrs-full:CurrentBorrowings",
    "ifrs-full:NoncurrentPortionOfNoncurrentBorrowings",
)
OCF_TAGS = (
    "us-gaap:NetCashProvidedByUsedInOperatingActivities",
    "us-gaap:NetCashProvidedByUsedInOperatingActivitiesContinuingOperations",
    "ifrs-full:CashFlowsFromUsedInOperatingActivities",
)
CAPEX_TAGS = (
    "us-gaap:PaymentsToAcquirePropertyPlantAndEquipment",
    "us-gaap:PaymentsToAcquireProductiveAssets",
    "ifrs-full:PurchaseOfPropertyPlantAndEquipmentClassifiedAsInvestingActivities",
)
DIVIDEND_PAID_TAGS = (
    "us-gaap:PaymentsOfDividendsCommonStock",
    "us-gaap:PaymentsOfDividends",
    "us-gaap:PaymentsOfOrdinaryDividends",
    "ifrs-full:DividendsPaidClassifiedAsFinancingActivities",
)
DPS_TAGS = (
    "us-gaap:CommonStockDividendsPerShareCashPaid",
    "us-gaap:CommonStockDividendsPerShareDeclared",
)
DILUTED_SHARES_TAGS = (
    "us-gaap:WeightedAverageNumberOfDilutedSharesOutstanding",
    "ifrs-full:WeightedAverageShares",
)
ANNUAL_FORMS = {"10-K", "10-K/A", "20-F", "20-F/A", "40-F"}


# ---------------------------------------------------------------- prices


@dataclass
class PriceData:
    symbol: str
    name: str | None
    currency: str | None
    #: (date, raw close, adjusted close, volume)
    rows: list[tuple[dt.date, float, float, float | None]] = field(default_factory=list)
    #: (date, numerator, denominator) as Yahoo records them
    splits: list[tuple[dt.date, float, float]] = field(default_factory=list)
    dividends: list[tuple[dt.date, float]] = field(default_factory=list)
    fetched: str | None = None


def _utc_date(timestamp: int | float | str) -> dt.date:
    return dt.datetime.fromtimestamp(int(timestamp), dt.timezone.utc).date()


def parse_yahoo_chart(payload: dict | None) -> PriceData | None:
    """Parse the cached Yahoo payload ``{fetched, symbol, raw}``."""
    try:
        result = payload["raw"]["chart"]["result"][0]
    except (TypeError, KeyError, IndexError):
        return None
    meta = result.get("meta") or {}
    indicators = result.get("indicators") or {}
    quote = (indicators.get("quote") or [{}])[0]
    closes = quote.get("close") or []
    volumes = quote.get("volume") or []
    adjusted = ((indicators.get("adjclose") or [{}])[0].get("adjclose")) or closes
    rows = []
    for i, stamp in enumerate(result.get("timestamp") or []):
        close = closes[i] if i < len(closes) else None
        adj = adjusted[i] if i < len(adjusted) else None
        if close is None or adj is None:
            continue
        volume = volumes[i] if i < len(volumes) else None
        rows.append((_utc_date(stamp), float(close), float(adj), volume))
    rows.sort(key=lambda r: r[0])
    events = result.get("events") or {}
    splits = sorted(
        (_utc_date(v.get("date", k)), float(v["numerator"]), float(v["denominator"]))
        for k, v in (events.get("splits") or {}).items()
        if v.get("denominator")
    )
    dividends = sorted(
        (_utc_date(v.get("date", k)), float(v["amount"]))
        for k, v in (events.get("dividends") or {}).items()
    )
    if not rows:
        return None
    return PriceData(
        symbol=payload.get("symbol") or meta.get("symbol") or "",
        name=meta.get("longName") or meta.get("shortName"),
        currency=meta.get("currency"),
        rows=rows,
        splits=splits,
        dividends=dividends,
        fetched=payload.get("fetched"),
    )


def daily_moves(price: PriceData) -> list[tuple[dt.date, float]]:
    """Adjusted-close daily moves in percent, keyed by the later date.

    The adjusted series is used so a split or a dividend does not show up as a
    fall; spin-off mechanics still do, which is why section 5 rule 6 exists.
    """
    out = []
    for i in range(1, len(price.rows)):
        previous = price.rows[i - 1][2]
        if previous:
            out.append((price.rows[i][0], (price.rows[i][2] / previous - 1.0) * 100.0))
    return out


def _event_for(day: dt.date, card_events: list[dict], price: PriceData) -> dict | None:
    iso = day.isoformat()
    for item in card_events or []:
        if str(item.get("date", "")) == iso and item.get("event"):
            return {
                "event": str(item["event"]),
                "source": str(item.get("source") or "card events list"),
            }
    for when, numerator, denominator in price.splits:
        if when == day:
            return {
                "event": (
                    f"Yahoo chart records a corporate-action adjustment on this date "
                    f"(ratio {numerator:g}:{denominator:g}); confirm against the filing"
                ),
                "source": "yahoo chart events (secondary)",
            }
    return None


def worst_days(
    price: PriceData,
    card_events: list[dict] | None = None,
    n: int = WORST_N,
    window_days: int = WORST_WINDOW_DAYS,
) -> list[dict]:
    """The n worst daily moves in the last ``window_days``; each has an event or 'reason not found'."""
    moves = daily_moves(price)
    if not moves:
        return []
    cut = price.rows[-1][0] - dt.timedelta(days=window_days)
    window = sorted((m for m in moves if m[0] >= cut), key=lambda m: (m[1], m[0]))[:n]
    rows = []
    for day, move in window:
        found = _event_for(day, card_events or [], price)
        rows.append(
            {
                "date": day.isoformat(),
                "move_pct": round(move, 1),
                "event": found["event"] if found else REASON_NOT_FOUND,
                "source": found["source"] if found else None,
                "status": "event" if found else REASON_NOT_FOUND,
            }
        )
    return rows


def range_52w(price: PriceData) -> dict:
    """Raw-close 52-week range (the price people quote) plus the last close."""
    last_date, last_close = price.rows[-1][0], price.rows[-1][1]
    window = [r for r in price.rows if (last_date - r[0]).days <= RANGE_WINDOW_DAYS]
    high = max(window, key=lambda r: r[1])
    low = min(window, key=lambda r: r[1])
    return {
        "last_close": round(last_close, 4),
        "price_date": last_date.isoformat(),
        "hi52": round(high[1], 4),
        "hi52_date": high[0].isoformat(),
        "lo52": round(low[1], 4),
        "lo52_date": low[0].isoformat(),
        "pct_below_hi52": round((last_close / high[1] - 1.0) * 100.0, 1),
    }


def dividend_events_since(price: PriceData, since: dt.date) -> list[tuple[dt.date, float, float]]:
    """(date, amount, previous amount) for dividends after ``since`` that differ from the one before."""
    out = []
    for i, (when, amount) in enumerate(price.dividends):
        if when <= since or i == 0:
            continue
        previous = price.dividends[i - 1][1]
        if previous and abs(amount / previous - 1.0) * 100.0 >= DIVIDEND_CHANGE_PCT:
            out.append((when, amount, previous))
    return out


# ------------------------------------------------------------ share count


def share_history(facts: dict) -> tuple[str | None, list[dict]]:
    """One observation per period end, latest filing wins; first tag with two or more points."""
    for key in SHARE_HISTORY_TAGS:
        units = facts.get(key)
        if not units:
            continue
        by_end: dict[str, dict] = {}
        for entries in units.values():
            for entry in entries:
                end, value = entry.get("end"), entry.get("val")
                if not end or not value or value <= 0:
                    continue
                current = by_end.get(end)
                rank = (entry.get("filed") or "", value)
                if current is None or rank > (current.get("filed") or "", current["val"]):
                    by_end[end] = {
                        "end": end,
                        "val": float(value),
                        "filed": entry.get("filed") or "",
                        "form": entry.get("form") or "",
                    }
        series = [by_end[e] for e in sorted(by_end)]
        if len(series) >= 2:
            return key, series
    return None, []


def detect_share_count(
    history: list[dict],
    splits: list[tuple[dt.date, float, float]],
    today: dt.date,
    window_days: int = BREAK_WINDOW_DAYS,
) -> dict:
    """Share-count breaks and 5%+ changes from XBRL history, corroborated by Yahoo splits.

    ``status`` is "checked" when the XBRL history has two or more points and
    "unverified" otherwise; a Yahoo split alone can still set ``break``.
    """
    cut = today - dt.timedelta(days=window_days)
    events: list[dict] = []
    for previous, current in zip(history, history[1:]):
        if ISO(current["end"]) < cut:
            continue
        ratio = current["val"] / previous["val"]
        pct = (ratio - 1.0) * 100.0
        if abs(pct) < SHARE_CHANGE_PCT:
            continue
        is_break = ratio < BREAK_RATIO_LOW or ratio > 1.0 / BREAK_RATIO_LOW
        events.append(
            {
                "kind": "break" if is_break else "change",
                "source": "xbrl",
                "from_end": previous["end"],
                "to_end": current["end"],
                "ratio": round(ratio, 4),
                "pct": round(pct, 1),
                "filed": current["filed"],
            }
        )
    for when, numerator, denominator in splits:
        if when < cut or not denominator:
            continue
        ratio = numerator / denominator
        if ratio < BREAK_RATIO_LOW or ratio > 1.0 / BREAK_RATIO_LOW:
            events.append(
                {
                    "kind": "break",
                    "source": "yahoo split",
                    "from_end": None,
                    "to_end": when.isoformat(),
                    "ratio": round(ratio, 4),
                    "pct": round((ratio - 1.0) * 100.0, 1),
                    "filed": "",
                }
            )
    return {
        "status": "checked" if len(history) >= 2 else "unverified",
        "n_obs": len(history),
        "break": any(e["kind"] == "break" for e in events),
        "events": events,
    }


# ------------------------------------------------------------ fundamentals


def _entries(facts: dict, tag: str):
    for unit, entries in (facts.get(tag) or {}).items():
        for entry in entries:
            yield unit, entry


def latest_filing(facts: dict) -> dict | None:
    """Most recent filing seen anywhere in the facts: ``{filed, form, end}``."""
    best = None
    for tag in facts:
        for _unit, entry in _entries(facts, tag):
            filed = entry.get("filed")
            if filed and (best is None or filed > best["filed"]):
                best = {"filed": filed, "form": entry.get("form") or "", "end": entry.get("end") or ""}
    return best


def debt_check(facts: dict) -> dict:
    """Is there any debt tag at all? Absence is 'not found', never zero."""
    found = []
    for tag in DEBT_TAGS:
        points = [(entry.get("end") or "", entry.get("val")) for _u, entry in _entries(facts, tag) if entry.get("val") is not None]
        if points:
            end, value = max(points)
            found.append({"tag": tag, "end": end, "val": value})
    if not found:
        return {"status": "not found", "debt_total": None, "tags": []}
    return {"status": "found", "debt_total": None, "tags": found}


def latest_annual(facts: dict, tags: tuple[str, ...], end: str | None = None) -> dict | None:
    """Latest ~12-month duration fact from an annual filing, first tag that has one."""
    for tag in tags:
        best = None
        for unit, entry in _entries(facts, tag):
            start, finish = entry.get("start"), entry.get("end")
            if not start or not finish or entry.get("val") is None:
                continue
            if end is not None and finish != end:
                continue
            if not 340 <= (ISO(finish) - ISO(start)).days <= 390:
                continue
            if entry.get("form") and entry["form"] not in ANNUAL_FORMS and entry.get("fp") != "FY":
                continue
            rank = (finish, entry.get("filed") or "")
            if best is None or rank > best[0]:
                best = (rank, {"tag": tag, "unit": unit, "val": float(entry["val"]), "end": finish})
        if best:
            return best[1]
    return None


def dividend_cover(facts: dict, price: PriceData | None, today: dt.date, *, blank: bool = False) -> dict:
    """FCF ÷ cash dividends paid for the latest fiscal year, labelled reported or estimate.

    ``reported`` uses a cash-dividends-paid tag. With no such tag but a
    dividend per share and diluted shares, the cover is ``estimate``. With no
    dividend at all it is ``not applicable``. ``blank`` (a share-count break)
    withholds the number but keeps the label and the reason.
    """
    recent = [d for d, _a in (price.dividends if price else []) if (today - d).days <= 400]
    paid = latest_annual(facts, DIVIDEND_PAID_TAGS)
    dps_any = any(True for tag in DPS_TAGS for _ in _entries(facts, tag))
    if not paid and not dps_any and not recent:
        return {"basis": "not applicable", "cover_x": None, "period_end": None, "note": "no dividend found"}
    ocf = latest_annual(facts, OCF_TAGS)
    capex = latest_annual(facts, CAPEX_TAGS, end=ocf["end"]) if ocf else None
    base = {"basis": "reported" if paid else "estimate", "cover_x": None, "period_end": ocf["end"] if ocf else None}
    if not ocf or not capex:
        return {**base, "basis": "not found", "note": "free cash flow inputs not found in the feed"}
    fcf = ocf["val"] - abs(capex["val"])
    if paid:
        dividends_paid = abs(paid["val"])
        note = f"{paid['tag'].split(':')[1]}, FY ending {ocf['end']}"
    else:
        dps = latest_annual(facts, DPS_TAGS, end=ocf["end"])
        shares = latest_annual(facts, DILUTED_SHARES_TAGS, end=ocf["end"])
        if not dps or not shares:
            return {**base, "basis": "not found", "note": "no cash-dividend tag and no per-share inputs"}
        dividends_paid = dps["val"] * shares["val"]
        note = "estimate: dividend per share x diluted shares, no cash-dividend tag"
    if blank:
        return {**base, "note": note, "blanked_reason": "SHARE_COUNT_BREAK"}
    if dividends_paid <= 0:
        return {**base, "note": note + "; dividends paid is zero"}
    return {**base, "cover_x": round(fcf / dividends_paid, 2), "note": note}
