"""Monthly allocation plan: how to split this month's budget.

Always produces a plan, including at stage 0. New money fills the cash floor
first, and the floor glides up month by month (``policy.floor_for``). The
remainder goes to ONE named holding under the written caps, chosen by lowest
current weight (the book is an equal-weight basket, so "furthest below target"
is the contribution default); dip depth only breaks ties. Nothing here places
an order.

Two funding modes, kept apart on purpose:

- ``monthly``: paid from this month's new money. The drawdown-stage, dip and
  per-drawdown tranche checks do not apply to ordinary months.
- ``drawdown_tranche`` (stage 2+): paid from the reserve; lives in
  ``propose.add_checks`` with ``funding=None``.

The plan is frozen once per month into ``monthly_plans.jsonl`` (kind
``monthly_plan``) so it can later be scored at 30, 90 and 180 days against
hold and dollar-cost-average, and so it does not move with the day's prices.
"""

from __future__ import annotations

import math
from dataclasses import asdict, dataclass, field
from datetime import date
from typing import Callable

from app.agent import ledger, policy
from app.agent.propose import BookContext, MonthlyFunding, add_checks
from app.core.assets_hub import broker_label, cash_position

DEFAULT_BUDGET_USD = 100.0
PLAN_KIND = "monthly"


@dataclass(frozen=True)
class AllocationLine:
    symbol: str
    broker: str
    usd: float
    units: float | None
    reason: str
    kind: str  # "cash_build" | "add"
    broker_label: str = ""
    #: cash_build: "deposit" (new money not yet at the broker) or "hold"
    #: (already recorded there); add: "buy".
    action: str = ""
    cap_after_pct: float | None = None
    cap_label: str = ""


@dataclass(frozen=True)
class MonthlyPlan:
    budget_usd: float
    cash_build_usd: float
    allocated_usd: float
    leftover_usd: float
    lines: list[AllocationLine] = field(default_factory=list)
    sentence: str = ""
    kind: str = PLAN_KIND
    month: str = ""
    floor_pct: float = policy.CASH_FLOOR_START_PCT
    floor_end_pct: float = policy.CASH_FLOOR_END_PCT
    floor_note: str = ""
    stage_note: str = ""
    policy_version: str = policy.POLICY_VERSION
    note: str = (
        "Paper plan only. Nothing places an order; execute by hand in the broker app."
    )

    def to_dict(self) -> dict:
        return asdict(self)


def _units_for(usd: float, last_close: float | None) -> float | None:
    if last_close is None or last_close <= 0:
        return None
    return round(usd / last_close, 4)


def _month_of(ctx: BookContext, month: str | None) -> str:
    if month:
        return month
    if ctx.month:
        return ctx.month
    today = date.today()
    return f"{today.year:04d}-{today.month:02d}"


def cash_build_needed(
    ctx: BookContext,
    floor_pct: float | None = None,
    budget_usd: float = 0.0,
    month: str | None = None,
) -> float:
    """New money needed so recorded cash reaches this month's floor.

    The month's budget joins the book, so the target is
    ``floor * (book + cash + budget)``; with ``budget_usd=0`` this is the
    plain gap against today's book. Rounded up to the cent.
    """
    if ctx.cash_usd is None:
        return 0.0
    if floor_pct is None:
        floor_pct = policy.floor_for(_month_of(ctx, month))
    total = ctx.book_value_usd + ctx.cash_usd + max(0.0, budget_usd)
    if total <= 0:
        return 0.0
    gap = total * (floor_pct / 100.0) - ctx.cash_usd
    if gap <= 0:
        return 0.0
    return math.ceil(gap * 100.0 - 1e-9) / 100.0


def eligible_add_cards(
    cards: dict[str, dict],
    ctx: BookContext,
    funding: MonthlyFunding,
    *,
    check_cash: bool = True,
) -> list[dict]:
    """Cards that pass every monthly buy check, lowest current weight first.

    Eligible set: evidence card current, no written exit trigger, no pending
    thesis check, no blocking research flag, already held (a new name comes
    through the quarterly slot), caps and spacing pass, and (when
    ``check_cash``) cash stays at the month's floor after the cash build.
    Dip depth is not a condition; it only breaks ties in the ranking.
    """
    out = []
    for card in cards.values():
        checks = add_checks(card, ctx, funding)
        if not check_cash:
            checks = {k: v for k, v in checks.items() if k != "cash_floor_after"}
        if all(c["pass"] for c in checks.values()):
            out.append(card)
    out.sort(
        key=lambda c: (
            round(c.get("weight_pct") or 0.0, 2),
            c["price"]["under_high_pct"] if c["price"]["under_high_pct"] is not None else 0.0,
            c["symbol"],
        )
    )
    return out


