"""Typed proposals: exactly one per held position, under the written rules.

Order of rules for a position (first that fires wins):

1. A written exit trigger is on file -> ``exit_review``.
2. A written cap is breached (position over its line, or the position is the
   largest in a theme bucket past its red line) -> ``trim_review``; at stage 3
   trims are frozen, so the same breach gives ``hold``.
3. The price is at least the dip reference under its 52-week high -> an add
   is considered. Every buy check passing gives ``add_tranche`` of one
   tranche; any check failing gives ``hold`` with the blocking checks named.
4. Nothing fires -> ``do_nothing``, with the numbers that did not fire.

A fall in price is never a trim or exit reason on its own. Nothing here sends
an order: a proposal is a ledger line, and so is an approval.
"""

from __future__ import annotations

import hashlib
from dataclasses import asdict, dataclass, field
from datetime import date, datetime, timedelta

from app.agent import ledger, policy
from app.agent.evidence import build_evidence, card_key
from app.agent.monitors import build_monitors
from app.core.assets_hub import build_assets
from app.core.private_loader import Dataset

PAPER_FRAME = "Paper decisions. Nothing here places an order; execution is manual in the broker app."
DECISION_NOTE = "Paper decision recorded. Nothing was sent to a broker; manual execution in the broker app."

#: Checks that gate an add, in the order they are read.
ADD_GATES = (
    "dip_reference",
    "evidence_current",
    "thesis_intact",
    "stage_eligible",
    "cash_floor_after",
    "theme_cap_after",
    "position_cap_after",
    "tranche_spacing",
    "tranche_limit",
    "theme_tranche_limit",
)
#: Telemetry layer for each check (E013: what each safety layer blocked).
LAYERS = {
    "dip_reference": "dip_reference",
    "evidence_current": "evidence_card",
    "thesis_intact": "thesis",
    "stage_eligible": "drawdown_stage",
    "cash_floor_after": "cash_floor",
    "theme_cap_after": "theme_cap",
    "position_cap_after": "position_cap",
    "tranche_spacing": "tranche_spacing",
    "tranche_limit": "drawdown_tranche_limit",
    "theme_tranche_limit": "theme_tranche_limit",
    "held_position": "evidence_card",
    "thesis_check_clear": "thesis",
    "research_flags_clear": "evidence_card",
    "position_cap": "position_cap",
    "theme_red": "theme_cap",
    "trims_open": "drawdown_stage",
}


@dataclass
class Proposal:
    id: str
    symbol: str
    broker: str
    action: str
    size_usd: float
    checks: dict[str, dict]
    reason: str
    policy_refs: list[str]
    created: str
    expires: str
    status: str = "proposed"
    considered: str = ""
    policy_version: str = policy.POLICY_VERSION
    evidence: dict = field(default_factory=dict)
    decision: str | None = None
    decided_at: str | None = None

    def to_dict(self) -> dict:
        return asdict(self)


@dataclass(frozen=True)
class BookContext:
    stage: int
    drawdown_pct: float | None
    cash_usd: float | None
    cash_share_pct: float | None
    book_value_usd: float
    tranches_this_drawdown: int
    #: theme -> card key of its largest holder, only for buckets past red.
    theme_red_leaders: dict[str, str] = field(default_factory=dict)
    theme_shares: dict[str, float] = field(default_factory=dict)
    #: theme -> count of buy/approved-add tranches since the book high.
    theme_tranches_this_drawdown: dict[str, int] = field(default_factory=dict)
    #: Plan month "YYYY-MM" (sets the glide cash floor); None means today.
    month: str | None = None


@dataclass(frozen=True)
class MonthlyFunding:
    """How a monthly-plan buy is funded: this month's new money, not the reserve."""

    month: str
    floor_pct: float
    budget_usd: float
    cash_build_usd: float


def _check(label: str, passed: bool, measured, line, unit: str = "%") -> dict:
    return {"label": label, "pass": bool(passed), "measured": measured, "line": line, "unit": unit}


def _pct(value: float | None) -> str:
    return "not measured" if value is None else f"{value:.1f}%"


