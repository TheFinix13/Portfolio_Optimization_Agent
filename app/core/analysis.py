"""Manager analysis: concentration, risk and behaviour, all computed here.

Two layers. ``build_basic`` needs only the dataset files and is cheap, so the
desk can show its finding line at once. ``build_analysis`` adds the figures
that need daily closes (book back-cast, correlation), which may fetch prices
in real mode. Nothing here is advice; the behavioural notes describe the book.
"""

from __future__ import annotations

import math
from datetime import date

from app.core.assets_hub import (
    FRAMING,
    broker_label,
    build_assets,
    cash_position,
)
from app.core.instrument_class import is_single_name, short_label
from app.core.price_history import PriceSeries, get_histories, weekly
from app.core.private_loader import FUNDING_TYPES, Dataset
from app.core.themes import theme_for

CASH_FLOOR_PCT = 5.0
TRADING_DAYS = 252
#: Share of book weight that must have a close on a day for it to count.
BACKCAST_COVERAGE = 0.6
CORR_NAMES = 10
#: Theme used for the correlation cluster mean next to the overall mean.
AI_CORR_THEME = "AI_CAPEX"
SPLIT_NOTES = {
    "QGWX": "QGWX split; Yahoo adjusts earlier closes, so the path has no drop.",
    "QTRX": "QTRX split; Yahoo adjusts earlier closes, so the path has no drop.",
}


def _round(value: float | None, digits: int = 2) -> float | None:
    return None if value is None else round(value + 0.0, digits)


def _mean(values: list[float]) -> float:
    return sum(values) / len(values) if values else 0.0


def _stdev(values: list[float]) -> float | None:
    if len(values) < 2:
        return None
    mu = _mean(values)
    return math.sqrt(sum((v - mu) ** 2 for v in values) / (len(values) - 1))


def pearson(xs: list[float], ys: list[float]) -> float | None:
    if len(xs) != len(ys) or len(xs) < 3:
        return None
    mx, my = _mean(xs), _mean(ys)
    sx = math.sqrt(sum((x - mx) ** 2 for x in xs))
    sy = math.sqrt(sum((y - my) ** 2 for y in ys))
    if not sx or not sy:
        return None
    return sum((x - mx) * (y - my) for x, y in zip(xs, ys)) / (sx * sy)


def max_drawdown(index: list[float]) -> float | None:
    """Largest peak-to-trough fall, as a negative percentage."""
    if len(index) < 2:
        return None
    peak, worst = index[0], 0.0
    for value in index:
        peak = max(peak, value)
        if peak:
            worst = min(worst, value / peak - 1.0)
    return worst * 100.0


def concentration(rows: list[dict]) -> dict:
    total = sum(r["value_usd"] for r in rows)
    weights = [r["value_usd"] / total for r in rows] if total else []
    hhi = sum(w * w for w in weights)

    def shares(key: str, label) -> list[dict]:
        groups: dict[str, float] = {}
        for r in rows:
            groups[r[key]] = groups.get(r[key], 0.0) + r["value_usd"]
        return sorted(
            (
                {"key": k, "label": label(k), "share_pct": _round(v / total * 100 if total else 0.0)}
                for k, v in groups.items()
            ),
            key=lambda g: g["share_pct"],
            reverse=True,
        )

    winners = sorted((r for r in rows if r["gain_usd"] > 0), key=lambda r: r["gain_usd"], reverse=True)
    winners_gain = sum(r["gain_usd"] for r in winners)
    top3 = winners[:3]
    below = [r for r in rows if r["gain_usd"] < 0]
    losers = sorted(below, key=lambda r: r["gain_usd"])[:5]
    by_weight = sorted(rows, key=lambda r: r["value_usd"], reverse=True)
    return {
        "hhi": _round(hhi, 4),
        "effective_n": _round(1 / hhi, 1) if hhi else None,
        "positions": len(rows),
        "top_weight": [
            {"symbol": r["symbol"], "broker": r["broker"], "weight_pct": r["weight_pct"]}
            for r in by_weight[:5]
        ],
        "broker_shares": shares("broker", broker_label),
        "class_shares": shares("instrument_class", short_label),
        "top3_gain": {
            "symbols": [r["symbol"] for r in top3],
            "gain_usd": _round(sum(r["gain_usd"] for r in top3)),
            "winners_gain_usd": _round(winners_gain),
            "share_pct": _round(sum(r["gain_usd"] for r in top3) / winners_gain * 100)
            if winners_gain
            else None,
            "net_gain_usd": _round(sum(r["gain_usd"] for r in rows)),
            "net_share_pct": (
                _round(
                    sum(r["gain_usd"] for r in top3)
                    / sum(r["gain_usd"] for r in rows)
                    * 100
                )
                if sum(r["gain_usd"] for r in rows)
                else None
            ),
        },
        "below_cost": {
            "count": len(below),
            "share_pct": _round(len(below) / len(rows) * 100) if rows else None,
        },
        "losers": [
            {
                "symbol": r["symbol"],
                "broker": r["broker"],
                "gain_usd": r["gain_usd"],
                "gain_pct": r["gain_pct"],
                "value_usd": r["value_usd"],
            }
            for r in losers
        ],
    }


