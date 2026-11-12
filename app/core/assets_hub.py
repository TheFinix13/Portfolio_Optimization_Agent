"""Aggregations behind the private assets hub views.

Every figure here is derived from the dataset files by code. Nothing is
retyped from a report, and nothing is persisted.
"""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass

from app.core.instrument_class import (
    class_rank,
    instrument_class,
    short_label,
)
from app.core.private_loader import (
    FUNDING_TYPES,
    GROSS_DIVIDEND_TYPES,
    WITHHOLDING_TYPES,
    Dataset,
    first_buy_dates,
    months_between,
    statement_first_seen,
)
from app.core.themes import theme_for, theme_label

#: Where a position's entry date came from. The UI prints these words.
ENTRY_SOURCES = {
    "buy_ticket": "buy ticket",
    "statement_first_seen": "statement first-seen",
    "unknown": "not recorded",
}

BROKER_LABELS = {"alder": "Alder", "cedar": "Cedar"}


def broker_label(broker: str) -> str:
    return BROKER_LABELS.get(broker.lower(), broker.title())

#: Honest framing the UI must carry. Referenced by the templates and the
#: tests so the wording cannot drift.
FRAMING = {
    "contributions": (
        "Contribution history is what happened: one-off buys of about one "
        "hundred dollars per asset, spread across months. This is not a "
        "monthly plan and no asset was bought every month."
    ),
    "estimates": (
        "Rows marked estimated have units derived from purchase quantities, a "
        "dividend band, or a split adjustment. Units from a broker statement "
        "or a broker order email are exact."
    ),
    "corporate_actions": (
        "Units and cost are left as the brokers report them. Price paths use "
        "split- and dividend-adjusted closes from Yahoo Finance, so the QGWX "
        "ten-for-one and QTRX splits do not show as drops."
    ),
    "alder_dates": (
        "An entry date is the first buy ticket where one exists. Otherwise it "
        "is the first monthly statement that lists the symbol, which is the "
        "latest date it could have been bought; the real buy is earlier."
    ),
    "paths": (
        "Each path starts at the position's entry date and is indexed to 100 "
        "there. A path that starts at a statement first-seen date misses the "
        "move between the real buy and that statement, so it will not match "
        "the gain column."
    ),
    "book_backcast": (
        "Daily figures hold today's weights fixed and rebalance them each day "
        "on closes. They describe the current book mix, not the history of "
        "trades or of units held through time."
    ),
    "drawdown": (
        "The Alder line is month-end account value against its running peak, "
        "after funding journals (JNLC) and stated deposits or withdrawals are "
        "removed from each month. That is a performance drawdown, not a cash "
        "balance path."
    ),
    "timeline_value": (
        "Cumulative cost comes from recorded buys. The only historical value "
        "points available are Alder month-ends; Cedar has no month-end "
        "history, so its value appears once, at the current snapshot."
    ),
    "withholding": (
        "Alder dividends are taxed at the thirty percent United States "
        "non-resident rate, shown as withheld. Cedar figures come from the "
        "app feed with no withholding line, so they are shown as reported."
    ),
    "risk": (
        "Lines from the decision log. The paper agent reads them to write "
        "proposals in Decisions; nothing here places an order. The AI-capex "
        "share counts tickers only, because fund look-through is pending."
    ),
    "footer": "Analysis, not advice. No figure here is a buy or sell signal.",
}

#: Placeholder cap lines from the decision log. Not enforced.
RISK_REFERENCE_LINES: tuple[dict, ...] = (
    {
        "label": "Single position",
        "line_pct": 6.0,
        "note": "Alert above six percent of the book.",
    },
    {
        "label": "AI-capex bucket (amber)",
        "line_pct": 30.0,
        "note": "Look-through share, amber line. Ticker proxy shown.",
    },
    {
        "label": "AI-capex bucket (red)",
        "line_pct": 40.0,
        "note": "Look-through share, red line. Ticker proxy shown.",
    },
    {
        "label": "Cash floor",
        "line_pct": 5.0,
        "note": (
            "Written minimum held in cash. Uses the latest recorded cash for "
            "each broker when present; otherwise the Alder statement sweep."
        ),
    },
)

RISK_HARD_RULES: tuple[str, ...] = (
    "No leverage",
    "No shorting",
    "No options",
)

AI_CAPEX_THEME = "AI_CAPEX"