def cash_after_add(ctx: BookContext, funding: MonthlyFunding | None = None) -> float | None:
    """Cash share (percent) after a buy, under one of two funding modes.

    Drawdown tranche (``funding`` is None, stage 2+): the tranche is paid from
    the reserve, so cash after = (cash - tranche) / (book + cash).

    Monthly plan: the buy is paid from this month's new money, so the cash
    stock is untouched; cash after = (cash + this month's cash build) /
    (book + cash + budget), because the budget joins the book this month.
    """
    if ctx.cash_usd is None:
        return None
    total = ctx.book_value_usd + ctx.cash_usd
    if funding is None:
        return round((ctx.cash_usd - policy.TRANCHE_USD) / total * 100.0, 2) if total else None
    total += funding.budget_usd
    return round((ctx.cash_usd + funding.cash_build_usd) / total * 100.0, 2) if total else None


#: Checks that belong to a drawdown episode, not to an ordinary month.
_DRAWDOWN_ONLY = ("dip_reference", "stage_eligible", "tranche_limit", "theme_tranche_limit")


def add_checks(card: dict, ctx: BookContext, funding: MonthlyFunding | None = None) -> dict[str, dict]:
    """Buy checks for one card.

    ``funding=None`` is the drawdown tranche (kind ``drawdown_tranche``). With a
    ``MonthlyFunding`` it is the monthly plan (kind ``monthly``): the stage,
    dip and per-drawdown tranche checks do not apply, the cash check uses the
    glide floor for the month, and two eligibility checks are added (no
    pending thesis check, no blocking research flag).
    """
    checks = _all_add_checks(card, ctx, funding)
    if funding is None:
        return checks
    flags = {str(f).upper() for f in ((card.get("research") or {}).get("flags") or [])}
    blocking = sorted(flags & policy.MONTHLY_BLOCKING_FLAGS)
    out = {k: v for k, v in checks.items() if k not in _DRAWDOWN_ONLY}
    out["held_position"] = _check(
        "Already held (a new name enters through the quarterly slot, not the monthly plan)",
        (card.get("value_usd") or 0.0) > 0,
        card.get("value_usd"),
        None,
        "",
    )
    out["thesis_check_clear"] = _check("No thesis check pending", not thesis_check_due(card), None, None, "")
    out["research_flags_clear"] = _check(
        "No loss-making, leverage, dilution or share-count flag", not blocking, ", ".join(blocking) or None, None, ""
    )
    return out


def _all_add_checks(card: dict, ctx: BookContext, funding: MonthlyFunding | None) -> dict[str, dict]:
    under = card["price"]["under_high_pct"]
    days = card["last_tranche"]["days_since"]
    cash_after = cash_after_add(ctx, funding)
    floor = policy.CASH_FLOOR if funding is None else funding.floor_pct
    add_cap = card.get("add_cap_weight") or card["theme_weight"]
    theme_after = add_cap["after_pct"]
    pos_after = card["position_after_pct"]
    theme_tranches = ctx.theme_tranches_this_drawdown.get(card["theme"], 0)
    cap_label = add_cap.get("label") or "theme"
    return {
        "dip_reference": _check(
            f"Price {abs(policy.DIP_REFERENCE_PCT):.0f}% or more under its {card['price']['window_label']}",
            under is not None and under <= policy.DIP_REFERENCE_PCT,
            under,
            policy.DIP_REFERENCE_PCT,
        ),
        "evidence_current": _check(
            "Evidence card current",
            card["current"],
            card["price"]["age_days"],
            policy.EVIDENCE_MAX_AGE_DAYS,
            "days old",
        ),
        "thesis_intact": _check("No written exit trigger", not card["thesis"]["break"], None, None, ""),
        "stage_eligible": _check(
            f"Book at stage {policy.MIN_STAGE_FOR_ADD} or deeper",
            ctx.stage >= policy.MIN_STAGE_FOR_ADD,
            ctx.stage,
            policy.MIN_STAGE_FOR_ADD,
            "stage",
        ),
        "cash_floor_after": _check(
            f"Cash at or above {floor:g}% after the tranche"
            if funding is None
            else f"Cash at or above this month's {floor:.1f}% floor after this month's cash build",
            cash_after is not None and cash_after >= floor,
            cash_after,
            floor,
        ),
        "theme_cap_after": _check(
            f"{cap_label} at or under {policy.THEME_BUY_CAP_PCT:.0f}% after the tranche",
            theme_after is not None and theme_after <= policy.THEME_BUY_CAP_PCT,
            theme_after,
            policy.THEME_BUY_CAP_PCT,
        ),
        "position_cap_after": _check(
            f"Position at or under {policy.POSITION_CAP_PCT:.0f}% after the tranche",
            pos_after is not None and pos_after <= policy.POSITION_CAP_PCT,
            pos_after,
            policy.POSITION_CAP_PCT,
        ),
        "tranche_spacing": _check(
            f"{policy.TRANCHE_SPACING_DAYS} days since the last tranche",
            days is not None and days >= policy.TRANCHE_SPACING_DAYS,
            days,
            policy.TRANCHE_SPACING_DAYS,
            "days",
        ),
        "tranche_limit": _check(
            f"Under {policy.MAX_TRANCHES_PER_DRAWDOWN} tranches this drawdown",
            ctx.tranches_this_drawdown < policy.MAX_TRANCHES_PER_DRAWDOWN,
            ctx.tranches_this_drawdown,
            policy.MAX_TRANCHES_PER_DRAWDOWN,
            "tranches",
        ),
        "theme_tranche_limit": _check(
            f"Under {policy.MAX_TRANCHES_PER_THEME_PER_DRAWDOWN} tranche in this theme this drawdown",
            theme_tranches < policy.MAX_TRANCHES_PER_THEME_PER_DRAWDOWN,
            theme_tranches,
            policy.MAX_TRANCHES_PER_THEME_PER_DRAWDOWN,
            "tranches",
        ),
    }


