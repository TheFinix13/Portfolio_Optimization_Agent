"""Per-position evidence cards, built from the loaders and the price cache.

A card holds what the policy reads before any proposal: how far the price
sits under its own 52-week high, daily volatility, the position against its
cost, the days since its last tranche, and the class and theme weights
before and after a hypothetical one-tranche add. In real mode the private
``research_table.json`` (research tiers per ticker) is merged in when it
exists, and a written exit trigger is read from ``exit_triggers.json``. In
synthetic mode both are fabricated from a seed so the screens are complete.
"""

from __future__ import annotations

import json
import math
import random
import zlib
from datetime import date, timedelta
from pathlib import Path

from app.agent import policy
from app.core.analysis import entry_requests
from app.core.assets_hub import build_assets
from app.core.instrument_class import short_label
from app.core.price_history import PriceSeries, get_histories
from app.core.private_loader import Dataset, statement_first_seen
from app.core.themes import theme_for, theme_label

RESEARCH_FILE = "research_table.json"
EXIT_TRIGGERS_FILE = "exit_triggers.json"
RESEARCH_FIELDS = ("tier", "bucket", "flags", "note")
WINDOW_DAYS = 365
#: A window that starts within this many days of a year back counts as a full year.
FULL_YEAR_SLACK_DAYS = 10
TRADING_DAYS = 252
SYNTHETIC_SEED = 20261028
SYNTHETIC_FLAGS = (
    "DD>30%_FROM_52W_HIGH",
    "P/S_ABOVE_OWN_FY_HISTORY",
    "BIG_RUN",
    "LEVERAGE",
    "THIN(ADV<$20M)",
)
#: The one synthetic holding that carries a written exit trigger, so the
#: exit path shows on the synthetic screens.
SYNTHETIC_EXIT_SYMBOL = "ZZQQLONGNAME"


def _round(value: float | None, digits: int = 2) -> float | None:
    return None if value is None else round(value + 0.0, digits)


def card_key(broker: str, symbol: str) -> str:
    return f"{broker.lower()}/{symbol.upper()}"


# ---------- private extras ----------

def load_research(source_dir: Path) -> dict[str, dict]:
    """Research-tier fields per ticker from the private table, or nothing."""
    path = Path(source_dir) / RESEARCH_FILE
    if not path.exists():
        return {}
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    out: dict[str, dict] = {}
    for entry in payload if isinstance(payload, list) else []:
        ticker = str(entry.get("ticker", "")).strip().upper()
        if not ticker:
            continue
        out[ticker] = {
            "tier": entry.get("tier"),
            "bucket": entry.get("bucket") or "",
            "flags": [str(f) for f in entry.get("flags") or []],
            "note": entry.get("note") or "",
        }
    return out


def load_exit_triggers(source_dir: Path) -> dict[str, dict]:
    """Written exit triggers: reason, written date, optional reaffirmed / review_date.

    Schema (per symbol): ``reason`` (required), ``written`` (ISO date),
    ``condition`` (observable, optional), ``review_date`` (optional),
    ``reaffirmed`` (optional ISO date that resets the 90-day clock).
    """
    path = Path(source_dir) / EXIT_TRIGGERS_FILE
    if not path.exists():
        return {}
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    items = payload.items() if isinstance(payload, dict) else (
        (entry.get("symbol", ""), entry) for entry in payload if isinstance(entry, dict)
    )
    out: dict[str, dict] = {}
    for symbol, entry in items:
        symbol = str(symbol).strip().upper()
        if symbol and isinstance(entry, dict) and str(entry.get("reason", "")).strip():
            out[symbol] = {
                "reason": str(entry["reason"]).strip(),
                "written": str(entry.get("written", "")),
                "condition": str(entry.get("condition", "")).strip(),
                "review_date": str(entry.get("review_date", "")).strip(),
                "reaffirmed": str(entry.get("reaffirmed", "")).strip(),
            }
    return out


def trigger_is_active(trigger: dict, today: date) -> bool:
    """True while a written trigger is inside its 90-day window."""
    anchor = (trigger.get("reaffirmed") or trigger.get("written") or "").strip()
    if not anchor:
        # No date → treat as active (fail closed on a written reason).
        return True
    try:
        start = date.fromisoformat(anchor[:10])
    except ValueError:
        return True
    return (today - start).days <= policy.EXIT_TRIGGER_EXPIRY_DAYS


def synthetic_research(symbol: str) -> dict | None:
    """A deterministic invented research card; about half the symbols get none."""
    rng = random.Random(SYNTHETIC_SEED ^ zlib.crc32(f"research:{symbol}".encode("utf-8")))
    if rng.random() < 0.45:
        return None
    flags = rng.sample(SYNTHETIC_FLAGS, k=rng.randint(0, 2))
    return {
        "tier": rng.randint(1, 5),
        "bucket": theme_label(theme_for(symbol)),
        "flags": sorted(flags),
        "note": "Synthetic research card; every field is invented.",
    }


