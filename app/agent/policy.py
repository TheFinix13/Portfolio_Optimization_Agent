"""The written policy the agent enforces, with every number in one place.

Every threshold is a placeholder from the decision log, to be calibrated on
history (decision log section 4, experiment P1) and set by Fiyin. The UI
labels each one "proposed threshold, not calibrated".

Version ``dl-2026-10-v1`` applies Claude's 28 Oct hub review: the add-cap is
tested on AI singles plus tech/growth ETFs combined; at most one tranche per
theme per drawdown (of the three book-wide); unknown last-tranche dates fail
closed as "no date recorded"; unexecuted approvals lapse after five trading
days; names 30% or more below cost (or with certain research flags) get a
non-trade thesis-check prompt; written exit triggers expire after 90 days
unless re-affirmed.

Version ``dl-2026-10-v2`` applies Claude's 29 Oct allocation review: the cash
floor glides from 2.0% (Nov 2026) by 0.5 point a month to 5.0%; the monthly
plan and a drawdown tranche have separate funding checks; the monthly plan
ranks by lowest current weight (dip depth only breaks ties).
"""

from __future__ import annotations

from datetime import date

POLICY_SOURCE = "portfolio-agent-decision-log-2026-10.md"
POLICY_VERSION = "dl-2026-10-v2"
CALIBRATION_NOTE = "proposed threshold, not calibrated"

#: Drawdown of the marked book from its high, in percent (negative).
#: Stage n applies at or below STAGE_LINES_PCT[n - 1].
STAGE_LINES_PCT: tuple[float, float, float] = (-5.0, -10.0, -20.0)
STAGES: tuple[dict, ...] = (
    {"stage": 0, "name": "normal", "does": "Weekly digest only."},
    {"stage": 1, "name": "watch", "does": "Alert; list the buckets and names that drive it; no proposals."},
    {"stage": 2, "name": "review", "does": "Alert and a written review item; staged buys become eligible if every check passes."},
    {"stage": 3, "name": "stress", "does": "Review within 48 hours; trims frozen unless a written exit trigger fired; buys stop at the cash floor."},
)

POSITION_CAP_PCT = 6.0
THEME_AMBER_PCT = 30.0
THEME_RED_PCT = 40.0
#: A buy may not take its theme bucket past this line. The decision log says
#: "below its cap"; the amber line is used so no add lands in an amber bucket.
THEME_BUY_CAP_PCT = THEME_AMBER_PCT
#: Until look-through (P2) exists, the add-cap is tested on these themes
#: combined (AI singles plus tech/growth ETFs), not on AI alone.
ADD_CAP_THEMES: frozenset[str] = frozenset({"AI_CAPEX", "TECH_GROWTH_ETF"})
ADD_CAP_LABEL = "AI singles + tech/growth ETFs"
#: Cash floor glides up from new money only (Claude decision, 29 Oct 2026):
#: START percent of the book in START_MONTH, plus STEP points a month, capped
#: at END. ``CASH_FLOOR`` is the end line (the full floor) and is what a
#: drawdown tranche is held to, since that buy draws on the finished reserve.
CASH_FLOOR_START_PCT = 2.0
CASH_FLOOR_STEP_PCT = 0.5
CASH_FLOOR_END_PCT = 5.0
CASH_FLOOR_START_MONTH = "2026-11"
CASH_FLOOR = CASH_FLOOR_END_PCT


def _month_index(month: str) -> int:
    year, mon = month.split("-")[:2]
    return int(year) * 12 + (int(mon) - 1)


def floor_for(month: str | date | None = None) -> float:
    """Cash floor (percent of the book) for ``month`` ("YYYY-MM", a date, or today).

    Months before the start month use the starting floor; the floor never
    exceeds ``CASH_FLOOR_END_PCT``.
    """
    if month is None:
        month = date.today()
    if isinstance(month, date):
        month = f"{month.year:04d}-{month.month:02d}"
    steps = max(0, _month_index(month) - _month_index(CASH_FLOOR_START_MONTH))
    floor = CASH_FLOOR_START_PCT + CASH_FLOOR_STEP_PCT * steps
    return round(min(CASH_FLOOR_END_PCT, floor), 4)


#: Research flags that keep a name out of the monthly plan's eligible set.
MONTHLY_BLOCKING_FLAGS: frozenset[str] = frozenset(
    {"LOSS_MAKING", "LEVERAGE", "DILUTION", "SHARE_COUNT_BREAK"}
)

TRANCHE_USD = 100.0
TRANCHE_SPACING_DAYS = 30
MAX_TRANCHES_PER_DRAWDOWN = 3
#: Of the three book-wide tranches, at most one may land in the same theme
#: during one drawdown episode (stops doubling down as a theme's share falls).
MAX_TRANCHES_PER_THEME_PER_DRAWDOWN = 1
MIN_STAGE_FOR_ADD = 2
#: Dip reference: price at least this far under its own 52-week high.
DIP_REFERENCE_PCT = -20.0
#: Closes older than this many days mean the evidence card is not current.
EVIDENCE_MAX_AGE_DAYS = 7

PROPOSAL_TTL_HOURS = 24
#: An approved paper add with no matching buy fill lapses after this many
#: trading days, so it stops blocking the name for the spacing window.
APPROVAL_FILL_LAPSE_TRADING_DAYS = 5

#: Non-trade prompt: name is this far (or further) below cost.
THESIS_CHECK_BELOW_QFDX_PCT = -30.0
#: Research flags that also open a thesis-check prompt (non-trade).
THESIS_CHECK_FLAGS: frozenset[str] = frozenset({"LOSS_MAKING", "LEVERAGE", "DILUTION"})
#: Written exit triggers expire this many calendar days after ``written``
#: unless a newer ``reaffirmed`` date is on the trigger.
EXIT_TRIGGER_EXPIRY_DAYS = 90

ACTIONS = (
    "exit_review",
    "trim_review",
    "add_tranche",
    "thesis_check",
    "hold",
    "do_nothing",
)
ACTION_LABELS = {
    "exit_review": "Exit review",
    "trim_review": "Trim review",
    "add_tranche": "Add one tranche",
    "thesis_check": "Thesis check due",
    "hold": "Hold",
    "do_nothing": "Do nothing",
}

#: Short references into the decision log, cited on every proposal.
REFS = {
    "stages": "DL s2 drawdown stages",
    "position_cap": "DL s2 caps: single position 6%",
    "theme_cap": "DL s2 caps: theme bucket amber 30% / red 40%",
    "add_cap_combined": "DL review 28 Oct: add-cap on AI + tech/growth ETFs",
    "cash_floor": "DL s2 caps: cash floor 5%",
    "staged_buys": "DL s2 staged buys 1-4",
    "trims": "DL s2 trims (a)-(c), never because it fell",
    "exit_trigger": "DL s2 trims (b): written exit trigger",
    "thesis_check": "DL review 28 Oct: thesis check due (non-trade)",
    "stage3_freeze": "DL s2 stage 3: trims frozen",
    "do_nothing": "DL s2 principle: do nothing is a logged decision",
    "approval": "DL s3 approve: default deny, 24 h expiry",
}

HARD_RULES = ("No leverage", "No shorting", "No options", "No order endpoint")


def stage_for(drawdown_pct: float | None) -> int:
    """Stage 0-3 for a drawdown from the high (a negative percentage)."""
    if drawdown_pct is None:
        return 0
    stage = 0
    for line in STAGE_LINES_PCT:
        if drawdown_pct <= line:
            stage += 1
    return stage
