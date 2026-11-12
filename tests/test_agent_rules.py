"""The written rules of the paper agent: stages, caps and proposal gates.

Cards and book contexts here are built by hand with invented numbers, so each
test pins one rule.
"""

from __future__ import annotations

import random
from datetime import datetime, timedelta, timezone

import pytest

from app.agent import policy
from app.agent.monitors import drawdown_from_high
from app.agent.propose import BookContext, decide_position, telemetry_rows

NOW = datetime(2026, 10, 28, 12, 0, tzinfo=timezone.utc)


def make_card(**over) -> dict:
    card = {
        "key": "alpha/ZZA",
        "symbol": "ZZA",
        "broker": "alpha",
        "broker_label": "Alpha",
        "instrument_class": "Single stock",
        "class_short": "Stock",
        "theme": "UNMAPPED",
        "theme_label": "Unmapped",
        "value_usd": 100.0,
        "cost_usd": 100.0,
        "weight_pct": 2.0,
        "price": {
            "under_high_pct": -25.0,
            "window_label": "52-week high",
            "age_days": 1,
            "last_close": 10.0,
            "last_close_date": "2026-10-27",
            "vol_annual_pct": 20.0,
        },
        "from_entry_pct": -10.0,
        "last_tranche": {"date": "2026-09-01", "source": "buy ticket", "days_since": 45},
        "theme_weight": {"label": "Unmapped", "before_pct": 10.0, "after_pct": 12.0},
        "position_after_pct": 3.0,
        "research": None,
        "thesis": {"break": False, "reason": "", "written": ""},
        "current": True,
        "as_of": "2026-10-27",
    }
    for key, value in over.items():
        if isinstance(value, dict) and isinstance(card.get(key), dict):
            card[key] = {**card[key], **value}
        else:
            card[key] = value
    return card


def make_ctx(**over) -> BookContext:
    base = dict(
        stage=2,
        drawdown_pct=-12.0,
        cash_usd=1000.0,
        cash_share_pct=16.7,
        book_value_usd=5000.0,
        tranches_this_drawdown=0,
        theme_red_leaders={},
        theme_shares={"UNMAPPED": 10.0},
        theme_tranches_this_drawdown={},
    )
    base.update(over)
    return BookContext(**base)


# ---------- stages ----------

@pytest.mark.parametrize(
    ("drawdown", "stage"),
    [(None, 0), (0.0, 0), (-4.99, 0), (-5.0, 1), (-9.99, 1), (-10.0, 2), (-19.99, 2), (-20.0, 3), (-45.0, 3)],
)
def test_stage_lines(drawdown, stage):
    assert policy.stage_for(drawdown) == stage


def test_drawdown_is_measured_from_the_running_high():
    points = [("2026-01-01", 100.0), ("2026-01-02", 120.0), ("2026-01-03", 90.0), ("2026-01-04", 108.0)]
    dd = drawdown_from_high(points)
    assert dd["high_date"] == "2026-01-02"
    assert dd["drawdown_pct"] == pytest.approx(-10.0)
    assert policy.stage_for(dd["drawdown_pct"]) == 2
    assert dd["n_days"] == 3


def test_drawdown_at_a_new_high_is_zero():
    dd = drawdown_from_high([("2026-01-01", 100.0), ("2026-01-02", 101.0)])
    assert dd["drawdown_pct"] == 0.0
    assert drawdown_from_high([])["drawdown_pct"] is None


# ---------- adds ----------

def test_add_tranche_when_every_check_passes():
    p = decide_position(make_card(), make_ctx(), NOW)
    assert p.action == "add_tranche"
    assert p.size_usd == policy.TRANCHE_USD == 100.0
    assert all(c["pass"] for c in p.checks.values())
    assert "25.0% under its 52-week high" in p.reason
    assert p.status == "proposed"
    assert datetime.fromisoformat(p.expires) - datetime.fromisoformat(p.created) == timedelta(hours=24)


