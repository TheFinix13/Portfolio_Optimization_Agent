"""Aggregation behaviour and the honest-framing contract."""

from __future__ import annotations

from pathlib import Path

from app.core.assets_hub import FRAMING, RISK_HARD_RULES, build_drawdown, resolve_entry
from app.core.private_loader import AlderMonthEnd, statement_first_seen
from app.core.themes import THEME, theme_for, theme_label


def test_totals_are_derived_from_the_rows(payload):
    totals = payload["overview"]["totals"]
    assert totals["cost_usd"] == 450.0
    assert totals["value_usd"] == 390.0
    assert totals["gain_usd"] == -60.0
    assert totals["gain_pct"] == -13.33
    assert totals["positions"] == 4


def test_split_by_broker(payload):
    rows = {row["broker"]: row for row in payload["overview"]["by_broker"]}
    assert rows["alpha"]["value_usd"] == 230.0
    assert rows["alpha"]["positions"] == 2
    assert rows["beta"]["cost_usd"] == 250.0
    assert round(sum(row["share_pct"] for row in rows.values())) == 100


def test_theme_lens_lives_on_risk_only(payload):
    assert "by_theme" not in payload["overview"]
    rows = {row["theme"]: row for row in payload["risk"]["theme_shares"]}
    assert rows["METALS"]["value_usd"] == 60.0
    assert rows["UNMAPPED"]["positions"] == 3
    assert rows["METALS"]["label"] == "Metals"


def test_overview_groups_by_instrument_class(payload):
    rows = {row["class"]: row for row in payload["overview"]["by_class"]}
    assert rows["Commodity ETP"]["value_usd"] == 60.0
    assert rows["Unclassified"]["positions"] == 3
    order = [row["class"] for row in payload["overview"]["by_class"]]
    assert order == ["Commodity ETP", "Unclassified"]


def test_theme_map_matches_the_private_analysis_shape():
    assert theme_for("QVFX") == "AI_CAPEX"
    assert theme_for("qrdx") == "METALS"
    assert theme_for("NOTATICKER") == "UNMAPPED"
    assert theme_label("AI_CAPEX") == "AI capex"
    assert len(THEME) == 56


def test_drawdown_is_measured_against_a_running_peak(dataset):
    points = build_drawdown(dataset)
    assert [p["drawdown_pct"] for p in points] == [0.0, -10.0]
    assert points[1]["peak_usd"] == 1000.0


def test_asset_rows_mark_estimates_and_entry_sources(payload):
    rows = {row["symbol"]: row for row in payload["assets"]["rows"]}
    assert "before_label" not in payload["assets"]
    assert rows["ZZA"]["entry_date"] == "2025-03-05"
    assert rows["ZZA"]["entry_source"] == "buy_ticket"
    assert rows["ZZA"]["entry_source_label"] == "buy ticket"
    assert rows["ZZA"]["buy_tickets"] == 1
    assert rows["ZZB"]["entry_date"] == ""
    assert rows["ZZB"]["entry_source"] == "unknown"
    assert rows["ZZB"]["units_estimated"] is True
    assert rows["ZZB"]["units_source"] == "purchases (2dp)"
    assert payload["assets"]["entry_counts"] == {
        "buy_ticket": 2,
        "statement_first_seen": 0,
        "unknown": 2,
    }
    assert rows["QRDX"]["instrument_class"] == "Commodity ETP"
    assert rows["QRDX"]["class_short"] == "Commodity ETP"


def _month_end(period_end: str, symbols: tuple[str, ...]) -> AlderMonthEnd:
    return AlderMonthEnd(
        month=period_end[:7],
        period_end=period_end,
        ending_value_usd=0.0,
        deposits_usd=0.0,
        dividends_usd=0.0,
        net_change_usd=0.0,
        symbols=symbols,
    )


def test_statement_first_seen_takes_the_earliest_statement():
    seen = statement_first_seen(
        [
            _month_end("2025-12-31", ("ZZA", "ZZC")),
            _month_end("2025-09-30", ("ZZA",)),
        ]
    )
    assert seen == {"ZZA": "2025-09-30", "ZZC": "2025-12-31"}


def test_entry_prefers_buy_ticket_then_first_seen_then_nothing():
    tickets = {("alder", "ZZA"): "2025-03-05"}
    seen = {"ZZA": "2025-09-30", "ZZB": "2025-03-31"}
    assert resolve_entry("alder", "ZZA", tickets, seen) == {
        "date": "2025-03-05",
        "source": "buy_ticket",
        "label": "2025-03-05",
    }
    assert resolve_entry("alder", "ZZB", tickets, seen) == {
        "date": "2025-03-31",
        "source": "statement_first_seen",
        "label": "first seen Mar 2025 statement",
    }
    assert resolve_entry("alder", "ZZQ", tickets, seen)["source"] == "unknown"


def test_first_seen_applies_to_alder_only():
    # Only Alder sends statements; a Cedar symbol must not borrow a Alder date.
    assert resolve_entry("cedar", "ZZB", {}, {"ZZB": "2025-03-31"})["source"] == "unknown"


def test_no_view_says_bought_before():
    root = Path(__file__).resolve().parents[1] / "app"
    hits = [
        str(path.relative_to(root))
        for path in root.rglob("*")
        if path.suffix in {".py", ".js", ".css", ".html"}
        and "bought before" in path.read_text(encoding="utf-8").lower()
    ]
    assert hits == []