def _alder_funding_by_month(dataset: Dataset) -> dict[str, float]:
    """Alder JNLC / DEPOSIT amounts from the transaction ledger, by month."""
    out: dict[str, float] = {}
    for tx in dataset.transactions:
        if tx.broker.lower() != "alder" or tx.type not in FUNDING_TYPES:
            continue
        month = tx.date[:7]
        out[month] = out.get(month, 0.0) + tx.amount_usd
    return out


def statement_risk(dataset: Dataset) -> dict:
    """Monthly Alder returns, net of funding journals and stated flows.

    Each statement is used on its own: (ending - beginning - flow) /
    beginning, where flow is stated deposits minus withdrawals plus Alder
    JNLC/DEPOSIT amounts from the transaction ledger for that month. The
    statement deposit fields are often zero while funding arrives as JNLC.
    A missing month is skipped, not interpolated.
    """
    funding = _alder_funding_by_month(dataset)
    points = []
    for record in dataset.alder_month_ends:
        if record.beginning_value_usd <= 0:
            continue
        flow = (
            record.deposits_usd
            - record.withdrawals_usd
            + funding.get(record.month, 0.0)
        )
        ret = (
            record.ending_value_usd - record.beginning_value_usd - flow
        ) / record.beginning_value_usd
        points.append(
            {
                "month": record.month,
                "return_pct": _round(ret * 100),
                "funding_usd": _round(flow),
            }
        )
    rets = [p["return_pct"] / 100 for p in points]
    index = [100.0]
    for r in rets:
        index.append(index[-1] * (1 + r))
    sd = _stdev(rets)
    return {
        "months": points,
        "n": len(points),
        "vol_annual_pct": _round(sd * math.sqrt(12) * 100) if sd is not None else None,
        "max_drawdown_pct": _round(max_drawdown(index)),
        "method": "net of funding journals",
    }


def entry_requests(rows: list[dict]) -> tuple[dict[str, str], dict[str, float]]:
    requests, targets = {}, {}
    for r in rows:
        if r["entry_date"]:
            requests[r["symbol"]] = min(requests.get(r["symbol"], r["entry_date"]), r["entry_date"])
            if r["cost_usd"]:
                targets[r["symbol"]] = r["value_usd"] / r["cost_usd"]
    return requests, targets


def histories_for(dataset: Dataset, rows: list[dict], fetcher=None) -> dict[str, PriceSeries]:
    requests, targets = entry_requests(rows)
    if not requests:
        return {}
    return get_histories(
        requests,
        synthetic=dataset.synthetic,
        source_dir=dataset.source_dir,
        end_iso=dataset.as_of if dataset.synthetic and dataset.as_of else date.today().isoformat(),
        targets=targets,
        fetcher=fetcher,
    )