def _cash_broker(cash_by_broker: list[dict] | None) -> str:
    rows = [r for r in (cash_by_broker or []) if r.get("broker")]
    if not rows:
        return ""
    return max(rows, key=lambda r: r.get("cash_usd") or 0.0)["broker"]


def _stage_note(ctx: BookContext) -> str:
    lines = ", ".join(f"{abs(x):.0f}%" for x in policy.STAGE_LINES_PCT)
    if ctx.stage < policy.MIN_STAGE_FOR_ADD:
        under = f"{abs(ctx.drawdown_pct):.1f}% under its high" if ctx.drawdown_pct is not None else "not measured"
        return (
            f"No dip-buy can fire at stage {ctx.stage}: the book is {under} and staged "
            f"dip-buys start at stage {policy.MIN_STAGE_FOR_ADD} (stage lines at {lines} from the high). "
            "That is the rules working, not the agent being broken."
        )
    return (
        f"The book is at stage {ctx.stage}: staged dip-buys are eligible as separate "
        "drawdown tranches, each held to the full cash floor. The monthly plan below is unchanged."
    )


def build_monthly_plan(
    cards: dict[str, dict],
    ctx: BookContext,
    *,
    budget_usd: float = DEFAULT_BUDGET_USD,
    floor_pct: float | None = None,
    month: str | None = None,
    cash_by_broker: list[dict] | None = None,
    new_money_deposited: bool = False,
) -> MonthlyPlan:
    """Split ``budget_usd``: this month's cash floor first, then one holding."""
    month = _month_of(ctx, month)
    if floor_pct is None:
        floor_pct = policy.floor_for(month)
    budget = round(max(0.0, float(budget_usd)), 2)
    remaining = budget
    lines: list[AllocationLine] = []

    need = cash_build_needed(ctx, floor_pct, budget)
    cash_build = round(min(remaining, need), 2)
    funding = MonthlyFunding(month=month, floor_pct=floor_pct, budget_usd=budget, cash_build_usd=cash_build)

    if cash_build > 0:
        # New money must land somewhere: where the next buy would happen.
        next_buyers = eligible_add_cards(cards, ctx, funding, check_cash=False)
        where = next_buyers[0]["broker"] if next_buyers else _cash_broker(cash_by_broker)
        where_label = broker_label(where) if where else ""
        action = "hold" if new_money_deposited else "deposit"
        verb = "Hold" if action == "hold" else "Deposit"
        at = f" at {where_label}" if where_label else " (broker not chosen: no eligible buy yet)"
        lines.append(
            AllocationLine(
                symbol="CASH",
                broker=where,
                broker_label=where_label,
                usd=cash_build,
                units=None,
                reason=(
                    f"{verb} ${cash_build:.0f} as cash{at}. Floor this month is {floor_pct:.1f}% of the book, "
                    f"rising to {policy.CASH_FLOOR_END_PCT:.0f}%; reaching it takes about ${need:.0f} of new money."
                ),
                kind="cash_build",
                action=action,
            )
        )
        remaining = round(remaining - cash_build, 2)

    if remaining >= 1.0:
        ranked = eligible_add_cards(cards, ctx, funding)
        if ranked:
            card = ranked[0]
            slice_usd = min(remaining, policy.TRANCHE_USD)
            cap = card.get("add_cap_weight") or card["theme_weight"]
            weight = card.get("weight_pct") or 0.0
            tied = [
                c for c in ranked[1:] if abs((c.get("weight_pct") or 0.0) - weight) < 0.05
            ]
            tie_bit = ""
            if tied:
                under = card["price"].get("under_high_pct")
                tie_bit = (
                    f" Tied on weight with {len(tied)} other name{'s' if len(tied) != 1 else ''}; "
                    f"the larger fall from its high ({abs(under):.0f}%) broke the tie."
                    if under is not None
                    else " Tied on weight; no price window to break the tie."
                )
            after = cap.get("after_pct")
            after_bit = (
                f" Cap after: {cap.get('label') or 'its theme'} would be {after:.1f}% of the book, "
                f"under the {policy.THEME_BUY_CAP_PCT:.0f}% line."
                if after is not None
                else ""
            )
            lines.append(
                AllocationLine(
                    symbol=card["symbol"],
                    broker=card["broker"],
                    broker_label=card.get("broker_label") or broker_label(card["broker"]),
                    usd=slice_usd,
                    units=_units_for(slice_usd, card["price"].get("last_close")),
                    reason=(
                        f"Lowest current weight among eligible names ({weight:.1f}% of the book). "
                        "Passes every monthly check (already held, evidence current, no written exit trigger, "
                        "no pending thesis check or blocking flag, caps, spacing, cash floor); "
                        f"the drawdown-stage check does not apply to ordinary months.{after_bit}{tie_bit}"
                    ),
                    kind="add",
                    action="buy",
                    cap_after_pct=after,
                    cap_label=cap.get("label") or "",
                )
            )
            remaining = round(remaining - slice_usd, 2)

    allocated = round(budget - remaining, 2)
    carry = (
        f"${remaining:.0f} stays as cash above the floor and carries to next month"
        if remaining >= 1
        else ""
    )
    if not lines:
        sentence = (
            f"This month's ${budget:.0f} stays as cash above the floor and carries to next month. "
            "No holding cleared the written monthly checks."
        )
    else:
        bits = []
        for line in lines:
            where = f" at {line.broker_label}" if line.broker_label else ""
            if line.kind == "cash_build":
                tag = "hold" if line.action == "hold" else "deposit"
                bits.append(f"${line.usd:.0f} to cash{where} ({tag}, toward the {floor_pct:.1f}% floor)")
            else:
                u = f" (~{line.units} units)" if line.units is not None else ""
                bits.append(f"${line.usd:.0f} into {line.symbol}{where}{u}")
        sentence = f"This month's ${budget:.0f}: " + "; ".join(bits) + "."
        if carry:
            sentence += f" {carry[0].upper()}{carry[1:]}."

    return MonthlyPlan(
        budget_usd=budget,
        cash_build_usd=cash_build,
        allocated_usd=allocated,
        leftover_usd=remaining,
        lines=lines,
        sentence=sentence,
        month=month,
        floor_pct=floor_pct,
        floor_note=(
            f"Cash floor this month {floor_pct:.1f}% of the book, rising to "
            f"{policy.CASH_FLOOR_END_PCT:.0f}% ({policy.CASH_FLOOR_STEP_PCT:g} point a month, filled only from new money)."
        ),
        stage_note=_stage_note(ctx),
    )


