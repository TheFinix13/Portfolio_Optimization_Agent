"""Synthetic fixtures for the assets hub.

Every ticker, broker and figure below is invented. The private dataset is never read
by the test suite: an autouse fixture points ``PORTFOLIO_PRIVATE_DIR`` at a
temporary directory and clears ``PORTFOLIO_SYNTHETIC`` for every test.
"""

from __future__ import annotations

import csv
import json
from pathlib import Path

import pytest

#: Fake tickers.
FAKE_SYMBOLS = ("ZZA", "ZZB", "ZZLONGTICKERNAME")

HOLDINGS = [
    {
        "broker": "alpha",
        "symbol": "ZZA",
        "units": "1.50000000",
        "cost_basis_usd": "100.00",
        "value_usd": "150.00",
        "gain_usd": "50.00",
        "gain_pct": "50.00",
        "units_source": "statement 2026-09-30",
        "as_of": "2026-10-27",
    },
    {
        "broker": "alpha",
        "symbol": "ZZB",
        "units": "4.00000000",
        "cost_basis_usd": "100.00",
        "value_usd": "80.00",
        "gain_usd": "-20.00",
        "gain_pct": "-20.00",
        "units_source": "purchases (2dp)",
        "as_of": "2026-10-27",
    },
    {
        "broker": "beta",
        "symbol": "QRDX",
        "units": "0.20000000",
        "cost_basis_usd": "50.00",
        "value_usd": "60.00",
        "gain_usd": "10.00",
        "gain_pct": "20.00",
        "units_source": "dividend-band",
        "as_of": "2026-10-27",
    },
    {
        "broker": "beta",
        "symbol": "ZZLONGTICKERNAME",
        "units": "9.00000000",
        "cost_basis_usd": "200.00",
        "value_usd": "100.00",
        "gain_usd": "-100.00",
        "gain_pct": "-50.00",
        "units_source": "statement 2026-09-30",
        "as_of": "2026-10-27",
    },
]

TRANSACTIONS = [
    # Buy dates exist for two of the four holdings.
    ("alpha", "2025-03-05", "BUY", "ZZA", "1.5", "66.6667", "-100.00", "statement"),
    ("beta", "2025-04-10", "BUY", "QRDX", "0.2", "250.0000", "-50.00", "screenshot"),
    ("alpha", "2025-03-01", "DEPOSIT", "", "", "", "120.00", "statement"),
    # Alpha dividend rows carry no symbol; the statement overlay supplies it.
    ("alpha", "2026-01-15", "DIV", "", "", "", "2.00", "statement"),
    ("alpha", "2026-01-15", "DIVNRA", "", "", "", "-0.60", "statement"),
    # Beta dividends arrive with symbol and per-share already set.
    ("beta", "2026-02-10", "DIV", "QRDX", "", "0.2500", "0.30", "screenshot"),
]

TRANSACTION_FIELDS = (
    "broker",
    "date",
    "type",
    "symbol",
    "qty",
    "price",
    "amount_usd",
    "source",
)

CONTRIBUTIONS = [
    {
        "month": "2025-03",
        "cedar_bought": "0.00",
        "cedar_deposits": "120.00",
        "alder_bought_known": "100.00",
    },
    {
        "month": "2025-04",
        "cedar_bought": "50.00",
        "cedar_deposits": "0.00",
        "alder_bought_known": "0.00",
    },
]

