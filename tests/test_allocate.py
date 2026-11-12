"""Monthly allocation: glide cash floor first, then one eligible add."""

from __future__ import annotations

import pytest

from app.agent import ledger, policy
from app.agent.allocate import (
    build_monthly_plan,
    cash_build_needed,
    eligible_add_cards,
    freeze_monthly_plan,
)
from app.agent.propose import BookContext, MonthlyFunding, add_checks, cash_after_add

NOV = "2026-11"


def _ctx(**over) -> BookContext:
    base = dict(
        stage=0,
        drawdown_pct=-1.0,
        cash_usd=50.0,
        cash_share_pct=1.0,
        book_value_usd=4950.0,
        tranches_this_drawdown=0,
        theme_red_leaders={},
        theme_shares={"UNMAPPED": 10.0},
        theme_tranches_this_drawdown={},
        month=NOV,
    )
    base.update(over)
    return BookContext(**base)


def _card(**over) -> dict:
    card = {
        "key": "alpha/ZZA",
        "symbol": "ZZA",
        "broker": "alpha",
        "theme": "UNMAPPED",
        "value_usd": 100.0,
        "weight_pct": 2.0,
        "price": {
            "under_high_pct": -25.0,
            "window_label": "52-week high",
            "age_days": 1,
            "last_close": 10.0,
        },
        "last_tranche": {"date": "2026-09-01", "source": "buy ticket", "days_since": 45},
        "theme_weight": {"label": "Unmapped", "before_pct": 10.0, "after_pct": 12.0},
        "add_cap_weight": {"label": "Unmapped", "before_pct": 10.0, "after_pct": 12.0, "combined": False},
        "position_after_pct": 3.0,
        "thesis": {"break": False, "expired": False, "reason": "", "written": ""},
        "current": True,
        "research": None,
    }
    for k, v in over.items():
        if isinstance(v, dict) and isinstance(card.get(k), dict):
            card[k] = {**card[k], **v}
        else:
            card[k] = v
    return card


# ---------- glide floor ----------

@pytest.mark.parametrize(
    ("month", "floor"),
    [
        ("2026-10", 2.0),  # before the start month: starting floor
        ("2026-11", 2.0),
        ("2026-12", 2.5),
        ("2027-01", 3.0),
        ("2027-04", 4.5),
        ("2027-05", 5.0),
        ("2027-06", 5.0),
        ("2030-01", 5.0),
    ],
)
def test_floor_for_month(month, floor):
    assert policy.floor_for(month) == floor


def test_floor_never_above_the_end_line():
    for year in range(2026, 2036):
        for mon in range(1, 13):
            assert policy.floor_for(f"{year}-{mon:02d}") <= policy.CASH_FLOOR_END_PCT == 5.0


def test_first_month_builds_cash_to_two_percent():
    # 50 cash on a 4,950 book; the 100 budget joins the book: 2% of 5,100 = 102 target.
    ctx = _ctx(cash_usd=50.0, book_value_usd=4950.0)
    assert cash_build_needed(ctx, budget_usd=100.0) == 52.0
    plan = build_monthly_plan({"alpha/ZZA": _card()}, ctx, budget_usd=100.0, month=NOV)
    assert plan.floor_pct == 2.0
    assert plan.kind == "monthly"
    assert plan.lines[0].kind == "cash_build"
    assert plan.lines[0].symbol == "CASH"
    assert plan.lines[0].usd == plan.cash_build_usd == 52.0
    assert plan.lines[0].broker == "alpha"  # where the next buy happens
    assert plan.lines[0].action == "deposit"
    assert "into cash" not in plan.sentence and "to cash at" in plan.sentence
    # The rest goes to one named holding, funded from new money (no deadlock).
    add = [l for l in plan.lines if l.kind == "add"]
    assert len(add) == 1 and add[0].symbol == "ZZA" and add[0].usd == 48.0
    assert plan.allocated_usd == 100.0


def test_cash_build_takes_the_whole_budget_when_far_below_the_floor():
    ctx = _ctx(cash_usd=0.0, book_value_usd=10000.0)
    plan = build_monthly_plan({"alpha/ZZA": _card()}, ctx, budget_usd=100.0, month=NOV)
    assert plan.cash_build_usd == 100.0
    assert [l.kind for l in plan.lines] == ["cash_build"]
    assert plan.lines[0].broker_label


def test_floor_rises_each_month_so_the_build_continues():
    ctx = _ctx(cash_usd=0.0, book_value_usd=5000.0)
    nov = cash_build_needed(ctx, month="2026-11", budget_usd=100.0)
    dec = cash_build_needed(ctx, month="2026-12", budget_usd=100.0)
    assert dec > nov
    assert cash_build_needed(ctx, month="2030-01", budget_usd=100.0) == pytest.approx(0.05 * 5100, abs=0.01)


def test_no_cash_build_once_the_month_floor_is_met():
    ctx = _ctx(cash_usd=1000.0, book_value_usd=4000.0, cash_share_pct=20.0)
    assert cash_build_needed(ctx, budget_usd=100.0, month="2027-06") == 0.0