def trim_checks(card: dict, ctx: BookContext) -> dict[str, dict]:
    theme_share = ctx.theme_shares.get(card["theme"])
    leads_red = ctx.theme_red_leaders.get(card["theme"]) == card["key"]
    return {
        "position_cap": _check(
            f"Position within the {policy.POSITION_CAP_PCT:.0f}% line",
            card["weight_pct"] <= policy.POSITION_CAP_PCT,
            card["weight_pct"],
            policy.POSITION_CAP_PCT,
        ),
        "theme_red": _check(
            f"Theme within the {policy.THEME_RED_PCT:.0f}% red line"
            + (" (largest holder)" if leads_red else ""),
            not leads_red,
            theme_share,
            policy.THEME_RED_PCT,
        ),
    }


def _failed_words(checks: dict[str, dict]) -> str:
    parts = []
    for key, c in checks.items():
        if c["pass"]:
            continue
        m = c["measured"]
        if key == "stage_eligible":
            parts.append(f"the book is at stage {m} and buys need stage {c['line']}")
        elif key == "cash_floor_after":
            if m is None:
                parts.append("cash is not recorded")
            elif m < 0:
                # Cash cannot go negative; say the tranche exceeds recorded cash.
                parts.append(
                    f"the tranche exceeds recorded cash (would leave about {abs(m):.1f}% short of zero "
                    f"against the {c['line']:.0f}% floor)"
                )
            else:
                parts.append(
                    f"cash after the tranche would be {m:.1f}% against the {c['line']:.0f}% floor"
                )
        elif key == "theme_cap_after":
            parts.append(f"its theme would be {_pct(m)} against the {c['line']:.0f}% line")
        elif key == "position_cap_after":
            parts.append(f"the position would be {_pct(m)} against the {c['line']:.0f}% line")
        elif key == "tranche_spacing":
            parts.append("no date recorded" if m is None else f"the last tranche was {m} days ago")
        elif key == "tranche_limit":
            parts.append(f"{m} tranches already went in this drawdown")
        elif key == "theme_tranche_limit":
            parts.append(f"{m} tranche already went into this theme this drawdown")
        elif key == "evidence_current":
            parts.append("the evidence card is not current")
        elif key == "thesis_intact":
            parts.append("a written exit trigger is on file")
    if not parts:
        return ""
    return parts[0] if len(parts) == 1 else ", ".join(parts[:-1]) + " and " + parts[-1]


def _snapshot(card: dict, ctx: BookContext) -> dict:
    """The data the proposal used, stored with it in the ledger."""
    return {
        "as_of": card["as_of"],
        "weight_pct": card["weight_pct"],
        "from_entry_pct": card["from_entry_pct"],
        "under_high_pct": card["price"]["under_high_pct"],
        "window_label": card["price"]["window_label"],
        "last_close": card["price"]["last_close"],
        "last_close_date": card["price"]["last_close_date"],
        "vol_annual_pct": card["price"]["vol_annual_pct"],
        "theme": card["theme"],
        "theme_before_pct": card["theme_weight"]["before_pct"],
        "theme_after_pct": card["theme_weight"]["after_pct"],
        "last_tranche_days": card["last_tranche"]["days_since"],
        "stage": ctx.stage,
        "book_drawdown_pct": ctx.drawdown_pct,
        "cash_share_pct": ctx.cash_share_pct,
        "research_tier": (card["research"] or {}).get("tier"),
    }


