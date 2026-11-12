"""Monitors: drawdown stage from the book high, and the written caps.

The stage reads the daily marked book from ``analysis.book_index`` (today's
weights held fixed and rebalanced daily on closes), so it describes the
current book mix, not the history of trades. The caps read today's snapshot.
The theme bucket uses the ticker map in ``themes.py``; fund look-through is
pending experiment P2, so a fund counts in its own bucket only. Every line is
a placeholder.
"""

from __future__ import annotations

from app.agent import policy
from app.core.analysis import book_index, entry_requests, histories_for
from app.core.assets_hub import build_assets, cash_position
from app.core.price_history import PriceSeries
from app.core.private_loader import Dataset
from app.core.themes import theme_for, theme_label

STAGE_NOTE = (
    "The stage is the marked book's fall from its own high, with today's "
    "weights held fixed and rebalanced daily on closes. It describes the "
    "current book mix, not past trades; it changes when the held book changes."
)
LOOK_THROUGH_NOTE = "Ticker buckets; fund look-through is pending (experiment P2)."


def _round(value: float | None, digits: int = 2) -> float | None:
    return None if value is None else round(value + 0.0, digits)


def drawdown_from_high(points: list[tuple[str, float]]) -> dict:
    """Current fall from the running high of an index, as a negative percentage."""
    if not points:
        return {"drawdown_pct": None, "high_date": "", "last_date": "", "n_days": 0, "high_index": None, "last_index": None}
    high_date, high = points[0]
    for day, value in points:
        if value >= high:
            high_date, high = day, value
    last_date, last = points[-1]
    return {
        "drawdown_pct": _round((last / high - 1.0) * 100.0) if high else None,
        "high_date": high_date,
        "last_date": last_date,
        "n_days": len(points) - 1,
        "high_index": _round(high),
        "last_index": _round(last),
    }


def book_histories(rows: list[dict], histories: dict[str, PriceSeries]) -> dict[str, PriceSeries]:
    """Trim longer evidence histories back to each entry, as the Analysis view uses them."""
    starts, _ = entry_requests(rows)
    return {s: histories[s].since(start) for s, start in starts.items() if s in histories}


def theme_levels(rows: list[dict]) -> list[dict]:
    total = sum(r["value_usd"] for r in rows)
    buckets: dict[str, dict] = {}
    for r in rows:
        theme = theme_for(r["symbol"])
        b = buckets.setdefault(theme, {"theme": theme, "label": theme_label(theme), "value_usd": 0.0, "positions": 0, "largest": None})
        b["value_usd"] += r["value_usd"]
        b["positions"] += 1
        if b["largest"] is None or r["value_usd"] > b["largest"]["value_usd"]:
            b["largest"] = {"symbol": r["symbol"], "broker": r["broker"], "value_usd": r["value_usd"]}
    out = []
    for b in buckets.values():
        share = b["value_usd"] / total * 100.0 if total else 0.0
        level = "red" if share > policy.THEME_RED_PCT else "amber" if share > policy.THEME_AMBER_PCT else "within"
        out.append(
            {
                "theme": b["theme"],
                "label": b["label"],
                "share_pct": _round(share),
                "positions": b["positions"],
                "level": level,
                "largest": {"symbol": b["largest"]["symbol"], "broker": b["largest"]["broker"]},
            }
        )
    return sorted(out, key=lambda t: t["share_pct"], reverse=True)


