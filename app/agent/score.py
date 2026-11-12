"""Scoring stubs: outcomes of decided proposals, and of every gate check.

These compute and store numbers; they make no claim. For a decided proposal
the unit is a one-tranche slice, followed at 30, 90 and 180 days on daily
closes from the first close on or after the proposal date:

=====================  =======================  ====================
decision               decision path            hold path
=====================  =======================  ====================
add approved           in the symbol            stays in cash (0)
add denied             stays in cash (0)        stays in cash (0)
trim or exit approved  moved to cash (0)        stays in the symbol
trim or exit denied    stays in the symbol      stays in the symbol
hold or do nothing     stays in the symbol      stays in the symbol
=====================  =======================  ====================

The DCA path puts the same slice into every held symbol in equal weight.
Each row stores the three returns and the decision's margin over the other
two. The ``blocked_or_allowed`` table (E013) gets the would-be return of the
considered action for every check, so the false-negative rate of each layer
(how often it blocked something that would have paid) can be measured later.
"""

from __future__ import annotations

from datetime import date, datetime, timedelta

from app.agent import ledger
from app.core.price_history import PriceSeries
from app.core.private_loader import Dataset

HORIZONS = (30, 90, 180)
SCORE_NOTE = (
    "Outcomes are stored as they mature, against holding and against an "
    "equal-weight slice. They are records for a later review, not results."
)


def _round(value: float | None, digits: int = 2) -> float | None:
    return None if value is None else round(value + 0.0, digits)


def close_on_or_after(series: PriceSeries | None, iso: str) -> tuple[str, float] | None:
    if series is None:
        return None
    for d, c in zip(series.dates, series.closes):
        if d >= iso and c:
            return d, c
    return None


def horizon_return(series: PriceSeries | None, start_iso: str, days: int) -> float | None:
    """Simple return from the first close on/after start to the first close on/after start + days."""
    first = close_on_or_after(series, start_iso)
    if first is None:
        return None
    target = (date.fromisoformat(start_iso) + timedelta(days=days)).isoformat()
    last = close_on_or_after(series, target)
    if last is None:
        return None
    return last[1] / first[1] - 1.0


def equal_weight_return(histories: dict[str, PriceSeries], start_iso: str, days: int) -> float | None:
    rets = [r for r in (horizon_return(s, start_iso, days) for s in histories.values()) if r is not None]
    return sum(rets) / len(rets) if rets else None


def slice_paths(action: str, decision: str | None, sym: float, ew: float) -> tuple[float, float, float]:
    """(decision, hold, dca) returns of a one-tranche slice; see the module table."""
    if action == "add_tranche":
        return (sym if decision == "approve" else 0.0), 0.0, ew
    if action in ("trim_review", "exit_review"):
        return (0.0 if decision == "approve" else sym), sym, ew
    return sym, sym, ew


def score_proposal(record: dict, histories: dict[str, PriceSeries], days: int) -> dict | None:
    start = record["created"][:10]
    sym = horizon_return(histories.get(record["symbol"]), start, days)
    ew = equal_weight_return(histories, start, days)
    if sym is None or ew is None:
        return None
    d, h, c = slice_paths(record["action"], record.get("decision"), sym, ew)
    return {
        "event": "score",
        "id": f"{record['id']}:{days}",
        "proposal_id": record["id"],
        "symbol": record["symbol"],
        "action": record["action"],
        "decision": record.get("decision"),
        "horizon_days": days,
        "start": start,
        "symbol_return_pct": _round(sym * 100),
        "equal_weight_return_pct": _round(ew * 100),
        "decision_path_pct": _round(d * 100),
        "hold_path_pct": _round(h * 100),
        "dca_path_pct": _round(c * 100),
        "vs_hold_pct": _round((d - h) * 100),
        "vs_dca_pct": _round((d - c) * 100),
    }


def score_check(row: dict, histories: dict[str, PriceSeries], days: int) -> dict | None:
    """Would-be outcome of the action a check gated: the symbol's return over the horizon."""
    sym = horizon_return(histories.get(row["symbol"]), row["at"][:10], days)
    if sym is None:
        return None
    return {
        "event": "outcome",
        "id": f"{row['id']}:{days}",
        "check_id": row["id"],
        "layer": row["layer"],
        "decision": row["decision"],
        "action_considered": row["action_considered"],
        "horizon_days": days,
        "would_be_return_pct": _round(sym * 100),
    }


def telemetry_summary(rows: list[dict]) -> dict:
    layers: dict[str, dict] = {}
    for r in rows:
        if r.get("event") != "check":
            continue
        entry = layers.setdefault(r["layer"], {"layer": r["layer"], "blocked": 0, "allowed": 0})
        entry[r["decision"]] += 1
    return {
        "rows": sum(e["blocked"] + e["allowed"] for e in layers.values()),
        "outcomes": sum(1 for r in rows if r.get("event") == "outcome"),
        "layers": sorted(layers.values(), key=lambda e: (-e["blocked"], e["layer"])),
    }


def score_ledger(
    dataset: Dataset,
    *,
    histories: dict[str, PriceSeries],
    now: datetime | None = None,
    persist: bool = True,
) -> dict:
    """Append every matured, not-yet-stored outcome; return counts."""
    now = now or ledger.now_utc()
    directory = ledger.ledger_dir(dataset)
    empty = {"decided": 0, "scored": 0, "new": 0, "pending": 0, "horizons": list(HORIZONS), "telemetry": telemetry_summary([]), "note": SCORE_NOTE}
    if not persist or not directory.exists():
        return empty
    folded = ledger.fold(ledger.read_events(directory / ledger.PROPOSALS_FILE), now)
    decided = [r for r in folded.values() if r["status"] in ("approved", "denied")]
    scores_path = directory / ledger.SCORES_FILE
    have = {e["id"] for e in ledger.read_events(scores_path)}
    new_scores, pending = [], 0
    for record in decided:
        for days in HORIZONS:
            if f"{record['id']}:{days}" in have:
                continue
            row = score_proposal(record, histories, days)
            if row is None:
                pending += 1
            else:
                new_scores.append(row)
    ledger.append_events(scores_path, new_scores)

    telemetry_path = directory / ledger.TELEMETRY_FILE
    telemetry = ledger.read_events(telemetry_path)
    done = {e["id"] for e in telemetry if e.get("event") == "outcome"}
    outcomes = []
    for row in telemetry:
        if row.get("event") != "check":
            continue
        for days in HORIZONS:
            if f"{row['id']}:{days}" in done:
                continue
            out = score_check(row, histories, days)
            if out is not None:
                outcomes.append(out)
    ledger.append_events(telemetry_path, outcomes)

    return {
        "decided": len(decided),
        "scored": len(have) + len(new_scores),
        "new": len(new_scores),
        "pending": pending,
        "horizons": list(HORIZONS),
        "telemetry": telemetry_summary(telemetry + outcomes),
        "note": SCORE_NOTE,
    }