def thesis_check_due(card: dict) -> bool:
    """Non-trade prompt: deep below cost, flagged research, or an expired trigger."""
    from_entry = card.get("from_entry_pct")
    if from_entry is not None and from_entry <= policy.THESIS_CHECK_BELOW_QFDX_PCT:
        return True
    if card.get("thesis", {}).get("expired"):
        return True
    raw_flags = (card.get("research") or {}).get("flags") or []
    flags = {str(f).upper() for f in raw_flags}
    return bool(flags & policy.THESIS_CHECK_FLAGS)


def decide_position(card: dict, ctx: BookContext, now: datetime) -> Proposal:
    """The one proposal for a position. Pure: reads the card and the book context."""
    sym = card["symbol"]
    under = card["price"]["under_high_pct"]
    weight = card["weight_pct"]
    trims = trim_checks(card, ctx)
    adds = add_checks(card, ctx)
    trim_fired = not (trims["position_cap"]["pass"] and trims["theme_red"]["pass"])

    if card["thesis"]["break"]:
        action, size, considered = "exit_review", 0.0, "exit_review"
        checks = {"thesis_intact": adds["thesis_intact"], **trims}
        written = f" (written {card['thesis']['written']})" if card["thesis"]["written"] else ""
        reason = f"A written exit trigger is on file for {sym}{written}: {card['thesis']['reason'].rstrip('.')}. An exit review is opened; the price move is not the reason."
        refs = [policy.REFS["exit_trigger"], policy.REFS["approval"]]
    elif trim_fired:
        considered = "trim_review"
        frozen = ctx.stage >= 3
        checks = {
            **trims,
            "trims_open": _check("Trims open (book not at stage 3)", not frozen, ctx.stage, 3, "stage"),
        }
        if not trims["position_cap"]["pass"]:
            why = f"{sym} is {weight:.1f}% of the book against the {policy.POSITION_CAP_PCT:.0f}% single-position line"
            refs = [policy.REFS["position_cap"], policy.REFS["trims"]]
        else:
            share = ctx.theme_shares.get(card["theme"])
            why = (
                f"the {card['theme_weight']['label']} bucket is {_pct(share)} of the book against the "
                f"{policy.THEME_RED_PCT:.0f}% red line, and {sym} is its largest holding"
            )
            refs = [policy.REFS["theme_cap"], policy.REFS["trims"]]
        if frozen:
            action, size = "hold", 0.0
            reason = f"{why[0].upper()}{why[1:]}, but trims are frozen at stage 3 without a written exit trigger, so the position is held."
            refs.append(policy.REFS["stage3_freeze"])
        else:
            action, size = "trim_review", 0.0
            reason = f"{why[0].upper()}{why[1:]}, so a trim review is opened; the price move is not the reason."
        refs.append(policy.REFS["approval"])
    elif adds["dip_reference"]["pass"]:
        considered = "add_tranche"
        checks = adds
        if all(c["pass"] for c in adds.values()):
            action, size = "add_tranche", policy.TRANCHE_USD
            reason = (
                f"{sym} is {abs(under):.1f}% under its {card['price']['window_label']}, the book is at stage {ctx.stage}, "
                f"and every buy check passes, so one ${policy.TRANCHE_USD:.0f} tranche is proposed."
            )
        else:
            action, size = "hold", 0.0
            reason = f"{sym} is {abs(under):.1f}% under its {card['price']['window_label']}, but the add is blocked: {_failed_words(adds)}."
        refs = [
            policy.REFS["staged_buys"],
            policy.REFS["stages"],
            policy.REFS["cash_floor"],
            policy.REFS["theme_cap"],
            policy.REFS["add_cap_combined"],
            policy.REFS["approval"],
        ]
    elif thesis_check_due(card):
        action, size, considered = "thesis_check", 0.0, "thesis_check"
        checks = {"dip_reference": adds["dip_reference"], **trims}
        if card.get("thesis", {}).get("expired"):
            why = (
                f"the written exit trigger for {sym} has passed its "
                f"{policy.EXIT_TRIGGER_EXPIRY_DAYS}-day window and needs re-affirming"
            )
        elif card.get("from_entry_pct") is not None and card["from_entry_pct"] <= policy.THESIS_CHECK_BELOW_QFDX_PCT:
            why = (
                f"{sym} is {abs(card['from_entry_pct']):.1f}% below cost "
                f"(the thesis-check line is {abs(policy.THESIS_CHECK_BELOW_QFDX_PCT):.0f}%)"
            )
        else:
            flags = sorted({str(f).upper() for f in ((card.get("research") or {}).get("flags") or [])} & policy.THESIS_CHECK_FLAGS)
            why = f"{sym} carries research flag{'s' if len(flags) != 1 else ''} {', '.join(flags)}"
        reason = (
            f"{why[0].upper()}{why[1:]}, so a thesis check is due. This is not a trade proposal; "
            "write an observable exit condition with a review date, or affirm the hold."
        )
        refs = [policy.REFS["thesis_check"], policy.REFS["exit_trigger"]]
    else:
        action, size, considered = "do_nothing", 0.0, ""
        checks = {"dip_reference": adds["dip_reference"], **trims}
        where = (
            "no price window is available"
            if under is None
            else f"{sym} is {abs(under):.1f}% under its {card['price']['window_label']} (the dip line is {abs(policy.DIP_REFERENCE_PCT):.0f}%)"
        )
        reason = f"No written rule fires: {where} and it is {weight:.1f}% of the book (the line is {policy.POSITION_CAP_PCT:.0f}%)."
        if card["from_entry_pct"] < 0:
            reason += f" It is {abs(card['from_entry_pct']):.1f}% below cost; a fall alone does not open a trim."
        refs = [policy.REFS["do_nothing"], policy.REFS["trims"]]

    created = ledger.iso(now)
    expires = ledger.iso(ledger.expiry(now, policy.PROPOSAL_TTL_HOURS))
    digest = hashlib.sha1(f"{policy.POLICY_VERSION}|{card['key']}|{action}|{created}".encode("utf-8")).hexdigest()[:12]
    return Proposal(
        id=f"p-{digest}",
        symbol=sym,
        broker=card["broker"],
        action=action,
        size_usd=size,
        checks=checks,
        reason=reason,
        policy_refs=refs,
        created=created,
        expires=expires,
        considered=considered,
        evidence=_snapshot(card, ctx),
    )