def _pct(part: float, whole: float) -> float:
    return (part / whole * 100.0) if whole else 0.0


def _round(value: float, digits: int = 2) -> float:
    return round(value + 0.0, digits)


@dataclass(frozen=True)
class DividendEvent:
    date: str
    amount_usd: float
    per_share_usd: float | None
    kind: str


def _dividends_by_asset(dataset: Dataset) -> dict[tuple[str, str], list[DividendEvent]]:
    out: dict[tuple[str, str], list[DividendEvent]] = defaultdict(list)
    for tx in dataset.transactions:
        if not tx.symbol:
            continue
        if tx.type in GROSS_DIVIDEND_TYPES:
            kind = "gross"
        elif tx.type in WITHHOLDING_TYPES:
            kind = "withheld"
        else:
            continue
        out[(tx.broker, tx.symbol)].append(
            DividendEvent(
                date=tx.date,
                amount_usd=tx.amount_usd,
                per_share_usd=tx.per_share_usd,
                kind=kind,
            )
        )
    for events in out.values():
        events.sort(key=lambda e: e.date)
    return out


def build_meta(dataset: Dataset) -> dict:
    estimated = [h for h in dataset.holdings if h.units_estimated]
    return {
        "as_of": dataset.as_of,
        "synthetic": dataset.synthetic,
        "source_label": "synthetic sample" if dataset.synthetic else "private dataset",
        "source_dir_name": dataset.source_dir.name,
        "missing_files": dataset.missing_files,
        "position_count": len(dataset.holdings),
        "estimated_count": len(estimated),
        "estimated_symbols": sorted({h.symbol for h in estimated}),
        "brokers": dataset.brokers,
        "data_quality_items": dataset.data_quality_items,
        "framing": FRAMING,
    }


def build_overview(dataset: Dataset) -> dict:
    total_cost = sum(h.cost_basis_usd for h in dataset.holdings)
    total_value = sum(h.value_usd for h in dataset.holdings)

    by_broker: dict[str, dict] = {}
    for holding in dataset.holdings:
        row = by_broker.setdefault(
            holding.broker,
            {"broker": holding.broker, "cost_usd": 0.0, "value_usd": 0.0, "positions": 0},
        )
        row["cost_usd"] += holding.cost_basis_usd
        row["value_usd"] += holding.value_usd
        row["positions"] += 1

    by_class: dict[str, dict] = {}
    for holding in dataset.holdings:
        label = instrument_class(holding.symbol)
        row = by_class.setdefault(
            label,
            {
                "class": label,
                "short": short_label(label),
                "cost_usd": 0.0,
                "value_usd": 0.0,
                "positions": 0,
                "symbols": [],
            },
        )
        row["cost_usd"] += holding.cost_basis_usd
        row["value_usd"] += holding.value_usd
        row["positions"] += 1
        row["symbols"].append(holding.symbol)

    def _finish(rows: list[dict]) -> list[dict]:
        for row in rows:
            row["gain_usd"] = _round(row["value_usd"] - row["cost_usd"])
            row["gain_pct"] = _round(_pct(row["gain_usd"], row["cost_usd"]))
            row["share_pct"] = _round(_pct(row["value_usd"], total_value))
            row["cost_usd"] = _round(row["cost_usd"])
            row["value_usd"] = _round(row["value_usd"])
        return sorted(rows, key=lambda r: r["value_usd"], reverse=True)

    return {
        "totals": {
            "cost_usd": _round(total_cost),
            "value_usd": _round(total_value),
            "gain_usd": _round(total_value - total_cost),
            "gain_pct": _round(_pct(total_value - total_cost, total_cost)),
            "positions": len(dataset.holdings),
        },
        "by_broker": [
            {**row, "label": broker_label(row["broker"])}
            for row in _finish(list(by_broker.values()))
        ],
        "by_class": sorted(
            _finish(list(by_class.values())), key=lambda r: class_rank(r["class"])
        ),
        "alder_drawdown": build_drawdown(dataset),
    }