# ---------- funding modes ----------

def test_monthly_funding_does_not_subtract_the_tranche_from_cash():
    ctx = _ctx(cash_usd=102.0, book_value_usd=4898.0)  # exactly 2.04% of 5,000
    funding = MonthlyFunding(month=NOV, floor_pct=2.0, budget_usd=100.0, cash_build_usd=0.0)
    # Monthly: cash stock untouched, budget joins the book: 102 / 5,100 = 2.0%.
    assert cash_after_add(ctx, funding) == 2.0
    # Drawdown tranche: the 100 comes out of cash.
    assert cash_after_add(ctx) == pytest.approx(0.04, abs=0.01)


def test_monthly_buy_passes_when_cash_is_just_above_the_floor_without_a_100_cushion():
    # Old behaviour needed cash > floor + 100; the plan must still buy here.
    ctx = _ctx(cash_usd=110.0, book_value_usd=4890.0, cash_share_pct=2.2)
    plan = build_monthly_plan({"alpha/ZZA": _card()}, ctx, budget_usd=100.0, month=NOV)
    assert plan.cash_build_usd == 0.0
    assert plan.lines and plan.lines[0].kind == "add"


def test_drawdown_tranche_keeps_the_stage_and_full_floor_checks():
    checks = add_checks(_card(), _ctx(stage=0, cash_usd=1000.0, book_value_usd=4000.0))
    assert not checks["stage_eligible"]["pass"]
    assert "dip_reference" in checks and "tranche_limit" in checks
    assert checks["cash_floor_after"]["line"] == policy.CASH_FLOOR


def test_monthly_checks_drop_the_drawdown_only_gates():
    funding = MonthlyFunding(month=NOV, floor_pct=2.0, budget_usd=100.0, cash_build_usd=0.0)
    checks = add_checks(_card(), _ctx(), funding)
    for key in ("stage_eligible", "dip_reference", "tranche_limit", "theme_tranche_limit"):
        assert key not in checks
    assert "thesis_check_clear" in checks and "research_flags_clear" in checks


# ---------- wording ----------

def test_add_line_does_not_overclaim_every_check():
    ctx = _ctx(cash_usd=1000.0, book_value_usd=4000.0, cash_share_pct=20.0)
    plan = build_monthly_plan({"alpha/ZZA": _card()}, ctx, budget_usd=100.0, month=NOV)
    reason = plan.lines[0].reason
    assert "every buy check passes" not in reason
    assert "drawdown-stage check does not apply" in reason
    assert "stays as cash above the floor and carries" not in plan.sentence  # fully allocated


def test_leftover_says_what_happens_to_it():
    ctx = _ctx(cash_usd=1000.0, book_value_usd=4000.0, cash_share_pct=20.0)
    plan = build_monthly_plan({"alpha/ZZA": _card()}, ctx, budget_usd=150.0, month=NOV)
    assert plan.leftover_usd == 50.0
    assert "$50 stays as cash above the floor and carries to next month" in plan.sentence


def test_stage_zero_note_explains_no_dip_buy():
    plan = build_monthly_plan({}, _ctx(stage=0, drawdown_pct=-2.1), budget_usd=100.0, month=NOV)
    assert "No dip-buy can fire at stage 0" in plan.stage_note


# ---------- ranking and eligible set ----------

def _funding(**over):
    base = dict(month=NOV, floor_pct=2.0, budget_usd=100.0, cash_build_usd=0.0)
    base.update(over)
    return MonthlyFunding(**base)


def _rich_ctx():
    return _ctx(cash_usd=1000.0, book_value_usd=4000.0, cash_share_pct=20.0)


def test_ranking_is_lowest_weight_not_deepest_dip():
    deep_big = _card(key="alpha/BIG", symbol="BIG", weight_pct=4.0, price={"under_high_pct": -50.0})
    shallow_small = _card(key="alpha/SML", symbol="SML", weight_pct=1.5, price={"under_high_pct": -21.0})
    cards = {c["key"]: c for c in (deep_big, shallow_small)}
    ranked = eligible_add_cards(cards, _rich_ctx(), _funding())
    assert [c["symbol"] for c in ranked] == ["SML", "BIG"]


def test_dip_depth_only_breaks_a_weight_tie():
    a = _card(key="alpha/AAA", symbol="AAA", weight_pct=2.0, price={"under_high_pct": -22.0})
    b = _card(key="alpha/BBB", symbol="BBB", weight_pct=2.0, price={"under_high_pct": -40.0})
    ranked = eligible_add_cards({"a": a, "b": b}, _rich_ctx(), _funding())
    assert [c["symbol"] for c in ranked] == ["BBB", "AAA"]


def test_name_needs_no_dip_to_be_eligible():
    flat = _card(price={"under_high_pct": -1.0})
    assert eligible_add_cards({"a": flat}, _rich_ctx(), _funding())