def test_cash_below_the_floor_blocks_the_add():
    # 300 of cash on a 5,000 book: after a 100 tranche, cash is 200 / 5,300 = 3.8%.
    p = decide_position(make_card(), make_ctx(cash_usd=300.0), NOW)
    assert p.action == "hold"
    assert p.size_usd == 0.0
    assert p.checks["cash_floor_after"]["pass"] is False
    assert p.checks["cash_floor_after"]["measured"] == pytest.approx(3.77, abs=0.01)
    assert "5% floor" in p.reason


def test_unrecorded_cash_blocks_the_add():
    p = decide_position(make_card(), make_ctx(cash_usd=None, cash_share_pct=None), NOW)
    assert p.action == "hold"
    assert "cash is not recorded" in p.reason


def test_a_tranche_inside_thirty_days_blocks_the_add():
    p = decide_position(make_card(last_tranche={"days_since": 29}), make_ctx(), NOW)
    assert p.action == "hold"
    assert p.checks["tranche_spacing"]["pass"] is False
    assert "29 days ago" in p.reason
    ok = decide_position(make_card(last_tranche={"days_since": 30}), make_ctx(), NOW)
    assert ok.action == "add_tranche"


def test_an_unknown_last_tranche_blocks_the_add():
    p = decide_position(make_card(last_tranche={"date": "", "source": "not recorded", "days_since": None}), make_ctx(), NOW)
    assert p.action == "hold"
    assert p.checks["tranche_spacing"]["pass"] is False
    assert "no date recorded" in p.reason


def test_a_theme_over_its_cap_after_the_add_blocks_it():
    p = decide_position(
        make_card(
            theme_weight={"after_pct": 30.4},
            add_cap_weight={"label": "Unmapped", "after_pct": 30.4, "combined": False},
        ),
        make_ctx(),
        NOW,
    )
    assert p.action == "hold"
    assert p.checks["theme_cap_after"]["pass"] is False


def test_combined_ai_add_cap_blocks_when_ai_plus_tech_etf_breaches():
    p = decide_position(
        make_card(
            theme="AI_CAPEX",
            theme_weight={"label": "AI capex", "after_pct": 28.0},
            add_cap_weight={
                "label": policy.ADD_CAP_LABEL,
                "after_pct": 31.0,
                "combined": True,
            },
        ),
        make_ctx(),
        NOW,
    )
    assert p.action == "hold"
    assert p.checks["theme_cap_after"]["pass"] is False
    assert policy.ADD_CAP_LABEL in p.checks["theme_cap_after"]["label"]


def test_theme_tranche_limit_blocks_a_second_add_in_the_same_theme():
    p = decide_position(
        make_card(),
        make_ctx(theme_tranches_this_drawdown={"UNMAPPED": 1}),
        NOW,
    )
    assert p.action == "hold"
    assert p.checks["theme_tranche_limit"]["pass"] is False


def test_adds_wait_for_stage_two():
    for stage in (0, 1):
        p = decide_position(make_card(), make_ctx(stage=stage), NOW)
        assert p.action == "hold"
        assert p.checks["stage_eligible"]["pass"] is False


def test_tranche_limit_per_drawdown():
    p = decide_position(make_card(), make_ctx(tranches_this_drawdown=policy.MAX_TRANCHES_PER_DRAWDOWN), NOW)
    assert p.action == "hold"
    assert p.checks["tranche_limit"]["pass"] is False


def test_a_stale_evidence_card_blocks_the_add():
    p = decide_position(make_card(current=False, price={"age_days": 30}), make_ctx(), NOW)
    assert p.action == "hold"
    assert p.checks["evidence_current"]["pass"] is False


# ---------- trims and exits ----------

def test_a_fall_alone_never_opens_a_trim():
    # 50% below cost and 8% under its high: no dip line, no cap breach → thesis check, not a trim.
    p = decide_position(make_card(from_entry_pct=-50.0, price={"under_high_pct": -8.0}), make_ctx(), NOW)
    assert p.action == "thesis_check"
    assert p.size_usd == 0.0
    assert "thesis check is due" in p.reason
    assert "trim" not in p.action
    # Mild under-cost (not past the thesis line) still logs do_nothing, never a trim.
    mild = decide_position(make_card(from_entry_pct=-10.0, price={"under_high_pct": -8.0}), make_ctx(), NOW)
    assert mild.action == "do_nothing"
    assert "a fall alone does not open a trim" in mild.reason
    # Even far under its high, a fallen position gets a buy check, never a trim.
    deep = decide_position(make_card(from_entry_pct=-60.0, price={"under_high_pct": -70.0}), make_ctx(cash_usd=0.0), NOW)
    assert deep.action == "hold"