# ---------- prices ----------

def evidence_histories(
    dataset: Dataset, rows: list[dict], fetcher=None, end_iso: str | None = None
) -> dict[str, PriceSeries]:
    """Closes covering each symbol's last year (real) or its entry (synthetic).

    Real mode asks for a full year so the 52-week high is real; the price
    cache then also serves the entry-based paths. Synthetic mode starts each
    path at its entry so it is the same path the Price paths view draws.
    """
    end_iso = end_iso or (dataset.as_of if dataset.synthetic and dataset.as_of else date.today().isoformat())
    year_back = (date.fromisoformat(end_iso) - timedelta(days=WINDOW_DAYS + 7)).isoformat()
    starts, targets = entry_requests(rows)
    requests: dict[str, str] = {}
    for r in rows:
        symbol = r["symbol"]
        entry = starts.get(symbol, "")
        if dataset.synthetic:
            start = entry or year_back
        else:
            start = min(entry, year_back) if entry else year_back
        requests[symbol] = min(requests.get(symbol, start), start)
    if not requests:
        return {}
    return get_histories(
        requests,
        synthetic=dataset.synthetic,
        source_dir=dataset.source_dir,
        end_iso=end_iso,
        targets=targets,
        fetcher=fetcher,
    )


def price_metrics(series: PriceSeries | None, reference_iso: str) -> dict:
    """52-week high, distance under it, and annualised daily volatility."""
    empty = {
        "state": "none",
        "last_close": None,
        "last_close_date": "",
        "high": None,
        "high_date": "",
        "under_high_pct": None,
        "vol_annual_pct": None,
        "window_closes": 0,
        "window_start": "",
        "full_year": False,
        "window_label": "no closes",
        "age_days": None,
        "source": series.source if series else "none",
        "error": (series.error if series else None) or "no price data",
    }
    if series is None or not series.dates:
        return empty
    last_iso = series.dates[-1]
    window_start = (date.fromisoformat(last_iso) - timedelta(days=WINDOW_DAYS)).isoformat()
    keep = [i for i, d in enumerate(series.dates) if d >= window_start]
    closes = [series.closes[i] for i in keep]
    dates = [series.dates[i] for i in keep]
    high = max(closes)
    high_at = dates[closes.index(high)]
    rets = [closes[i] / closes[i - 1] - 1.0 for i in range(1, len(closes)) if closes[i - 1]]
    vol = None
    if len(rets) >= 2:
        mu = sum(rets) / len(rets)
        sd = math.sqrt(sum((x - mu) ** 2 for x in rets) / (len(rets) - 1))
        vol = sd * math.sqrt(TRADING_DAYS) * 100.0
    full_year = dates[0] <= (date.fromisoformat(window_start) + timedelta(days=FULL_YEAR_SLACK_DAYS)).isoformat()
    age = (date.fromisoformat(reference_iso) - date.fromisoformat(last_iso)).days if reference_iso else None
    return {
        "state": "ok",
        "last_close": _round(closes[-1], 4),
        "last_close_date": last_iso,
        "high": _round(high, 4),
        "high_date": high_at,
        "under_high_pct": _round((closes[-1] / high - 1.0) * 100.0),
        "vol_annual_pct": _round(vol),
        "window_closes": len(closes),
        "window_start": dates[0],
        "full_year": full_year,
        "window_label": "52-week high" if full_year else f"high since {dates[0]} ({len(closes)} closes)",
        "age_days": age,
        "source": series.source,
        "error": series.error,
    }


# ---------- tranches ----------

def last_tranches(
    dataset: Dataset, approved: dict[str, str] | None = None
) -> dict[str, dict]:
    """Most recent tranche per position: buy ticket, approved paper add, or first-seen bound."""
    out: dict[str, dict] = {}
    for tx in dataset.transactions:
        if tx.type != "BUY" or not tx.symbol:
            continue
        key = card_key(tx.broker, tx.symbol)
        if key not in out or tx.date > out[key]["date"]:
            out[key] = {"date": tx.date, "source": "buy ticket"}
    for key, iso in (approved or {}).items():
        if key not in out or iso > out[key]["date"]:
            out[key] = {"date": iso, "source": "approved paper add"}
    first_seen = statement_first_seen(dataset.alder_month_ends)
    for h in dataset.holdings:
        key = card_key(h.broker, h.symbol)
        if key not in out and h.broker.lower() == "alder" and h.symbol in first_seen:
            out[key] = {
                "date": first_seen[h.symbol],
                "source": "statement first-seen (the buy is earlier)",
            }
    return out


# ---------- cards ----------

def _weights(rows: list[dict], key: str) -> dict[str, float]:
    out: dict[str, float] = {}
    for r in rows:
        out[r[key]] = out.get(r[key], 0.0) + r["value_usd"]
    return out