def book_daily_returns(rows: list[dict], histories: dict[str, PriceSeries]) -> tuple[list[str], list[float], set[str]]:
    """Daily returns of today's book, weights fixed at today's values.

    Returns the days used, the returns on those days, and the symbols with
    closes. A day counts only when enough of the book's weight has a close.
    """
    weights = {r["symbol"]: r["value_usd"] for r in rows if histories.get(r["symbol"]) and histories[r["symbol"]].dates}
    total = sum(weights.values())
    if not total:
        return [], [], set()
    weights = {k: v / total for k, v in weights.items()}
    returns = {s: histories[s].returns() for s in weights}
    days = sorted({d for series in returns.values() for d in series})
    daily, used_days = [], []
    for day in days:
        live = {s: returns[s][day] for s in weights if day in returns[s]}
        cover = sum(weights[s] for s in live)
        if cover < BACKCAST_COVERAGE:
            continue
        daily.append(sum(weights[s] * r for s, r in live.items()) / cover)
        used_days.append(day)
    return used_days, daily, set(weights)


def book_index(rows: list[dict], histories: dict[str, PriceSeries]) -> list[tuple[str, float]]:
    """The marked book as (date, index) points, 100 on the day before the first return."""
    used_days, daily, _ = book_daily_returns(rows, histories)
    if len(daily) < 5:
        return []
    index = [100.0]
    for r in daily:
        index.append(index[-1] * (1 + r))
    return list(zip([used_days[0]] + used_days, index))


def book_backcast(rows: list[dict], histories: dict[str, PriceSeries]) -> dict:
    """Today's book replayed on daily closes, weights fixed at today's values."""
    empty = {"n_days": 0, "vol_annual_pct": None, "max_drawdown_pct": None, "start": "", "end": "", "coverage_pct": None, "index": []}
    used_days, daily, symbols = book_daily_returns(rows, histories)
    if len(daily) < 5:
        return empty
    index = [100.0]
    for r in daily:
        index.append(index[-1] * (1 + r))
    sd = _stdev(daily)
    covered = sum(r["value_usd"] for r in rows if r["symbol"] in symbols)
    book = sum(r["value_usd"] for r in rows)
    return {
        "n_days": len(daily),
        "vol_annual_pct": _round(sd * math.sqrt(TRADING_DAYS) * 100) if sd is not None else None,
        "max_drawdown_pct": _round(max_drawdown(index)),
        "start": used_days[0],
        "end": used_days[-1],
        "coverage_pct": _round(covered / book * 100) if book else None,
        "index": [
            {"date": d, "value": _round(v)}
            for d, v in zip([used_days[0]] + used_days, index)
        ][::5] + [{"date": used_days[-1], "value": _round(index[-1])}],
    }


def correlation(rows: list[dict], histories: dict[str, PriceSeries], names: int = CORR_NAMES) -> dict:
    """Pairwise daily-return correlation of the largest single names."""
    picks = [
        r["symbol"]
        for r in sorted(rows, key=lambda r: r["value_usd"], reverse=True)
        if is_single_name(r["symbol"]) and histories.get(r["symbol"]) and len(histories[r["symbol"]].dates) > 20
    ][:names]
    returns = {s: histories[s].returns() for s in picks}
    common = sorted(set.intersection(*(set(r) for r in returns.values()))) if returns else []
    common = common[-TRADING_DAYS:]
    empty = {
        "symbols": picks,
        "matrix": [],
        "n_days": len(common),
        "start": "",
        "end": "",
        "mean_pair": None,
        "cluster_theme": AI_CORR_THEME,
        "cluster_symbols": [],
        "cluster_mean_pair": None,
    }
    if len(picks) < 2 or len(common) < 20:
        return empty
    series = {s: [returns[s][d] for d in common] for s in picks}
    matrix = [[_round(1.0 if a == b else pearson(series[a], series[b]), 2) for b in picks] for a in picks]
    pairs = [matrix[i][j] for i in range(len(picks)) for j in range(i + 1, len(picks)) if matrix[i][j] is not None]
    cluster = [s for s in picks if theme_for(s) == AI_CORR_THEME]
    cluster_pairs = [
        matrix[picks.index(a)][picks.index(b)]
        for i, a in enumerate(cluster)
        for b in cluster[i + 1 :]
        if matrix[picks.index(a)][picks.index(b)] is not None
    ]
    return {
        "symbols": picks,
        "matrix": matrix,
        "n_days": len(common),
        "start": common[0],
        "end": common[-1],
        "mean_pair": _round(_mean(pairs), 2) if pairs else None,
        "cluster_theme": AI_CORR_THEME,
        "cluster_symbols": cluster,
        "cluster_mean_pair": _round(_mean(cluster_pairs), 2) if cluster_pairs else None,
    }