def _theme_shares(dataset: Dataset) -> list[dict]:
    total_value = sum(h.value_usd for h in dataset.holdings)
    rows: dict[str, dict] = {}
    for holding in dataset.holdings:
        theme = theme_for(holding.symbol)
        row = rows.setdefault(
            theme,
            {"theme": theme, "label": theme_label(theme), "value_usd": 0.0, "positions": 0},
        )
        row["value_usd"] += holding.value_usd
        row["positions"] += 1
    out = []
    for row in rows.values():
        row["share_pct"] = _round(_pct(row["value_usd"], total_value))
        row["value_usd"] = _round(row["value_usd"])
        out.append(row)
    return sorted(out, key=lambda r: r["value_usd"], reverse=True)


def resolve_entry(
    broker: str,
    symbol: str,
    buy_dates: dict[tuple[str, str], str],
    first_seen: dict[str, str],
) -> dict:
    """Entry date for a position: buy ticket, else statement first-seen, else none.

    First-seen applies to Alder only, because only Alder has statements.
    """
    ticket = buy_dates.get((broker, symbol))
    if ticket:
        return {"date": ticket, "source": "buy_ticket", "label": ticket}
    seen = first_seen.get(symbol) if broker.lower() == "alder" else None
    if seen:
        return {
            "date": seen,
            "source": "statement_first_seen",
            "label": f"first seen {_month_short(seen)} statement",
        }
    return {"date": "", "source": "unknown", "label": ""}


def _month_short(iso_date: str) -> str:
    names = "Jan Feb Mar Apr May Jun Jul Aug Sep Oct Nov Dec".split()
    if len(iso_date) < 7:
        return iso_date
    return f"{names[int(iso_date[5:7]) - 1]} {iso_date[:4]}"


def build_drawdown(dataset: Dataset) -> list[dict]:
    """Month-end value against the running peak, deposits included."""
    out: list[dict] = []
    peak = 0.0
    for record in dataset.alder_month_ends:
        peak = max(peak, record.ending_value_usd)
        out.append(
            {
                "month": record.month,
                "period_end": record.period_end,
                "value_usd": _round(record.ending_value_usd),
                "peak_usd": _round(peak),
                "drawdown_pct": _round(
                    _pct(record.ending_value_usd - peak, peak) if peak else 0.0
                ),
                "deposits_usd": _round(record.deposits_usd),
            }
        )
    return out


def build_assets(dataset: Dataset) -> dict:
    total_value = sum(h.value_usd for h in dataset.holdings)
    buy_dates = first_buy_dates(dataset.transactions)
    first_seen = statement_first_seen(dataset.alder_month_ends)
    buy_counts: dict[tuple[str, str], int] = defaultdict(int)
    for tx in dataset.transactions:
        if tx.type == "BUY" and tx.symbol:
            buy_counts[(tx.broker, tx.symbol)] += 1
    dividends = _dividends_by_asset(dataset)

    rows: list[dict] = []
    for holding in dataset.holdings:
        key = (holding.broker, holding.symbol)
        events = dividends.get(key, [])
        gross = sum(e.amount_usd for e in events if e.kind == "gross")
        withheld = sum(e.amount_usd for e in events if e.kind == "withheld")
        label = instrument_class(holding.symbol)
        entry = resolve_entry(holding.broker, holding.symbol, buy_dates, first_seen)
        rows.append(
            {
                "broker": holding.broker,
                "broker_label": broker_label(holding.broker),
                "symbol": holding.symbol,
                "instrument_class": label,
                "class_short": short_label(label),
                "units": holding.units,
                "units_estimated": holding.units_estimated,
                "units_source": holding.units_source,
                "cost_usd": _round(holding.cost_basis_usd),
                "value_usd": _round(holding.value_usd),
                "gain_usd": _round(holding.value_usd - holding.cost_basis_usd),
                "gain_pct": _round(
                    _pct(holding.value_usd - holding.cost_basis_usd, holding.cost_basis_usd)
                ),
                "weight_pct": _round(_pct(holding.value_usd, total_value)),
                "entry_date": entry["date"],
                "entry_source": entry["source"],
                "entry_source_label": ENTRY_SOURCES[entry["source"]],
                "entry_label": entry["label"],
                "buy_tickets": buy_counts.get(key, 0),
                "dividends_gross_usd": _round(gross),
                "dividends_withheld_usd": _round(withheld),
                "dividends_net_usd": _round(gross + withheld),
                "dividend_events": [
                    {
                        "date": e.date,
                        "amount_usd": _round(e.amount_usd),
                        "per_share_usd": e.per_share_usd,
                        "kind": e.kind,
                    }
                    for e in events
                ],
                "as_of": holding.as_of,
            }
        )

    rows.sort(key=lambda r: r["value_usd"], reverse=True)
    counts = defaultdict(int)
    for row in rows:
        counts[row["entry_source"]] += 1
    return {
        "rows": rows,
        "entry_counts": {source: counts.get(source, 0) for source in ENTRY_SOURCES},
        "classes": sorted({row["instrument_class"] for row in rows}, key=class_rank),
    }