def build_evidence(
    dataset: Dataset,
    *,
    assets: dict | None = None,
    histories: dict[str, PriceSeries] | None = None,
    fetcher=None,
    today: date | None = None,
    approved_tranches: dict[str, str] | None = None,
) -> tuple[dict[str, dict], dict[str, PriceSeries]]:
    """Evidence card per position, keyed ``broker/SYMBOL``, plus the closes used."""
    today = today or date.today()
    rows = (assets or build_assets(dataset))["rows"]
    if histories is None:
        histories = evidence_histories(dataset, rows, fetcher)
    reference_iso = dataset.as_of if dataset.synthetic and dataset.as_of else today.isoformat()

    rows = [{**r, "theme": theme_for(r["symbol"])} for r in rows]
    book = sum(r["value_usd"] for r in rows)
    class_value = _weights(rows, "instrument_class")
    theme_value = _weights(rows, "theme")
    tranche = policy.TRANCHE_USD
    tranches = last_tranches(dataset, approved_tranches)

    if dataset.synthetic:
        research = {r["symbol"]: synthetic_research(r["symbol"]) for r in rows}
        research_source = "synthetic"
        triggers = (
            {SYNTHETIC_EXIT_SYMBOL: {"reason": "Synthetic exit trigger, invented to exercise the exit path.", "written": dataset.as_of}}
            if any(r["symbol"] == SYNTHETIC_EXIT_SYMBOL for r in rows)
            else {}
        )
    else:
        research = load_research(dataset.source_dir)
        research_source = "private research table" if research else ""
        triggers = load_exit_triggers(dataset.source_dir)

    def share(part: float, whole: float) -> float | None:
        return _round(part / whole * 100.0) if whole else None

    cards: dict[str, dict] = {}
    for r in rows:
        key = card_key(r["broker"], r["symbol"])
        metrics = price_metrics(histories.get(r["symbol"]), reference_iso)
        last = tranches.get(key)
        days_since = (today - date.fromisoformat(last["date"])).days if last else None
        cls_v = class_value.get(r["instrument_class"], 0.0)
        thm_v = theme_value.get(r["theme"], 0.0)
        card_research = research.get(r["symbol"])
        trigger = triggers.get(r["symbol"])
        active = bool(trigger) and trigger_is_active(trigger, today)
        expired = bool(trigger) and not active
        current = metrics["state"] == "ok" and (metrics["age_days"] or 0) <= policy.EVIDENCE_MAX_AGE_DAYS
        # Combined add-cap bucket (AI + tech/growth ETFs) until look-through exists.
        if r["theme"] in policy.ADD_CAP_THEMES:
            add_cap_before = sum(theme_value.get(t, 0.0) for t in policy.ADD_CAP_THEMES)
            add_cap_after = add_cap_before + tranche
            add_cap_label = policy.ADD_CAP_LABEL
        else:
            add_cap_before = thm_v
            add_cap_after = thm_v + tranche
            add_cap_label = theme_label(r["theme"])
        cards[key] = {
            "key": key,
            "symbol": r["symbol"],
            "broker": r["broker"],
            "broker_label": r["broker_label"],
            "instrument_class": r["instrument_class"],
            "class_short": short_label(r["instrument_class"]),
            "theme": r["theme"],
            "theme_label": theme_label(r["theme"]),
            "value_usd": r["value_usd"],
            "cost_usd": r["cost_usd"],
            "weight_pct": r["weight_pct"],
            "price": metrics,
            "from_entry_pct": r["gain_pct"],
            "drawdown_from_entry_pct": _round(min(0.0, r["gain_pct"])),
            "last_tranche": {
                "date": last["date"] if last else "",
                "source": last["source"] if last else "not recorded",
                "days_since": days_since,
            },
            "tranche_usd": tranche,
            "class_weight": {
                "label": short_label(r["instrument_class"]),
                "before_pct": share(cls_v, book),
                "after_pct": share(cls_v + tranche, book + tranche),
            },
            "theme_weight": {
                "label": theme_label(r["theme"]),
                "before_pct": share(thm_v, book),
                "after_pct": share(thm_v + tranche, book + tranche),
                "look_through": False,
            },
            "add_cap_weight": {
                "label": add_cap_label,
                "before_pct": share(add_cap_before, book),
                "after_pct": share(add_cap_after, book + tranche),
                "combined": r["theme"] in policy.ADD_CAP_THEMES,
            },
            "position_after_pct": share(r["value_usd"] + tranche, book + tranche),
            "research": card_research,
            "research_source": research_source if card_research else "",
            "thesis": {
                "break": active,
                "expired": expired,
                "reason": trigger["reason"] if trigger else "",
                "written": trigger["written"] if trigger else "",
                "condition": trigger.get("condition", "") if trigger else "",
                "review_date": trigger.get("review_date", "") if trigger else "",
            },
            "current": current,
            "as_of": reference_iso,
        }
    return cards, histories