def build_monitors(
    dataset: Dataset,
    *,
    assets: dict | None = None,
    histories: dict[str, PriceSeries] | None = None,
    fetcher=None,
) -> dict:
    rows = (assets or build_assets(dataset))["rows"]
    if histories is None:
        book_hist = histories_for(dataset, rows, fetcher)
    else:
        book_hist = book_histories(rows, histories)
    dd = drawdown_from_high(book_index(rows, book_hist))
    stage = policy.stage_for(dd["drawdown_pct"])
    stage_info = policy.STAGES[stage]

    by_weight = sorted(rows, key=lambda r: r["weight_pct"], reverse=True)
    largest = by_weight[0] if by_weight else None
    over = [r for r in by_weight if r["weight_pct"] > policy.POSITION_CAP_PCT]
    themes = theme_levels(rows)
    top_theme = themes[0] if themes else None
    cash = cash_position(dataset)
    month_floor = policy.floor_for()
    floor_text = f"floor this month {month_floor:.1f}%, rising to {policy.CASH_FLOOR_END_PCT:.0f}%"
    cash_below = None if cash["share_pct"] is None else cash["share_pct"] < month_floor

    breaches: list[dict] = []
    for r in over:
        breaches.append(
            {
                "kind": "position",
                "subject": r["symbol"],
                "broker": r["broker"],
                "measured_pct": r["weight_pct"],
                "line_pct": policy.POSITION_CAP_PCT,
                "level": "over",
                "sentence": f"{r['symbol']} is {r['weight_pct']:.1f}% of the book, over the {policy.POSITION_CAP_PCT:.0f}% single-position line.",
            }
        )
    for t in themes:
        if t["level"] == "within":
            continue
        line = policy.THEME_RED_PCT if t["level"] == "red" else policy.THEME_AMBER_PCT
        breaches.append(
            {
                "kind": "theme",
                "subject": t["label"],
                "broker": "",
                "measured_pct": t["share_pct"],
                "line_pct": line,
                "level": t["level"],
                "sentence": f"The {t['label']} bucket is {t['share_pct']:.1f}% of the book, past the {line:.0f}% {t['level']} line.",
            }
        )
    if cash_below:
        breaches.append(
            {
                "kind": "cash",
                "subject": "Cash",
                "broker": "",
                "measured_pct": cash["share_pct"],
                "line_pct": month_floor,
                "level": "below",
                "sentence": f"Recorded cash is {cash['share_pct']:.1f}% of the book, under this month's {month_floor:.1f}% floor, which rises to {policy.CASH_FLOOR_END_PCT:.0f}% ({cash['scope']}).",
            }
        )

    caps = []
    if largest:
        caps.append(
            {
                "kind": "position",
                "label": "Single position",
                "subject": f"largest: {largest['symbol']}",
                "measured_pct": largest["weight_pct"],
                "line": f"at most {policy.POSITION_CAP_PCT:.0f}%",
                "state": "over" if over else "within",
                "detail": f"{len(over)} over the line" if over else "none over the line",
            }
        )
    ai = next((t for t in themes if t["theme"] == "AI_CAPEX"), None)
    shown_themes = [t for t in themes if t["level"] != "within"]
    for extra in (ai, top_theme):
        if extra and extra not in shown_themes:
            shown_themes.append(extra)
    for t in shown_themes:
        caps.append(
            {
                "kind": "theme",
                "label": f"Theme: {t['label']}",
                "subject": f"{t['positions']} positions",
                "measured_pct": t["share_pct"],
                "line": f"amber {policy.THEME_AMBER_PCT:.0f}%, red {policy.THEME_RED_PCT:.0f}%",
                "state": t["level"],
                "detail": LOOK_THROUGH_NOTE,
            }
        )
    caps.append(
        {
            "kind": "cash",
            "label": "Cash floor",
            "subject": cash["scope"],
            "measured_pct": cash["share_pct"],
            "line": f"at least {month_floor:.1f}% this month, rising to {policy.CASH_FLOOR_END_PCT:.0f}%",
            "state": "not measured" if cash_below is None else ("below" if cash_below else "within"),
            "detail": "A floor for the agent's buying, filled only from new money; not a reason to sell.",
        }
    )

    return {
        "stage": {
            "value": stage,
            "name": stage_info["name"],
            "does": stage_info["does"],
            **dd,
            "lines": [
                {"stage": i + 1, "name": policy.STAGES[i + 1]["name"], "line_pct": line}
                for i, line in enumerate(policy.STAGE_LINES_PCT)
            ],
            "measured": dd["drawdown_pct"] is not None,
            "note": STAGE_NOTE,
        },
        "positions": {
            "cap_pct": policy.POSITION_CAP_PCT,
            "largest": {"symbol": largest["symbol"], "broker": largest["broker"], "weight_pct": largest["weight_pct"]} if largest else None,
            "over": [{"symbol": r["symbol"], "broker": r["broker"], "weight_pct": r["weight_pct"]} for r in over],
        },
        "themes": themes,
        "theme_lines": {"amber_pct": policy.THEME_AMBER_PCT, "red_pct": policy.THEME_RED_PCT, "look_through": False, "note": LOOK_THROUGH_NOTE},
        "cash": {
            **cash,
            "floor_pct": month_floor,
            "floor_end_pct": policy.CASH_FLOOR_END_PCT,
            "floor_text": floor_text,
            "below": cash_below,
        },
        "breaches": breaches,
        "caps": caps,
        "calibration_note": policy.CALIBRATION_NOTE,
        "hard_rules": list(policy.HARD_RULES),
    }