STATEMENTS = [
    {
        "file": "fixture__Sep 30, 2025 Statement.pdf",
        "valuation": {
            "beginning": {"period": 0.0, "year": 0.0},
            "deposits": {"period": 120.0, "year": 120.0},
            "dividend_interest": {"period": 0.0, "year": 0.0},
            "withdrawals": {"period": 0.0, "year": 0.0},
            "other_activity": {"period": 0.0, "year": 0.0},
            "net_change": {"period": 1000.0, "year": 1000.0},
            "ending": {"period": 1000.0, "year": 1000.0},
        },
        "holdings": [],
        "activity": [],
        "cash_sweep": 1.0,
        "period": ["September 01, 2025", "September 30, 2025"],
    },
    {
        "file": "fixture__Jan 31, 2026 Statement.pdf",
        "valuation": {
            "beginning": {"period": 1000.0, "year": 1000.0},
            "deposits": {"period": 0.0, "year": 0.0},
            "dividend_interest": {"period": 1.4, "year": 1.4},
            "withdrawals": {"period": 0.0, "year": 0.0},
            "other_activity": {"period": 0.0, "year": 0.0},
            "net_change": {"period": -100.0, "year": -100.0},
            "ending": {"period": 900.0, "year": 900.0},
        },
        "holdings": [],
        "activity": [
            {
                "trade_date": "01/15/2026",
                "settle_date": "01/15/2026",
                "type": "DIV",
                "amount": 2.0,
                "text": "ZZA - ZZA FIXTURE COM - DIV:ZZA(0.5000/sh):TAXCD:A 0 0.00",
            },
            {
                "trade_date": "01/15/2026",
                "settle_date": "01/15/2026",
                "type": "DIVNRA",
                "amount": -0.6,
                "text": (
                    "ZZA - ZZA FIXTURE COM - DIVNRA:ZZA(0.5000/sh):"
                    "NRA withholding @30.00% 0 0.00"
                ),
            },
        ],
        "cash_sweep": 1.4,
        "period": ["January 01, 2026", "January 31, 2026"],
    },
]

DATA_NOTES = """# Data notes (fixture)

## What reconciles
1. **Everything else.** Fine.

## What does NOT reconcile (open)
1. **Fixture cost basis, about 13 dollars.** Some prose with 1,234.56 in it.
2. **Fixture units are estimates** for 7 assets, says the prose.

## Privacy
Nothing real here.
"""


@pytest.fixture(autouse=True)
def _never_read_the_private_dataset(tmp_path, monkeypatch):
    """Point the loader at an empty temp dir unless a test says otherwise."""
    monkeypatch.setenv("PORTFOLIO_PRIVATE_DIR", str(tmp_path / "no-such-dataset"))
    monkeypatch.delenv("PORTFOLIO_SYNTHETIC", raising=False)
    # The agent's proposal ledger goes to the test's temp dir, never the
    # system temp folder or a private folder.
    monkeypatch.setenv("PORTFOLIO_AGENT_DIR", str(tmp_path / "agent-ledger"))


def _write_csv(path: Path, fieldnames, rows) -> None:
    with path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(fieldnames))
        writer.writeheader()
        writer.writerows(rows)


@pytest.fixture
def fixture_dir(tmp_path) -> Path:
    """A complete synthetic dataset directory."""
    dataset_dir = tmp_path / "fixture_dataset"
    dataset_dir.mkdir()
    _write_csv(dataset_dir / "holdings.csv", HOLDINGS[0].keys(), HOLDINGS)
    _write_csv(
        dataset_dir / "transactions.csv",
        TRANSACTION_FIELDS,
        [dict(zip(TRANSACTION_FIELDS, row)) for row in TRANSACTIONS],
    )
    _write_csv(
        dataset_dir / "monthly_contributions.csv",
        CONTRIBUTIONS[0].keys(),
        CONTRIBUTIONS,
    )
    (dataset_dir / "alder_statements.json").write_text(
        json.dumps(STATEMENTS), encoding="utf-8"
    )
    (dataset_dir / "DATA_NOTES.md").write_text(DATA_NOTES, encoding="utf-8")
    return dataset_dir


@pytest.fixture
def dataset(fixture_dir):
    from app.core.private_loader import load_dataset

    return load_dataset(fixture_dir, synthetic=False)


@pytest.fixture
def payload(dataset):
    from app.core.assets_hub import build_hub_payload

    return build_hub_payload(dataset)