def test_plan_names_exactly_one_holding():
    cards = {
        f"alpha/Z{i}": _card(key=f"alpha/Z{i}", symbol=f"Z{i}", weight_pct=1.0 + i)
        for i in range(4)
    }
    plan = build_monthly_plan(cards, _rich_ctx(), budget_usd=300.0, month=NOV)
    adds = [l for l in plan.lines if l.kind == "add"]
    assert len(adds) == 1 and adds[0].symbol == "Z0" and adds[0].usd == policy.TRANCHE_USD


@pytest.mark.parametrize(
    "over",
    [
        {"current": False},
        {"thesis": {"break": True, "expired": False, "reason": "x", "written": ""}},
        {"research": {"flags": ["LOSS_MAKING"]}},
        {"research": {"flags": ["share_count_break"]}},
        {"research": {"flags": ["DILUTION"]}},
        {"research": {"flags": ["LEVERAGE"]}},
        {"value_usd": 0.0},  # not held: new names come through the quarterly slot
        {"from_entry_pct": -35.0},  # thesis check pending
        {"thesis": {"break": False, "expired": True, "reason": "", "written": ""}},
    ],
)
def test_ineligible_cards_are_filtered(over):
    assert eligible_add_cards({"a": _card(**over)}, _rich_ctx(), _funding()) == []


def test_eligible_set_respects_position_and_spacing():
    assert eligible_add_cards({"a": _card(position_after_pct=6.5)}, _rich_ctx(), _funding()) == []
    assert eligible_add_cards(
        {"a": _card(last_tranche={"date": "2026-10-20", "source": "x", "days_since": 5})},
        _rich_ctx(),
        _funding(),
    ) == []


# ---------- freeze to the ledger ----------



def test_monthly_plan_is_frozen_once_per_month(tmp_path):
    from datetime import datetime, timezone

    ctx = _rich_ctx()
    now = datetime(2026, 11, 1, 9, 0, tzinfo=timezone.utc)
    calls = []

    def build():
        calls.append(1)
        return build_monthly_plan({"alpha/ZZA": _card()}, ctx, budget_usd=100.0, month=NOV)

    first = freeze_monthly_plan(tmp_path, month=NOV, now=now, persist=True, build=build, ctx=ctx)
    second = freeze_monthly_plan(tmp_path, month=NOV, now=now, persist=True, build=build, ctx=ctx)
    assert first["frozen"] and second["frozen"] and len(calls) == 1
    assert second["lines"] == first["lines"]
    rows = ledger.read_events(tmp_path / ledger.MONTHLY_PLANS_FILE)
    assert len(rows) == 1 and rows[0]["kind"] == "monthly_plan" and rows[0]["month"] == NOV
    assert rows[0]["policy_version"] == policy.POLICY_VERSION
    # A new month builds a new record.
    freeze_monthly_plan(tmp_path, month="2026-12", now=now, persist=True, build=build, ctx=ctx)
    assert len(ledger.read_events(tmp_path / ledger.MONTHLY_PLANS_FILE)) == 2


def test_unpersisted_plan_is_marked_not_frozen(tmp_path):
    from datetime import datetime, timezone

    ctx = _rich_ctx()
    out = freeze_monthly_plan(
        tmp_path,
        month=NOV,
        now=datetime(2026, 11, 1, tzinfo=timezone.utc),
        persist=False,
        build=lambda: build_monthly_plan({}, ctx, month=NOV),
        ctx=ctx,
    )
    assert out["frozen"] is False
    assert not (tmp_path / ledger.MONTHLY_PLANS_FILE).exists()


def test_remaining_budget_goes_to_an_eligible_dip():
    # Cash well above the floor: no cash build, the whole budget goes to one name.
    ctx = _ctx(cash_usd=1000.0, book_value_usd=4000.0, cash_share_pct=20.0)
    assert cash_build_needed(ctx) == 0.0
    plan = build_monthly_plan({"alpha/ZZA": _card()}, ctx, budget_usd=100.0, month=NOV)
    assert plan.cash_build_usd == 0.0
    assert len(plan.lines) == 1
    assert plan.lines[0].kind == "add"
    assert plan.lines[0].symbol == "ZZA"
    assert plan.lines[0].units == 10.0
    assert "ZZA" in plan.sentence


def test_plan_exists_at_stage_zero():
    ctx = _ctx(stage=0, cash_usd=1000.0, book_value_usd=4000.0, cash_share_pct=20.0)
    plan = build_monthly_plan({"alpha/ZZA": _card()}, ctx, budget_usd=100.0, month=NOV)
    assert plan.lines and plan.lines[0].kind == "add"


def test_combined_add_cap_blocks_an_ai_slice():
    ctx = _ctx(cash_usd=1000.0, book_value_usd=4000.0, cash_share_pct=20.0)
    card = _card(
        theme="AI_CAPEX",
        add_cap_weight={
            "label": policy.ADD_CAP_LABEL,
            "after_pct": 31.0,
            "combined": True,
        },
    )
    plan = build_monthly_plan({"alpha/ZZA": card}, ctx, budget_usd=100.0, month=NOV)
    assert plan.lines == []
    assert plan.leftover_usd == 100.0
    assert "carries to next month" in plan.sentence