def test_trim_review_only_on_a_written_breach():
    p = decide_position(make_card(weight_pct=7.2, price={"under_high_pct": -2.0}), make_ctx(), NOW)
    assert p.action == "trim_review"
    assert p.size_usd == 0.0
    assert p.checks["position_cap"]["pass"] is False
    assert "7.2% of the book" in p.reason


def test_trims_are_frozen_at_stage_three():
    p = decide_position(make_card(weight_pct=7.2), make_ctx(stage=3), NOW)
    assert p.action == "hold"
    assert p.checks["trims_open"]["pass"] is False
    assert "frozen at stage 3" in p.reason


def test_theme_red_trim_goes_to_the_largest_holder_only():
    ctx = make_ctx(theme_red_leaders={"AI_CAPEX": "alpha/ZZA"}, theme_shares={"AI_CAPEX": 41.0})
    leader = decide_position(make_card(theme="AI_CAPEX", price={"under_high_pct": -3.0}), ctx, NOW)
    assert leader.action == "trim_review"
    other = decide_position(
        make_card(key="alpha/ZZB", symbol="ZZB", theme="AI_CAPEX", price={"under_high_pct": -3.0}), ctx, NOW
    )
    assert other.action == "do_nothing"


def test_a_written_exit_trigger_opens_an_exit_review():
    card = make_card(thesis={"break": True, "reason": "Guidance withdrawn", "written": "2026-10-01"})
    p = decide_position(card, make_ctx(), NOW)
    assert p.action == "exit_review"
    assert p.size_usd == 0.0
    assert "Guidance withdrawn" in p.reason


def test_trim_or_exit_never_appears_without_a_breach_or_trigger():
    rng = random.Random(7)
    for _ in range(400):
        weight = rng.uniform(0.1, 9.0)
        thesis = rng.random() < 0.1
        leader = rng.random() < 0.2
        theme_share = rng.uniform(5.0, 50.0)
        card = make_card(
            weight_pct=weight,
            from_entry_pct=rng.uniform(-90.0, 150.0),
            price={"under_high_pct": rng.uniform(-90.0, 0.0)},
            thesis={"break": thesis, "reason": "x" if thesis else "", "written": ""},
            theme="AI_CAPEX",
        )
        red = theme_share > policy.THEME_RED_PCT and leader
        ctx = make_ctx(
            stage=rng.randint(0, 3),
            cash_usd=rng.choice([None, 0.0, 5000.0]),
            theme_red_leaders={"AI_CAPEX": "alpha/ZZA"} if red else {},
            theme_shares={"AI_CAPEX": theme_share},
        )
        p = decide_position(card, ctx, NOW)
        breach = weight > policy.POSITION_CAP_PCT or red
        if p.action == "trim_review":
            assert breach
        if p.action == "exit_review":
            assert thesis
        assert p.size_usd == (policy.TRANCHE_USD if p.action == "add_tranche" else 0.0)


# ---------- telemetry ----------

def test_blocked_add_logs_each_gate():
    p = decide_position(make_card(), make_ctx(cash_usd=0.0, stage=0), NOW)
    rows = {r["rule"]: r for r in telemetry_rows(p)}
    assert "dip_reference" not in rows  # a trigger, not a gate
    assert rows["cash_floor_after"]["decision"] == "blocked"
    assert rows["stage_eligible"]["decision"] == "blocked"
    assert rows["tranche_spacing"]["decision"] == "allowed"
    assert all(r["action_considered"] == "add_tranche" for r in rows.values())


def test_no_trim_on_fall_is_logged_as_a_block():
    p = decide_position(make_card(from_entry_pct=-40.0, price={"under_high_pct": -5.0}), make_ctx(), NOW)
    rows = telemetry_rows(p)
    assert len(rows) == 1
    assert rows[0]["layer"] == "no_trim_on_fall"
    assert rows[0]["decision"] == "blocked"
    assert rows[0]["measured"] == -40.0