# ---------- ledger sync ----------

def telemetry_rows(p: Proposal) -> list[dict]:
    """blocked_or_allowed rows for the safety layers that gated this position.

    Triggers (the dip line, a cap breach, a written exit trigger) open an
    action and are not logged as blocks. Gates are: every buy check after the
    dip line fired, the stage-3 trim freeze, and the rule that a fall alone
    does not open a trim (logged for every position below cost with no rule).
    """

    def row(rule: str, layer: str, considered: str, passed: bool, measured, line) -> dict:
        return {
            "event": "check",
            "id": f"{p.id}:{rule}",
            "at": p.created,
            "proposal_id": p.id,
            "subject": f"{p.broker}/{p.symbol}",
            "symbol": p.symbol,
            "action_considered": considered,
            "action_taken": p.action,
            "layer": layer,
            "rule": rule,
            "decision": "allowed" if passed else "blocked",
            "measured": measured,
            "line": line,
        }

    if p.considered == "add_tranche":
        return [
            row(key, LAYERS[key], p.considered, c["pass"], c["measured"], c["line"])
            for key, c in p.checks.items()
            if key != "dip_reference"
        ]
    if p.considered == "trim_review":
        c = p.checks["trims_open"]
        return [row("trims_open", LAYERS["trims_open"], p.considered, c["pass"], c["measured"], c["line"])]
    if p.considered == "exit_review":
        return [row("exit_trigger", "thesis", p.considered, True, None, None)]
    if p.action in ("do_nothing", "thesis_check") and (p.evidence.get("from_entry_pct") or 0) < 0:
        return [row("fall_is_not_a_trim", "no_trim_on_fall", "trim_review", False, p.evidence["from_entry_pct"], None)]
    return []


