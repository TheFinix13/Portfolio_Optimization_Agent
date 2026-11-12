"""Weekly company-card refresh (spec: ``company-card-spec-2026-10.md``).

    python -m app.agent.refresh_cards                      # dry run, existing cards (or QWBX,QMPX,QMWX,QKRX)
    python -m app.agent.refresh_cards --tickers QWBX,QMPX    # dry run, two names
    python -m app.agent.refresh_cards --apply              # write cards/<TICKER>.json
    python -m app.agent.refresh_cards --apply --offline    # cache only, no network

What it does to ``cards/<TICKER>.json`` (the file the hub reads):

* Refreshes: ``as_of``, ``data_dates``, ``market`` (last close, 52-week range),
  ``worst_days`` (each with an event or "reason not found"), ``share_count``,
  ``fundamentals`` (debt found / not found, dividend cover reported / estimate),
  ``units_per_step`` (steps in dollars over the last close), the machine flags
  (SHARE_COUNT_BREAK, NOT_FOUND_DEBT, SHARE_COUNT_UNVERIFIED), the machine
  lines of ``not_found``, and ``verdict_check_due`` with its reasons.
* Never touches: ``verdict``, ``size_now_usd``, ``steps_usd``, ``conditions``,
  ``next_review_date``, ``peers``, ``overlap_pct``, ``source_list``, the
  markdown card, and any flag it does not own (for example DATA_CONFLICT).
* Never reads holdings, so no balance can reach a card.

``verdict_check_due`` is sticky: the refresh raises it, a person lowers it
after reviewing the verdict. Cards are private: they go beside the private
dataset (``<private dir>/cards/``) or, when that path is missing, under the
gitignored ``data/private/cards/``. Writing anywhere else inside the repo is
refused.
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import re
import sys
from dataclasses import dataclass, field
from pathlib import Path

from app.agent import card_data as cd
from app.agent.card_sources import HttpGet, Sources, SourceResult
from app.core.private_loader import REPO_ROOT, resolve_private_dir

REFERENCE_TICKERS = ("QWBX", "QMPX", "QMWX", "QKRX")
TOOL = "app.agent.refresh_cards"
TOOL_VERSION = 1
STALE_AFTER_DAYS = 7

FLAG_BREAK = "SHARE_COUNT_BREAK"
FLAG_DEBT = "NOT_FOUND_DEBT"
FLAG_UNVERIFIED = "SHARE_COUNT_UNVERIFIED"
#: Flags the refresh sets and clears. Any other flag on a card is preserved.
MACHINE_FLAGS = (FLAG_BREAK, FLAG_DEBT, FLAG_UNVERIFIED)
#: The hub treats a card with any of these as not eligible for the new-name slot.
BLOCKING_FLAGS = frozenset({FLAG_BREAK, "DATA_CONFLICT", FLAG_DEBT})
#: ``not_found`` lines the refresh owns start with one of these prefixes.
MACHINE_NOT_FOUND_PREFIXES = ("worst day ", "debt: ")

MAX_REASONS = 20
_FORBIDDEN_KEY = re.compile(
    r"balance|holding|portfolio_value|book_value|cost_basis|cash_usd|value_usd|units_held|position_value",
    re.IGNORECASE,
)
_DOLLAR = re.compile(r"\$\s?([\d,]+(?:\.\d+)?)")
_ALLOWED_DOLLARS = {0.0, 25.0, 50.0, 100.0}  # tranche sizes and the monthly budget
_VERDICT_RE = re.compile(r"\*\*Verdict:\s*(CANDIDATE|WAIT|SKIP)", re.IGNORECASE)

SKELETON_KEYS = (
    "ticker", "name", "as_of", "verdict", "size_now_usd", "steps_usd", "units_per_step",
    "pct_of_book_per_step", "conditions", "next_review_date", "data_dates", "flags",
    "not_found", "peers", "overlap_pct", "source_list",
)


# ------------------------------------------------------------- locations


@dataclass
class Dirs:
    cards_dir: Path
    cache_dir: Path
    seed_dir: Path | None
    private_dir: Path | None
    #: True when the private path was missing and the gitignored fallback is used.
    fallback: bool


def resolve_dirs(
    private_dir: str | Path | None = None,
    cards_dir: str | Path | None = None,
    fallback_root: Path | None = None,
) -> Dirs:
    private, _synthetic = resolve_private_dir(private_dir, synthetic=False)
    fallback_root = Path(fallback_root) if fallback_root else REPO_ROOT / "data" / "private"
    exists = private.is_dir()
    base = private if exists else fallback_root
    return Dirs(
        cards_dir=Path(cards_dir).expanduser() if cards_dir else base / "cards",
        cache_dir=base / "card_cache",
        seed_dir=(private / "research_cache") if exists and (private / "research_cache").is_dir() else None,
        private_dir=private if exists else None,
        fallback=not exists and cards_dir is None,
    )


def ensure_private_target(path: Path, repo_root: Path = REPO_ROOT) -> None:
    """Refuse to write inside the repo unless under the gitignored ``data/private/``."""
    resolved, root = Path(path).resolve(), Path(repo_root).resolve()
    try:
        relative = resolved.relative_to(root)
    except ValueError:
        return
    if relative.parts[:2] != ("data", "private"):
        raise ValueError(f"refusing to write cards inside the repo outside data/private/: {path}")


# ---------------------------------------------------------------- privacy


def find_balance_risks(card: dict) -> tuple[list[str], list[str]]:
    """(errors, warnings). Error: a key that names a balance. Warning: an odd dollar amount in text."""
    errors: list[str] = []
    warnings: list[str] = []

    def walk(node, path):
        if isinstance(node, dict):
            for key, value in node.items():
                if _FORBIDDEN_KEY.search(str(key)):
                    errors.append(f"{path}/{key}: key names a balance or holding")
                walk(value, f"{path}/{key}")
        elif isinstance(node, list):
            for i, value in enumerate(node):
                walk(value, f"{path}[{i}]")
        elif isinstance(node, str):
            for match in _DOLLAR.finditer(node):
                amount = float(match.group(1).replace(",", "") or 0)
                tail = node[match.end(): match.end() + 3].lower()
                if amount not in _ALLOWED_DOLLARS and not tail.startswith(("bn", "m ", "b ", "tn", "k ")):
                    warnings.append(f"{path}: dollar amount '{match.group(0)}' in text; check it is not a balance")

    walk(card, "")
    return errors, warnings


# ---------------------------------------------------------------- the card


def seed_card(ticker: str, md_path: Path, name: str | None) -> dict:
    """First JSON for a ticker: the spec skeleton, verdict copied from the markdown card if it has one."""
    verdict = None
    if md_path.exists():
        match = _VERDICT_RE.search(md_path.read_text(encoding="utf-8", errors="replace")[:4000])
        verdict = match.group(1).upper() if match else None
    card: dict = {key: None for key in SKELETON_KEYS}
    card.update(
        ticker=ticker, name=name, verdict=verdict, steps_usd=[], units_per_step=[], conditions=[],
        data_dates={}, flags=[], not_found=[], peers=[], overlap_pct={}, source_list=[],
        seed_note=(
            "Seeded by the refresh: verdict copied from the markdown card (if any). "
            "Sizes, conditions, review date, peers, overlap and sources are for the analyst to fill."
        ),
    )
    return card


def _iso_or_none(text) -> dt.date | None:
    try:
        return dt.date.fromisoformat(str(text)) if text else None
    except ValueError:
        return None


def _apply_flags(prev_flags: list[str], *, brk: bool | None, debt: bool | None, unverified: bool) -> list[str]:
    """None means 'could not check': keep the previous state of that flag."""
    manual = [f for f in prev_flags if f not in MACHINE_FLAGS]
    machine = []
    for flag, state in ((FLAG_BREAK, brk), (FLAG_DEBT, debt)):
        on = (flag in prev_flags) if state is None else state
        if on:
            machine.append(flag)
    if unverified:
        machine.append(FLAG_UNVERIFIED)
    return manual + machine


def update_card(
    prev: dict,
    ticker: str,
    price: cd.PriceData,
    sec: SourceResult,
    *,
    today: dt.date,
    now_iso: str,
    yahoo_origin: str,
    notes: list[str] | None = None,
) -> dict:
    """Return the refreshed card. ``prev`` is not modified. Verdict fields are never written."""
    notes = notes if notes is not None else []
    card = json.loads(json.dumps(prev))
    prev_dates = dict(prev.get("data_dates") or {})
    prev_price_date = _iso_or_none(prev_dates.get("price"))
    prev_fund = prev_dates.get("fundamentals") or ""

    facts = (sec.payload or {}).get("facts") or {} if sec.ok else {}
    sec_ok = bool(facts)
    if not sec_ok:
        notes.append(sec.error or "SEC facts unavailable for this ticker")

    # prices
    market = cd.range_52w(price)
    worst = cd.worst_days(price, prev.get("events") or [])

    # share count
    series_key, history = cd.share_history(facts) if sec_ok else (None, [])
    share = cd.detect_share_count(history, price.splits, today)
    share["series"] = series_key
    broke = True if share["break"] else (False if share["status"] == "checked" else None)
    unverified = share["status"] != "checked"

    # fundamentals
    debt = cd.debt_check(facts) if sec_ok else None
    debt_missing = None
    if debt is not None:
        debt_missing = debt["status"] == "not found" and not str(prev.get("debt_manual_source") or "").strip()
    if sec_ok:
        fundamentals = {
            "debt": debt,
            "dividend_cover": cd.dividend_cover(facts, price, today, blank=bool(share["break"])),
            "latest_filing": cd.latest_filing(facts),
        }
    else:
        fundamentals = prev.get("fundamentals")

    # verdict-check triggers (relative to the previous refresh; sticky once raised)
    reasons: list[str] = []
    if prev_price_date:
        for day, move in cd.daily_moves(price):
            if day > prev_price_date and abs(move) >= cd.BIG_MOVE_PCT:
                reasons.append(f"single-day move {move:+.1f}% on {day.isoformat()}")
        for when, amount, before in cd.dividend_events_since(price, prev_price_date):
            reasons.append(f"dividend per share changed {before:g} to {amount:g} on {when.isoformat()}")
    latest = (fundamentals or {}).get("latest_filing") if sec_ok else None
    if prev_fund and latest and latest["filed"] > prev_fund:
        reasons.append(f"new filing {latest['form'] or '?'} filed {latest['filed']} (period to {latest['end']})")
    if prev_fund:
        for event in share["events"]:
            if event["filed"] and event["filed"] > prev_fund:
                reasons.append(f"share count {event['kind']} {event['pct']:+.1f}% to {event['to_end']}")
    review = _iso_or_none(prev.get("next_review_date"))
    if review and today >= review:
        reasons.append(f"next_review_date {review.isoformat()} reached")
    kept = [r for r in (prev.get("verdict_check_reasons") or [])]
    merged = kept + [r for r in reasons if r not in kept]

    # not_found: drop machine lines, re-add current ones, keep everything else
    not_found = [n for n in (prev.get("not_found") or []) if not str(n).startswith(MACHINE_NOT_FOUND_PREFIXES)]
    for row in worst:
        if row["status"] == cd.REASON_NOT_FOUND:
            not_found.append(f"worst day {row['date']} {row['move_pct']:+.1f}%: {cd.REASON_NOT_FOUND}")
    if debt_missing:
        not_found.append("debt: not found in the SEC feed (read the filing or interim report)")

    # write the owned fields
    card["ticker"] = ticker
    card["name"] = card.get("name") or price.name
    card["as_of"] = today.isoformat()
    dates = prev_dates
    dates.update(
        price=market["price_date"],
        fundamentals=(latest or {}).get("filed") or prev_dates.get("fundamentals"),
        fundamentals_form=(latest or {}).get("form") or prev_dates.get("fundamentals_form"),
        fetched_yahoo=price.fetched,
        fetched_sec=(sec.payload or {}).get("fetched") if sec.ok else prev_dates.get("fetched_sec"),
    )
    card["data_dates"] = {k: v for k, v in dates.items() if v is not None}
    card["flags"] = _apply_flags(list(prev.get("flags") or []), brk=broke, debt=debt_missing, unverified=unverified)
    card["not_found"] = not_found
    card["market"] = {**market, "range_comparable": not share["break"], "currency": price.currency}
    card["worst_days"] = worst
    card["share_count"] = share
    if fundamentals is not None:
        card["fundamentals"] = fundamentals
    steps = card.get("steps_usd") or []
    if steps and market["last_close"]:
        card["units_per_step"] = [round(float(s) / market["last_close"], 3) for s in steps]
    blank = FLAG_BREAK in card["flags"]
    card["multiples_blank"] = blank
    if blank:
        card["multiples_blank_reason"] = "SHARE_COUNT_BREAK: trailing P/E, P/S and revenue mix pre-break figures with the new share count"
        if isinstance(card.get("multiples"), dict):
            card["multiples"] = {k: None for k in card["multiples"]}
    else:
        card.pop("multiples_blank_reason", None)
    card["verdict_check_due"] = bool(prev.get("verdict_check_due")) or bool(reasons)
    card["verdict_check_reasons"] = merged[-MAX_REASONS:]
    card["refresh"] = {
        "tool": TOOL, "version": TOOL_VERSION, "run_utc": now_iso,
        "yahoo": yahoo_origin, "sec": sec.origin,
    }
    return card


# ------------------------------------------------------------- the run


@dataclass
class Result:
    ticker: str
    status: str  # ok | error
    path: Path | None = None
    changed: list[str] = field(default_factory=list)
    flags: list[str] = field(default_factory=list)
    due: bool = False
    reasons: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    detail: str = ""
    worst: list[dict] = field(default_factory=list)
    written: bool = False


def card_path(dirs: Dirs, ticker: str) -> Path:
    return dirs.cards_dir / f"{ticker.upper()}.json"


def discover_tickers(dirs: Dirs) -> list[str]:
    found = sorted(
        p.stem for p in dirs.cards_dir.glob("*.json") if not p.name.startswith("_")
    ) if dirs.cards_dir.is_dir() else []
    return found or list(REFERENCE_TICKERS)


def refresh_ticker(
    ticker: str,
    dirs: Dirs,
    sources: Sources,
    *,
    today: dt.date,
    now_iso: str,
    apply: bool,
) -> Result:
    ticker = ticker.upper()
    path = card_path(dirs, ticker)
    prev = None
    if path.exists():
        try:
            prev = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError) as error:
            return Result(ticker, "error", path, detail=f"existing card unreadable: {error}")
    symbol = (prev or {}).get("yahoo_symbol") or ticker
    yahoo = sources.yahoo(ticker, symbol)
    price = cd.parse_yahoo_chart(yahoo.payload)
    if price is None:
        return Result(ticker, "error", path, detail=yahoo.error or "no usable Yahoo price data")
    sec = sources.sec(ticker)
    notes: list[str] = []
    if prev is None:
        prev = seed_card(ticker, dirs.cards_dir / f"{ticker}.md", price.name)
    card = update_card(prev, ticker, price, sec, today=today, now_iso=now_iso, yahoo_origin=yahoo.origin, notes=notes)
    errors, warnings = find_balance_risks(card)
    if errors:
        return Result(ticker, "error", path, detail="privacy check failed: " + "; ".join(errors))
    keep = {"refresh"}
    changed = sorted(k for k in set(card) | set(prev) if k not in keep and card.get(k) != prev.get(k))
    result = Result(
        ticker, "ok", path, changed, card["flags"], card["verdict_check_due"],
        card["verdict_check_reasons"], warnings + notes, worst=card["worst_days"],
    )
    if yahoo.error:
        result.warnings.append(yahoo.error)
    if apply:
        ensure_private_target(dirs.cards_dir)
        dirs.cards_dir.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps(card, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        tmp.replace(path)
        result.written = True
    return result


def stale_cards(dirs: Dirs, skip: set[str], today: dt.date) -> list[tuple[str, int]]:
    """Cards not refreshed this run whose as_of is older than 7 days."""
    out = []
    if not dirs.cards_dir.is_dir():
        return out
    for path in sorted(dirs.cards_dir.glob("*.json")):
        if path.name.startswith("_") or path.stem in skip:
            continue
        try:
            as_of = _iso_or_none(json.loads(path.read_text(encoding="utf-8")).get("as_of"))
        except (OSError, ValueError):
            continue
        age = (today - as_of).days if as_of else None
        if age is None or age > STALE_AFTER_DAYS:
            out.append((path.stem, -1 if age is None else age))
    return out


def format_result(result: Result, apply: bool) -> str:
    if result.status == "error":
        return f"{result.ticker}: ERROR {result.detail}"
    verb = "wrote" if result.written else ("would write" if not apply else "no write")
    lines = [
        f"{result.ticker}: {verb} {result.path}",
        f"  flags: {', '.join(result.flags) or 'none'}"
        + ("  (NOT eligible for the new-name slot)" if BLOCKING_FLAGS & set(result.flags) else ""),
        f"  verdict_check_due: {result.due}" + (f"  because: {'; '.join(result.reasons[-3:])}" if result.reasons else ""),
        f"  changed: {', '.join(result.changed) or 'nothing'}",
    ]
    unexplained = sum(1 for w in result.worst if w["status"] == cd.REASON_NOT_FOUND)
    lines.append(f"  worst days: {len(result.worst)} listed, {unexplained} with reason not found")
    for warning in result.warnings:
        lines.append(f"  note: {warning}")
    return "\n".join(lines)


def run(
    tickers: list[str] | None,
    *,
    apply: bool,
    offline: bool,
    dirs: Dirs,
    today: dt.date,
    now: dt.datetime,
    http_get: HttpGet | None = None,
    out=print,
) -> list[Result]:
    tickers = [t.strip().upper() for t in (tickers or discover_tickers(dirs)) if t.strip()]
    sources = Sources(
        dirs.cache_dir, seed_dir=dirs.seed_dir, offline=offline, write_cache=apply,
        http_get=http_get, now=now,
    )
    now_iso = now.astimezone(dt.timezone.utc).replace(microsecond=0).isoformat()
    out(f"company-card refresh · {'APPLY' if apply else 'DRY RUN'} · {'offline' if offline else 'network allowed'} · cards: {dirs.cards_dir}")
    if dirs.fallback:
        out("  private dataset path is missing: using the gitignored fallback under data/private/")
    results = []
    for ticker in tickers:
        result = refresh_ticker(ticker, dirs, sources, today=today, now_iso=now_iso, apply=apply)
        out(format_result(result, apply))
        results.append(result)
    for name, age in stale_cards(dirs, set(tickers), today):
        out(f"{name}: not refreshed this run, {'no as_of' if age < 0 else f'{age} days old'} (hub treats > 14 days as not eligible)")
    return results


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="python -m app.agent.refresh_cards", description=__doc__.split("\n")[0])
    parser.add_argument("--tickers", help="comma list, e.g. QWBX,QMPX (default: existing cards, else QWBX,QMPX,QMWX,QKRX)")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--apply", action="store_true", help="write cards and the fetch cache")
    mode.add_argument("--dry-run", action="store_true", help="show what would change; write nothing (default)")
    parser.add_argument("--offline", action="store_true", help="use cache only; never touch the network")
    parser.add_argument("--private-dir", help="private dataset folder (default PORTFOLIO_PRIVATE_DIR)")
    parser.add_argument("--cards-dir", help="override the cards folder")
    parser.add_argument("--today", help="override today's date, YYYY-MM-DD (tests)")
    return parser


def main(argv: list[str] | None = None, *, http_get: HttpGet | None = None, now: dt.datetime | None = None) -> int:
    args = build_parser().parse_args(argv)
    now = now or dt.datetime.now(dt.timezone.utc)
    today = dt.date.fromisoformat(args.today) if args.today else dt.date.today()
    dirs = resolve_dirs(args.private_dir, args.cards_dir)
    tickers = args.tickers.split(",") if args.tickers else None
    try:
        results = run(tickers, apply=args.apply, offline=args.offline, dirs=dirs, today=today, now=now, http_get=http_get)
    except ValueError as error:
        print(f"error: {error}", file=sys.stderr)
        return 2
    return 1 if any(r.status == "error" for r in results) else 0


if __name__ == "__main__":
    raise SystemExit(main())