def _months_between(a: str, b: str) -> int:
    return (int(b[:4]) - int(a[:4])) * 12 + int(b[5:7]) - int(a[5:7])


def _month_label(iso: str) -> str:
    names = "Jan Feb Mar Apr May Jun Jul Aug Sep Oct Nov Dec".split()
    return f"{names[int(iso[5:7]) - 1]} {iso[:4]}" if len(iso) >= 7 else iso


def _money(value: float) -> str:
    return f"${value:,.2f}"


def behaviour(dataset: Dataset, rows: list[dict], conc: dict) -> list[dict]:
    """Four plain notes about how the book was built. Analysis, not advice."""
    notes: list[dict] = []
    as_of = dataset.as_of or date.today().isoformat()

    tickets = [tx for tx in dataset.transactions if tx.type == "BUY" and tx.symbol]
    # Distinct buy dates per name; same-day whole+fractional tickets count as one buy.
    buy_dates: dict[tuple[str, str], set[str]] = {}
    for tx in tickets:
        key = (tx.broker, tx.symbol)
        buy_dates.setdefault(key, set()).add(tx.date)
    sizes = sorted(abs(tx.amount_usd) for tx in tickets)
    median = sizes[len(sizes) // 2] if sizes else None
    single = sum(1 for dates in buy_dates.values() if len(dates) == 1)
    notes.append(
        {
            "id": "basket",
            "title": "One-off basket",
            "figure": f"{single} of {len(buy_dates)}" if buy_dates else "—",
            "figure_label": "names bought on one date",
            "sentence": (
                f"{single} of the {len(buy_dates)} names with a buy ticket were bought on a single date "
                f"and not added to later, with a median ticket of {_money(median)}."
                if buy_dates and median is not None
                else "No buy tickets are recorded, so the buying pattern cannot be read."
            ),
            "status": "note",
        }
    )

    last_buys: dict[str, str] = {}
    for tx in tickets:
        last_buys[tx.broker] = max(last_buys.get(tx.broker, ""), tx.date)
    stalest = "alder" if "alder" in last_buys else (min(last_buys, key=last_buys.get) if last_buys else "")
    if stalest:
        last = last_buys[stalest]
        gap = _months_between(last, as_of)
        notes.append(
            {
                "id": "no_recent_buy",
                "title": f"No {broker_label(stalest)} buy since {_month_label(last)}",
                "figure": f"{gap}",
                "figure_label": "months without a buy",
                "sentence": (
                    f"The last {broker_label(stalest)} buy ticket is dated {last}, {gap} months before the "
                    f"{as_of} snapshot, so every weight there has moved on price alone since."
                ),
                # For a passive book, not buying is a fact, not a warning.
                "status": "note",
            }
        )

    top = conc["top3_gain"]
    if top["share_pct"] is not None:
        names = top["symbols"]
        joined = ", ".join(names[:-1]) + f" and {names[-1]}" if len(names) > 1 else names[0]
        net_bit = ""
        if top.get("net_share_pct") is not None and (top.get("net_gain_usd") or 0) > 0:
            net_bit = f" and {top['net_share_pct']:.0f}% of net gain"
        notes.append(
            {
                "id": "gain_concentration",
                "title": "Gains sit in three names",
                "figure": f"{top['share_pct']:.1f}%",
                "figure_label": "of winners' gain",
                "sentence": (
                    f"{joined} carry {top['share_pct']:.1f}% of winners' gain{net_bit}, so a written "
                    "rule for what would make you trim them (a cap breach or a stated thesis break) "
                    "is worth having before prices move."
                ),
                "status": "warn" if top["share_pct"] >= 50 else "note",
            }
        )

    cash = cash_position(dataset)
    if cash["share_pct"] is not None:
        from app.agent.policy import floor_for  # local: policy has no analysis import

        month_floor = floor_for()
        notes.append(
            {
                "id": "cash_floor",
                "title": f"Cash against the {month_floor:.1f}% floor this month",
                "figure": f"{cash['share_pct']:.1f}%",
                "figure_label": "recorded cash",
                "sentence": (
                    f"Recorded cash is {cash['share_pct']:.1f}% of the book against the "
                    f"{month_floor:.1f}% floor for this month, rising to {CASH_FLOOR_PCT:.0f}% "
                    f"({cash['scope']})."
                ),
                "status": "breach" if cash["share_pct"] < month_floor else "note",
            }
        )
    return notes


def finding(conc: dict) -> str:
    top = conc["top3_gain"]
    below = conc["below_cost"]
    parts = []
    if top["share_pct"] is not None and top["symbols"]:
        parts.append(f"{', '.join(top['symbols'])} carry {top['share_pct']:.1f}% of the gain on winning positions")
    if conc["positions"]:
        parts.append(f"{below['count']} of {conc['positions']} positions are below cost")
    return "; ".join(parts) + "." if parts else ""


def build_basic(dataset: Dataset, assets: dict | None = None) -> dict:
    rows = (assets or build_assets(dataset))["rows"]
    conc = concentration(rows)
    return {
        "concentration": conc,
        "statement_risk": statement_risk(dataset),
        "behaviour": behaviour(dataset, rows, conc),
        "finding": finding(conc),
        "cash_floor_pct": CASH_FLOOR_PCT,
    }


def build_analysis(dataset: Dataset, fetcher=None) -> dict:
    assets = build_assets(dataset)
    rows = assets["rows"]
    basic = build_basic(dataset, assets)
    histories = histories_for(dataset, rows, fetcher)
    sources: dict[str, int] = {}
    for series in histories.values():
        sources[series.source] = sources.get(series.source, 0) + 1
    return {
        **basic,
        "book_backcast": book_backcast(rows, histories),
        "correlation": correlation(rows, histories),
        "price_sources": sources,
        "note": FRAMING["book_backcast"],
    }


def _path_payload(row: dict, series: PriceSeries | None, compact: bool = False) -> dict:
    base = {
        "symbol": row["symbol"],
        "broker": row["broker"],
        "instrument_class": row["instrument_class"],
        "entry_date": row["entry_date"],
        "entry_source": row["entry_source"],
        "entry_source_label": row["entry_source_label"],
        "entry_label": row["entry_label"],
        "gain_pct": row["gain_pct"],
        "split_note": SPLIT_NOTES.get(row["symbol"]),
    }
    if not row["entry_date"]:
        return {**base, "state": "no-entry", "dates": [], "closes": [], "indexed": [], "source": "none", "error": None, "change_pct": None}
    if series is None or not series.dates:
        return {
            **base,
            "state": "error",
            "dates": [],
            "closes": [],
            "indexed": [],
            "source": series.source if series else "none",
            "error": (series.error if series else None) or "no price data",
            "change_pct": None,
        }
    shown = weekly(series) if compact else series
    first = series.closes[0]
    return {
        **base,
        "state": "ok",
        "dates": shown.dates,
        "closes": [round(c, 4) for c in shown.closes],
        "indexed": [round(c / first * 100, 2) for c in shown.closes],
        "source": series.source,
        "error": series.error,
        "change_pct": round((series.closes[-1] / first - 1) * 100, 2),
        "first_close_date": series.dates[0],
        "last_close_date": series.dates[-1],
    }


def build_price_path(dataset: Dataset, symbol: str, broker: str | None = None, fetcher=None) -> dict | None:
    rows = [
        r
        for r in build_assets(dataset)["rows"]
        if r["symbol"] == symbol.upper() and (broker is None or r["broker"].lower() == broker.lower())
    ]
    if not rows:
        return None
    row = rows[0]
    series = histories_for(dataset, [row], fetcher).get(row["symbol"])
    return {**_path_payload(row, series), "caption": FRAMING["paths"]}


def build_price_grid(dataset: Dataset, broker: str | None = None, fetcher=None) -> dict:
    rows = [r for r in build_assets(dataset)["rows"] if broker is None or r["broker"].lower() == broker.lower()]
    histories = histories_for(dataset, rows, fetcher)
    return {
        "broker": broker,
        "paths": [_path_payload(r, histories.get(r["symbol"]), compact=True) for r in rows],
        "caption": FRAMING["paths"],
        "corporate_actions": FRAMING["corporate_actions"],
    }