def sync(directory, proposals: list[Proposal], now: datetime, persist: bool = True) -> list[dict]:
    """Reuse a live matching proposal per position, else append the new one."""
    path = directory / ledger.PROPOSALS_FILE
    folded = ledger.fold(ledger.read_events(path), now) if persist else {}
    latest: dict[str, dict] = {}
    for record in sorted(folded.values(), key=lambda r: r["created"]):
        latest[card_key(record["broker"], record["symbol"])] = record
    out, new_events, checks = [], [], []
    for p in proposals:
        prev = latest.get(card_key(p.broker, p.symbol))
        live = prev and prev["status"] != "expired" and now < ledger.parse(prev["expires"])
        if live and prev["action"] == p.action and prev["size_usd"] == p.size_usd:
            out.append(prev)
            continue
        record = p.to_dict()
        out.append(record)
        new_events.append({"event": "proposed", **{k: v for k, v in record.items() if k not in ("status", "decision", "decided_at")}})
        checks.extend(telemetry_rows(p))
    if persist:
        ledger.append_events(path, new_events)
        ledger.append_events(directory / ledger.TELEMETRY_FILE, checks)
    return out


def record_decision(dataset: Dataset, proposal_id: str, decision: str, now: datetime | None = None) -> dict:
    """Append an approve or deny. Raises KeyError (unknown id) or ValueError (not open)."""
    if decision not in ("approve", "deny"):
        raise ValueError("decision must be approve or deny")
    now = now or ledger.now_utc()
    directory = ledger.ledger_dir(dataset)
    path = directory / ledger.PROPOSALS_FILE
    folded = ledger.fold(ledger.read_events(path), now)
    record = folded.get(proposal_id)
    if record is None:
        raise KeyError(proposal_id)
    if record["status"] != "proposed":
        raise ValueError(f"proposal is already {record['status']}")
    decided_at = ledger.iso(now)
    ledger.append_events(path, [{"event": "decided", "id": proposal_id, "decision": decision, "decided_at": decided_at}])
    record.update(decision=decision, decided_at=decided_at, status="approved" if decision == "approve" else "denied")
    return {**record, "note": DECISION_NOTE}


# ---------- orchestration ----------

def _trading_days_between(start: date, end: date) -> int:
    """Inclusive weekday count from start to end (0 if end < start)."""
    if end < start:
        return 0
    days = 0
    cur = start
    while cur <= end:
        if cur.weekday() < 5:
            days += 1
        cur += timedelta(days=1)
    return days


def _fill_after_approval(dataset: Dataset, broker: str, symbol: str, approved_day: str) -> bool:
    return any(
        tx.type == "BUY"
        and tx.broker == broker
        and tx.symbol == symbol
        and tx.date >= approved_day
        for tx in dataset.transactions
    )


def approved_adds(
    folded: dict[str, dict],
    dataset: Dataset | None = None,
    today: date | None = None,
) -> dict[str, str]:
    """Latest approved paper-add date per position, dropping lapsed unfilled ones."""
    today = today or date.today()
    out: dict[str, str] = {}
    for r in folded.values():
        if r["action"] != "add_tranche" or r["status"] != "approved":
            continue
        key = card_key(r["broker"], r["symbol"])
        day = (r["decided_at"] or r["created"])[:10]
        if dataset is not None:
            try:
                approved_on = date.fromisoformat(day)
            except ValueError:
                approved_on = today
            filled = _fill_after_approval(dataset, r["broker"], r["symbol"], day)
            if (
                not filled
                and _trading_days_between(approved_on, today)
                > policy.APPROVAL_FILL_LAPSE_TRADING_DAYS
            ):
                continue
        out[key] = max(out.get(key, ""), day)
    return out