def _sum_block(rows: list[dict], book_value: float) -> dict:
    cost = sum(r["cost_usd"] for r in rows)
    value = sum(r["value_usd"] for r in rows)
    return {
        "cost_usd": _round(cost),
        "value_usd": _round(value),
        "gain_usd": _round(value - cost),
        "gain_pct": _round(_pct(value - cost, cost)),
        "weight_pct": _round(_pct(value, book_value)),
        "positions": len(rows),
    }


def build_desk(dataset: Dataset, assets: dict | None = None) -> dict:
    """One column per broker, each grouped by instrument class.

    Totals are summed from the rounded row figures the desk prints, so a
    subtotal always equals the sum of the rows above it.
    """
    assets = assets or build_assets(dataset)
    rows = assets["rows"]
    book_value = sum(r["value_usd"] for r in rows)
    columns = []
    order = list(BROKER_LABELS)
    for broker in sorted(
        {r["broker"] for r in rows},
        key=lambda b: (order.index(b) if b in order else len(order), b),
    ):
        broker_rows = [r for r in rows if r["broker"] == broker]
        groups = []
        for label in sorted({r["instrument_class"] for r in broker_rows}, key=class_rank):
            members = sorted(
                (r for r in broker_rows if r["instrument_class"] == label),
                key=lambda r: r["value_usd"],
                reverse=True,
            )
            groups.append(
                {
                    "class": label,
                    "short": short_label(label),
                    "symbols": [r["symbol"] for r in members],
                    "totals": _sum_block(members, book_value),
                }
            )
        columns.append(
            {
                "broker": broker,
                "label": broker_label(broker),
                "totals": _sum_block(broker_rows, book_value),
                "groups": groups,
            }
        )
    return {"columns": columns, "totals": _sum_block(rows, book_value)}


def build_timeline(dataset: Dataset) -> dict:
    buys = [tx for tx in dataset.transactions if tx.type == "BUY"]
    funding = [tx for tx in dataset.transactions if tx.type in FUNDING_TYPES]

    bought_by_month: dict[str, dict[str, float]] = defaultdict(
        lambda: defaultdict(float)
    )
    for tx in buys:
        bought_by_month[tx.month][tx.broker] += abs(tx.amount_usd)
    funded_by_month: dict[str, dict[str, float]] = defaultdict(
        lambda: defaultdict(float)
    )
    for tx in funding:
        funded_by_month[tx.month][tx.broker] += abs(tx.amount_usd)

    month_keys = set(bought_by_month) | set(funded_by_month)
    month_keys |= {c.month for c in dataset.contributions}
    month_keys |= {m.month for m in dataset.alder_month_ends}
    if dataset.as_of:
        # The current snapshot is a value point, so the axis has to reach it.
        month_keys.add(dataset.as_of[:7])
    if not month_keys:
        return {
            "months": [],
            "cumulative_cost": [],
            "contributions": [],
            "value_points": [],
        }

    months = months_between(min(month_keys), max(month_keys))
    value_by_month = {m.month: m.ending_value_usd for m in dataset.alder_month_ends}

    cumulative = 0.0
    cumulative_cost: list[dict] = []
    contributions: list[dict] = []
    for month in months:
        bought = bought_by_month.get(month, {})
        month_total = sum(bought.values())
        cumulative += month_total
        cumulative_cost.append(
            {"month": month, "cumulative_cost_usd": _round(cumulative)}
        )
        contributions.append(
            {
                "month": month,
                "bought_usd": _round(month_total),
                "by_broker": {k: _round(v) for k, v in sorted(bought.items())},
                "funded_usd": _round(sum(funded_by_month.get(month, {}).values())),
            }
        )

    value_points = [
        {
            "month": month,
            "value_usd": _round(value_by_month[month]),
            "series": "alder month-end",
        }
        for month in months
        if month in value_by_month
    ]
    total_value = sum(h.value_usd for h in dataset.holdings)
    if dataset.as_of and total_value:
        value_points.append(
            {
                "month": dataset.as_of[:7],
                "value_usd": _round(total_value),
                "series": "all brokers, current snapshot",
            }
        )

    return {
        "months": months,
        "cumulative_cost": cumulative_cost,
        "contributions": contributions,
        "value_points": value_points,
    }