def freeze_monthly_plan(
    directory,
    *,
    month: str,
    now,
    persist: bool,
    build: Callable[[], MonthlyPlan],
    ctx: BookContext,
) -> dict:
    """The month's plan as a dict, written to the ledger once (kind ``monthly_plan``).

    The first call in a month builds and appends the record; later calls
    return that frozen record unchanged, so the plan does not move with the
    day's prices and can be scored later. With ``persist`` false (no writable
    ledger) the live plan is returned marked ``frozen: False``.
    """
    path = directory / ledger.MONTHLY_PLANS_FILE
    if persist:
        for rec in reversed(ledger.read_events(path)):
            if rec.get("kind") == "monthly_plan" and rec.get("month") == month and isinstance(rec.get("plan"), dict):
                return {**rec["plan"], "frozen": True, "frozen_at": rec.get("created", "")}
    plan = build().to_dict()
    if not persist:
        return {**plan, "frozen": False, "frozen_at": ""}
    created = ledger.iso(now)
    ledger.append_events(
        path,
        [
            {
                "event": "monthly_plan",
                "kind": "monthly_plan",
                "id": f"mp-{month}",
                "month": month,
                "created": created,
                "policy_version": policy.POLICY_VERSION,
                "inputs": {
                    "stage": ctx.stage,
                    "drawdown_pct": ctx.drawdown_pct,
                    "cash_usd": ctx.cash_usd,
                    "cash_share_pct": ctx.cash_share_pct,
                    "book_value_usd": ctx.book_value_usd,
                    "floor_pct": plan["floor_pct"],
                    "budget_usd": plan["budget_usd"],
                },
                "plan": plan,
            }
        ],
    )
    return {**plan, "frozen": True, "frozen_at": created}


def plan_from_dataset(
    dataset,
    cards: dict[str, dict],
    ctx: BookContext,
    budget_usd: float = DEFAULT_BUDGET_USD,
    month: str | None = None,
) -> MonthlyPlan:
    """Convenience wrapper that re-reads cash from the dataset if needed."""
    cash = cash_position(dataset)
    if ctx.cash_usd is None and cash.get("cash_usd") is not None:
        ctx = BookContext(
            stage=ctx.stage,
            drawdown_pct=ctx.drawdown_pct,
            cash_usd=cash["cash_usd"],
            cash_share_pct=cash["share_pct"],
            book_value_usd=ctx.book_value_usd,
            tranches_this_drawdown=ctx.tranches_this_drawdown,
            theme_red_leaders=ctx.theme_red_leaders,
            theme_shares=ctx.theme_shares,
            theme_tranches_this_drawdown=ctx.theme_tranches_this_drawdown,
            month=ctx.month,
        )
    return build_monthly_plan(
        cards, ctx, budget_usd=budget_usd, month=month, cash_by_broker=cash.get("by_broker") or []
    )
