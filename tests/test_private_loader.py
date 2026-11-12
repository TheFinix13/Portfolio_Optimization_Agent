"""Loader behaviour, including the privacy guards."""

from __future__ import annotations

import re
from pathlib import Path

from app.core import private_loader
from app.core.private_loader import (
    DEFAULT_PRIVATE_DIR,
    REPO_ROOT,
    SYNTHETIC_DIR,
    first_buy_dates,
    load_dataset,
    months_between,
    resolve_private_dir,
)


def test_default_private_dir_is_outside_the_repo():
    assert not str(DEFAULT_PRIVATE_DIR).startswith(str(REPO_ROOT))


def test_env_var_overrides_the_default(monkeypatch):
    monkeypatch.setenv("PORTFOLIO_PRIVATE_DIR", "/tmp/elsewhere")
    resolved, synthetic = resolve_private_dir()
    assert resolved == Path("/tmp/elsewhere")
    assert synthetic is False


def test_synthetic_env_var_wins_over_the_private_dir(monkeypatch):
    monkeypatch.setenv("PORTFOLIO_PRIVATE_DIR", "/tmp/elsewhere")
    monkeypatch.setenv("PORTFOLIO_SYNTHETIC", "1")
    resolved, synthetic = resolve_private_dir()
    assert resolved == SYNTHETIC_DIR
    assert synthetic is True


def test_missing_directory_degrades_instead_of_raising():
    dataset = load_dataset(Path("/tmp/definitely-not-here"), synthetic=False)
    assert dataset.holdings == []
    assert set(dataset.missing_files) == {
        "holdings.csv",
        "transactions.csv",
        "monthly_contributions.csv",
        "alder_statements.json",
    }
    assert dataset.data_quality_items == list(
        private_loader.FALLBACK_DATA_QUALITY_ITEMS
    )


def test_holdings_parse_and_estimate_flag(dataset):
    assert len(dataset.holdings) == 4
    flags = {h.symbol: h.units_estimated for h in dataset.holdings}
    assert flags == {
        "ZZA": False,
        "ZZB": True,
        "QRDX": True,
        "ZZLONGTICKERNAME": False,
    }


def test_broker_order_email_units_are_exact():
    from app.core.private_loader import Holding

    holding = Holding(
        broker="cedar",
        symbol="ZZX",
        units=1.0,
        cost_basis_usd=10.0,
        value_usd=11.0,
        gain_usd=1.0,
        gain_pct=10.0,
        units_source="broker order email (exact fill 2025-04-10)",
        as_of="2026-10-27",
    )
    assert holding.units_estimated is False


def test_statement_overlay_fills_missing_symbols_and_per_share(dataset):
    dividends = [tx for tx in dataset.transactions if tx.type in ("DIV", "DIVNRA")]
    assert all(tx.symbol for tx in dividends)
    gross = next(tx for tx in dividends if tx.broker == "alpha" and tx.type == "DIV")
    assert gross.symbol == "ZZA"
    assert gross.per_share_usd == 0.5
    beta = next(tx for tx in dividends if tx.broker == "beta")
    assert beta.per_share_usd == 0.25


def test_buy_dates_exist_only_where_a_buy_was_recorded(dataset):
    dates = first_buy_dates(dataset.transactions)
    assert dates == {("alpha", "ZZA"): "2025-03-05", ("beta", "QRDX"): "2025-04-10"}
    assert ("alpha", "ZZB") not in dates


def test_month_ends_are_sorted_and_carry_period_values(dataset):
    months = dataset.alder_month_ends
    assert [m.month for m in months] == ["2025-09", "2026-01"]
    assert months[0].ending_value_usd == 1000.0
    assert months[1].ending_value_usd == 900.0


def test_data_quality_titles_carry_no_figures(dataset):
    items = dataset.data_quality_items
    assert len(items) == 2
    assert all(not re.search(r"\d", item) for item in items), items
    assert items[0].startswith("Fixture cost basis")


def test_contributions_are_sorted(dataset):
    assert [c.month for c in dataset.contributions] == ["2025-03", "2025-04"]
    assert dataset.contributions[0].cedar_deposits == 120.0


def test_dataset_metadata(dataset):
    assert dataset.as_of == "2026-10-27"
    assert dataset.brokers == ["alpha", "beta"]
    assert dataset.synthetic is False


def test_months_between_is_inclusive_and_crosses_years():
    assert months_between("2025-11", "2026-02") == [
        "2025-11",
        "2025-12",
        "2026-01",
        "2026-02",
    ]
    assert months_between("2026-02", "2026-01") == []
    assert months_between("", "2026-01") == []