#: How each withholding line type is described on screen.
WITHHOLDING_LABELS = {"DIVNRA": "US non-resident tax", "DIVFT": "foreign tax"}


def build_income(dataset: Dataset) -> dict:
    by_month: dict[str, dict] = {}
    by_asset: dict[tuple[str, str], dict] = {}
    lines: dict[tuple[str, str], dict[str, dict]] = {}

    for tx in dataset.transactions:
        if tx.type in GROSS_DIVIDEND_TYPES:
            bucket = "gross_usd"
        elif tx.type in WITHHOLDING_TYPES:
            bucket = "withheld_usd"
        else:
            continue

        month_row = by_month.setdefault(
            tx.month,
            {"month": tx.month, "gross_usd": 0.0, "withheld_usd": 0.0, "events": 0},
        )
        month_row[bucket] += tx.amount_usd
        month_row["events"] += 1

        if not tx.symbol:
            continue
        key = (tx.broker, tx.symbol)
        asset_row = by_asset.setdefault(
            key,
            {
                "broker": tx.broker,
                "symbol": tx.symbol,
                "class_short": short_label(instrument_class(tx.symbol)),
                "gross_usd": 0.0,
                "withheld_usd": 0.0,
                "events": 0,
                "last_per_share_usd": None,
            },
        )
        asset_row[bucket] += tx.amount_usd
        asset_row["events"] += 1
        if bucket == "gross_usd" and tx.per_share_usd is not None:
            asset_row["last_per_share_usd"] = tx.per_share_usd
        line = lines.setdefault(key, {}).setdefault(
            tx.date,
            {"date": tx.date, "per_share_usd": None, "gross_usd": 0.0, "withheld_usd": None, "withholding": "", "source": tx.source},
        )
        if bucket == "gross_usd":
            line["gross_usd"] += tx.amount_usd
            if tx.per_share_usd is not None:
                line["per_share_usd"] = tx.per_share_usd
        else:
            line["withheld_usd"] = (line["withheld_usd"] or 0.0) + tx.amount_usd
            line["withholding"] = WITHHOLDING_LABELS.get(tx.type, tx.type)

    def _net(row: dict) -> dict:
        row["net_usd"] = _round(row["gross_usd"] + row["withheld_usd"])
        row["gross_usd"] = _round(row["gross_usd"])
        row["withheld_usd"] = _round(row["withheld_usd"])
        return row

    def _lines(key: tuple[str, str]) -> list[dict]:
        out = []
        for line in sorted(lines.get(key, {}).values(), key=lambda l: l["date"], reverse=True):
            gross = line["gross_usd"]
            withheld = line["withheld_usd"]
            out.append(
                {
                    **line,
                    "gross_usd": _round(gross),
                    "withheld_usd": None if withheld is None else _round(withheld),
                    "net_usd": _round(gross + (withheld or 0.0)),
                    "withheld_rate_pct": (
                        _round(-withheld / gross * 100.0) if withheld is not None and gross else None
                    ),
                }
            )
        return out

    months = [_net(row) for _, row in sorted(by_month.items())]
    assets = sorted(
        (
            {
                **_net(row),
                "lines": _lines(key),
                "has_withholding_line": any(l["withheld_usd"] is not None for l in _lines(key)),
            }
            for key, row in by_asset.items()
        ),
        key=lambda r: r["gross_usd"],
        reverse=True,
    )
    unattributed = sum(
        tx.amount_usd
        for tx in dataset.transactions
        if tx.type in (GROSS_DIVIDEND_TYPES | WITHHOLDING_TYPES) and not tx.symbol
    )

    return {
        "by_month": months,
        "by_asset": assets,
        "totals": {
            "gross_usd": _round(sum(r["gross_usd"] for r in months)),
            "withheld_usd": _round(sum(r["withheld_usd"] for r in months)),
            "net_usd": _round(sum(r["net_usd"] for r in months)),
            "events": sum(r["events"] for r in months),
        },
        "unattributed_usd": _round(unattributed),
        "positions_without_dividend": sum(
            1 for h in dataset.holdings if (h.broker, h.symbol) not in by_asset
        ),
    }