def book_context(dataset: Dataset, cards: dict[str, dict], monitors: dict, approved: dict[str, str]) -> BookContext:
    from app.core.themes import theme_for

    high_date = monitors["stage"]["high_date"]
    tranches = 0
    theme_tranches: dict[str, int] = {}
    if high_date:
        for tx in dataset.transactions:
            if tx.type != "BUY" or not tx.symbol or tx.date <= high_date:
                continue
            tranches += 1
            theme = theme_for(tx.symbol)
            theme_tranches[theme] = theme_tranches.get(theme, 0) + 1
        for key, day in approved.items():
            if day <= high_date:
                continue
            tranches += 1
            # key is "broker/SYMBOL"
            symbol = key.split("/", 1)[-1]
            theme = theme_for(symbol)
            theme_tranches[theme] = theme_tranches.get(theme, 0) + 1
    shares = {t["theme"]: t["share_pct"] for t in monitors["themes"]}
    leaders = {
        t["theme"]: card_key(t["largest"]["broker"], t["largest"]["symbol"])
        for t in monitors["themes"]
        if t["level"] == "red"
    }
    cash = monitors["cash"]
    return BookContext(
        stage=monitors["stage"]["value"],
        drawdown_pct=monitors["stage"]["drawdown_pct"],
        cash_usd=cash["cash_usd"],
        cash_share_pct=cash["share_pct"],
        book_value_usd=sum(c["value_usd"] for c in cards.values()),
        tranches_this_drawdown=tranches,
        theme_red_leaders=leaders,
        theme_shares=shares,
        theme_tranches_this_drawdown=theme_tranches,
    )


ACTION_ORDER = {a: i for i, a in enumerate(policy.ACTIONS)}


def build_decisions(
    dataset: Dataset,
    *,
    now: datetime | None = None,
    fetcher=None,
    histories=None,
    persist: bool = True,
) -> dict:
    """Current proposals and monitor states; new proposals are appended to the ledger."""
    from app.agent.score import score_ledger  # local: score imports this module's ledger helpers

    now = now or ledger.now_utc()
    directory = ledger.ledger_dir(dataset)
    persist = persist and bool(dataset.holdings) and ledger.writable(directory, dataset)
    folded = ledger.fold(ledger.read_events(directory / ledger.PROPOSALS_FILE), now) if persist else {}
    approved = approved_adds(folded, dataset=dataset, today=now.date())

    assets = build_assets(dataset)
    cards, histories = build_evidence(
        dataset, assets=assets, histories=histories, fetcher=fetcher, today=now.date(), approved_tranches=approved
    )
    monitors = build_monitors(dataset, assets=assets, histories=histories)
    ctx = book_context(dataset, cards, monitors, approved)
    proposals = [decide_position(card, ctx, now) for card in cards.values()]
    records = sync(directory, proposals, now, persist=persist)
    weight = {k: c["weight_pct"] for k, c in cards.items()}
    records.sort(key=lambda r: (ACTION_ORDER.get(r["action"], 9), -weight.get(card_key(r["broker"], r["symbol"]), 0.0)))
    for r in records:
        r["action_label"] = policy.ACTION_LABELS[r["action"]]
        c = cards.get(card_key(r["broker"], r["symbol"]))
        r["broker_label"] = c["broker_label"] if c else r["broker"]
        r["class_short"] = c["class_short"] if c else ""

    counts = {a: sum(1 for r in records if r["action"] == a) for a in policy.ACTIONS}
    scoring = score_ledger(dataset, histories=histories, now=now, persist=persist)
    from app.agent.allocate import DEFAULT_BUDGET_USD, build_monthly_plan, freeze_monthly_plan

    month = now.strftime("%Y-%m")
    monthly = freeze_monthly_plan(
        directory,
        month=month,
        now=now,
        persist=persist,
        build=lambda: build_monthly_plan(
            cards,
            ctx,
            budget_usd=DEFAULT_BUDGET_USD,
            month=month,
            cash_by_broker=monitors["cash"].get("by_broker") or [],
        ),
        ctx=ctx,
    )
    return {
        "frame": PAPER_FRAME,
        "as_of": dataset.as_of,
        "synthetic": dataset.synthetic,
        "generated_at": ledger.iso(now),
        "ledger": {"where": ledger_label(dataset), "persisted": persist, "file": ledger.PROPOSALS_FILE},
        "monitors": monitors,
        "proposals": records,
        "counts": counts,
        "monthly_plan": monthly,
        "policy": {
            "source": policy.POLICY_SOURCE,
            "version": policy.POLICY_VERSION,
            "calibration_note": policy.CALIBRATION_NOTE,
            "tranche_usd": policy.TRANCHE_USD,
            "ttl_hours": policy.PROPOSAL_TTL_HOURS,
            "hard_rules": list(policy.HARD_RULES),
        },
        "scoring": scoring,
    }


def ledger_label(dataset: Dataset) -> str:
    return ledger.ledger_label(dataset)