def test_desk_groups_each_broker_by_class_and_reconciles(payload):
    desk = payload["desk"]
    assert [col["broker"] for col in desk["columns"]] == ["alpha", "beta"]
    rows = payload["assets"]["rows"]
    for col in desk["columns"]:
        mine = [r for r in rows if r["broker"] == col["broker"]]
        assert col["totals"]["value_usd"] == round(sum(r["value_usd"] for r in mine), 2)
        assert col["totals"]["positions"] == len(mine)
        grouped = sum(g["totals"]["value_usd"] for g in col["groups"])
        assert round(grouped, 2) == col["totals"]["value_usd"]
        assert sorted(s for g in col["groups"] for s in g["symbols"]) == sorted(
            r["symbol"] for r in mine
        )
    beta = desk["columns"][1]
    assert [g["class"] for g in beta["groups"]] == ["Commodity ETP", "Unclassified"]
    assert desk["totals"]["value_usd"] == 390.0


def test_asset_rows_are_sorted_by_value_and_weighted(payload):
    rows = payload["assets"]["rows"]
    assert [row["symbol"] for row in rows][0] == "ZZA"
    assert rows[0]["weight_pct"] == 38.46
    assert round(sum(row["weight_pct"] for row in rows)) == 100


def test_asset_detail_carries_dividend_history(payload):
    rows = {row["symbol"]: row for row in payload["assets"]["rows"]}
    zza = rows["ZZA"]
    assert zza["dividends_gross_usd"] == 2.0
    assert zza["dividends_withheld_usd"] == -0.6
    assert zza["dividends_net_usd"] == 1.4
    per_share = [
        event["per_share_usd"]
        for event in zza["dividend_events"]
        if event["kind"] == "gross"
    ]
    assert per_share == [0.5]
    assert rows["ZZLONGTICKERNAME"]["dividend_events"] == []


def test_timeline_reaches_the_current_snapshot(payload):
    timeline = payload["timeline"]
    assert timeline["months"][0] == "2025-03"
    assert timeline["months"][-1] == "2026-10"
    assert timeline["cumulative_cost"][-1]["cumulative_cost_usd"] == 150.0
    series = {point["series"] for point in timeline["value_points"]}
    assert series == {"alder month-end", "all brokers, current snapshot"}
    snapshot = next(
        point for point in timeline["value_points"] if point["series"].startswith("all")
    )
    assert snapshot["month"] == "2026-10"
    assert snapshot["value_usd"] == 390.0


def test_contribution_bars_show_only_months_with_a_buy(payload):
    months = {
        row["month"]: row["bought_usd"] for row in payload["timeline"]["contributions"]
    }
    assert months["2025-03"] == 100.0
    assert months["2025-04"] == 50.0
    assert months["2025-05"] == 0.0


def test_income_separates_gross_withheld_and_net(payload):
    income = payload["income"]
    assert income["totals"]["gross_usd"] == 2.3
    assert income["totals"]["withheld_usd"] == -0.6
    assert income["totals"]["net_usd"] == 1.7
    assert income["unattributed_usd"] == 0.0
    by_asset = {row["symbol"]: row for row in income["by_asset"]}
    assert by_asset["ZZA"]["net_usd"] == 1.4
    assert by_asset["QRDX"]["last_per_share_usd"] == 0.25
    by_month = {row["month"]: row for row in income["by_month"]}
    assert by_month["2026-01"]["net_usd"] == 1.4
    assert by_month["2026-02"]["gross_usd"] == 0.3


def test_risk_lines_are_reference_only(payload):
    risk = payload["risk"]
    assert all(line["enforced"] is False for line in risk["reference_lines"])
    labels = [line["label"] for line in risk["reference_lines"]]
    assert labels == [
        "Single position",
        "AI-capex bucket (amber)",
        "AI-capex bucket (red)",
        "Cash floor",
    ]
    single = risk["reference_lines"][0]
    assert single["line_pct"] == 6.0
    assert single["observed_pct"] == 38.46
    cash = risk["reference_lines"][-1]
    # Latest fixture sweep is 1.4 against 390 invested: 1.4 / 391.4 = 0.36%.
    assert cash["observed_pct"] == 0.36
    assert cash["breached"] is True
    assert single["breached"] is True
    assert risk["cash"]["scope"] == "Alder sweep as of 2026-01-31"
    assert risk["cash"]["as_of"] == "2026-01-31"
    assert risk["largest_position"]["symbol"] == "ZZA"
    assert list(RISK_HARD_RULES) == risk["hard_rules"]


def test_framing_never_claims_a_monthly_plan():
    text = " ".join(FRAMING.values()).lower()
    assert "not a monthly plan" in text
    assert "monthly $100" not in text
    assert "dollar-cost" not in text
    assert "thirty percent" in text
    assert FRAMING["footer"].startswith("Analysis, not advice")
    assert "not adjusted here" not in FRAMING["corporate_actions"]
    assert "QGWX" in FRAMING["corporate_actions"] and "QTRX" in FRAMING["corporate_actions"]
    assert "bought before" not in text


def test_meta_exposes_estimate_counts_and_framing(payload):
    meta = payload["meta"]
    assert meta["position_count"] == 4
    assert meta["estimated_count"] == 2
    assert meta["estimated_symbols"] == ["QRDX", "ZZB"]
    assert meta["synthetic"] is False
    assert meta["framing"] == FRAMING