def build_risk(dataset: Dataset) -> dict:
    overview = build_overview(dataset)
    total_value = overview["totals"]["value_usd"]
    theme_rows = _theme_shares(dataset)
    cash = cash_position(dataset)
    ai_share = next(
        (r["share_pct"] for r in theme_rows if r["theme"] == AI_CAPEX_THEME), 0.0
    )
    largest = max(
        (
            {"symbol": h.symbol, "broker": h.broker, "share_pct": _pct(h.value_usd, total_value)}
            for h in dataset.holdings
        ),
        key=lambda r: r["share_pct"],
        default={"symbol": "", "broker": "", "share_pct": 0.0},
    )
    largest["share_pct"] = _round(largest["share_pct"])

    lines = []
    for line in RISK_REFERENCE_LINES:
        observed = None
        if line["label"] == "Single position":
            observed = largest["share_pct"]
        elif line["label"].startswith("AI-capex"):
            observed = ai_share
        elif line["label"] == "Cash floor":
            observed = cash["share_pct"]
        lines.append(
            {
                **line,
                "observed_pct": observed,
                "breached": (
                    None
                    if observed is None
                    else (
                        observed < line["line_pct"]
                        if line["label"] == "Cash floor"
                        else observed > line["line_pct"]
                    )
                ),
                "enforced": False,
            }
        )

    return {
        "class_shares": [
            {
                "class": row["class"],
                "short": row["short"],
                "share_pct": row["share_pct"],
                "value_usd": row["value_usd"],
                "positions": row["positions"],
            }
            for row in overview["by_class"]
        ],
        "cash": cash,
        "theme_shares": [
            {
                "theme": row["theme"],
                "label": row["label"],
                "share_pct": row["share_pct"],
                "value_usd": row["value_usd"],
                "positions": row["positions"],
            }
            for row in theme_rows
        ],
        "reference_lines": lines,
        "hard_rules": list(RISK_HARD_RULES),
        "largest_position": largest,
        "note": FRAMING["risk"],
    }


def cash_position(dataset: Dataset) -> dict:
    """Recorded cash across brokers when a snapshot exists; else Alder sweep.

    Optional private file ``cash_snapshot.csv`` (broker, cash_usd, as_of,
    label) is preferred so Cedar withdrawable cash can sit beside the
    Alder available balance. Without that file, only the latest Alder
    statement cash sweep is available.
    """
    invested = sum(h.value_usd for h in dataset.holdings)
    snapshot = getattr(dataset, "cash_snapshots", None) or []
    if snapshot:
        cash = sum(row.cash_usd for row in snapshot)
        as_of = max((row.as_of for row in snapshot if row.as_of), default="")
        parts = [
            f"{broker_label(row.broker)} {row.label or 'cash'} as of {row.as_of}"
            for row in snapshot
        ]
        return {
            "cash_usd": _round(cash),
            "share_pct": _round(_pct(cash, invested + cash)),
            "as_of": as_of,
            "scope": "; ".join(parts) if parts else "recorded cash",
            "by_broker": [
                {
                    "broker": row.broker,
                    "cash_usd": _round(row.cash_usd),
                    "as_of": row.as_of,
                    "label": row.label,
                }
                for row in snapshot
            ],
        }
    latest = dataset.alder_month_ends[-1] if dataset.alder_month_ends else None
    if latest is None:
        return {
            "cash_usd": None,
            "share_pct": None,
            "as_of": "",
            "scope": "none recorded",
            "by_broker": [],
        }
    cash = latest.cash_usd
    return {
        "cash_usd": _round(cash),
        "share_pct": _round(_pct(cash, invested + cash)),
        "as_of": latest.period_end,
        "scope": f"Alder sweep as of {latest.period_end}",
        "by_broker": [
            {
                "broker": "alder",
                "cash_usd": _round(cash),
                "as_of": latest.period_end,
                "label": "statement sweep",
            }
        ],
    }


def build_hub_payload(dataset: Dataset) -> dict:
    assets = build_assets(dataset)
    return {
        "meta": build_meta(dataset),
        "overview": build_overview(dataset),
        "desk": build_desk(dataset, assets),
        "assets": assets,
        "timeline": build_timeline(dataset),
        "income": build_income(dataset),
        "risk": build_risk(dataset),
    }
