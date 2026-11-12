"""Deterministic synthetic dataset for screenshots, demos and manual checks.

The ticker list is the committed theme map plus two deliberately long fake
symbols that exercise the table layout. Every number is generated from a
fixed seed. No figure here comes from the private dataset.

Write it with: ``python3 -m app.core.synthetic_data``
"""

from __future__ import annotations

import csv
import json
import random
from pathlib import Path

from app.core.private_loader import SYNTHETIC_DIR
from app.core.themes import THEME

SEED = 4093

#: Fake tickers with implausible lengths, to prove long names do not break
#: the layout.
LONG_FAKE_SYMBOLS = ("ZZQQLONGNAME", "WXYZ")

STATEMENT_MONTHS = (
    ("2025-09-30", "September 01, 2025", "September 30, 2025"),
    ("2025-12-31", "December 01, 2025", "December 31, 2025"),
    ("2026-01-31", "January 01, 2026", "January 31, 2026"),
    ("2026-02-28", "February 01, 2026", "February 28, 2026"),
    ("2026-03-31", "March 01, 2026", "March 31, 2026"),
    ("2026-04-30", "April 01, 2026", "April 30, 2026"),
    ("2026-05-31", "May 01, 2026", "May 31, 2026"),
    ("2026-06-30", "June 01, 2026", "June 30, 2026"),
    ("2026-07-31", "July 01, 2026", "July 31, 2026"),
    ("2026-08-31", "August 01, 2026", "August 31, 2026"),
    ("2026-09-30", "September 01, 2026", "September 30, 2026"),
)

AS_OF = "2026-10-27"


def _split_symbols() -> tuple[list[str], list[str]]:
    """Single stocks go to the fake Alder book, ETFs to the fake Cedar book."""
    etf_themes = {
        "TECH_GROWTH_ETF",
        "BROAD_US_ETF",
        "DIVIDEND_ETF",
        "INTL_DIV_ETF",
        "INTL_ETF",
        "METALS",
        "COMMODITY_EQUITY",
        "SECTOR_ETF",
    }
    stocks = [s for s, theme in THEME.items() if theme not in etf_themes]
    etfs = [s for s, theme in THEME.items() if theme in etf_themes]
    stocks.append(LONG_FAKE_SYMBOLS[0])
    etfs.append(LONG_FAKE_SYMBOLS[1])
    return stocks, etfs


def _holdings(rng: random.Random, stocks: list[str], etfs: list[str]) -> list[dict]:
    rows: list[dict] = []
    for broker, symbols in (("alder", stocks), ("cedar", etfs)):
        for index, symbol in enumerate(symbols):
            cost = round(rng.uniform(88.0, 112.0), 2)
            value = round(cost * rng.uniform(0.72, 2.1), 2)
            units = round(cost / rng.uniform(20.0, 480.0), 8)
            if broker == "alder":
                source = "statement 2026-09-30"
                if index % 17 == 0:
                    source = "dividend-band"
            else:
                source = "purchases (2dp)"
                if index % 7 == 3:
                    source = "purchases (2dp) ; value implied from day-change"
                elif index % 11 == 5:
                    source = "purchases x2 (2-for-1 split; dividends per share halved)"
            rows.append(
                {
                    "broker": broker,
                    "symbol": symbol,
                    "units": f"{units:.8f}",
                    "cost_basis_usd": f"{cost:.2f}",
                    "value_usd": f"{value:.2f}",
                    "gain_usd": f"{value - cost:.2f}",
                    "gain_pct": f"{(value / cost - 1) * 100:.2f}",
                    "units_source": source,
                    "as_of": AS_OF,
                }
            )
    return rows


def _transactions(
    rng: random.Random, stocks: list[str], etfs: list[str]
) -> tuple[list[dict], dict[str, list[dict]]]:
    rows: list[dict] = []
    activity_by_month: dict[str, list[dict]] = {month: [] for month, _, _ in STATEMENT_MONTHS}

    # Cedar: one buy per ETF, spread across 2025, funded by deposits.
    for index, symbol in enumerate(etfs):
        month = 2 + (index % 11)
        day = 3 + (index % 23)
        iso = f"2025-{month:02d}-{day:02d}"
        amount = round(rng.uniform(95.0, 105.0), 2)
        price = round(rng.uniform(25.0, 300.0), 4)
        rows.append(
            {
                "broker": "cedar",
                "date": iso,
                "type": "BUY",
                "symbol": symbol,
                "qty": f"{amount / price:.8f}",
                "price": f"{price:.4f}",
                "amount_usd": f"{-amount:.2f}",
                "source": "screenshot",
            }
        )
        rows.append(
            {
                "broker": "cedar",
                "date": iso,
                "type": "DEPOSIT",
                "symbol": "",
                "qty": "",
                "price": "",
                "amount_usd": f"{amount + 2:.2f}",
                "source": "screenshot",
            }
        )

    # Cedar dividends carry a per-share figure in the feed.
    for index, symbol in enumerate(etfs):
        for quarter in range(2):
            month = 3 + quarter * 6
            iso = f"2026-{month:02d}-{8 + (index % 15):02d}"
            per_share = round(rng.uniform(0.05, 1.4), 4)
            rows.append(
                {
                    "broker": "cedar",
                    "date": iso,
                    "type": "DIV",
                    "symbol": symbol,
                    "qty": "",
                    "price": f"{per_share:.4f}",
                    "amount_usd": f"{rng.uniform(0.02, 0.9):.2f}",
                    "source": "screenshot",
                }
            )

    # Alder: only a handful of buys are visible in the statements.
    known_buy_symbols = stocks[:8]
    for index, symbol in enumerate(known_buy_symbols):
        month_iso, _, _ = STATEMENT_MONTHS[index % len(STATEMENT_MONTHS)]
        iso = month_iso[:8] + "05"
        amount = round(rng.uniform(95.0, 105.0), 2)
        price = round(rng.uniform(40.0, 420.0), 4)
        row = {
            "broker": "alder",
            "date": iso,
            "type": "BUY",
            "symbol": symbol,
            "qty": f"{amount / price:.8f}",
            "price": f"{price:.4f}",
            "amount_usd": f"{-amount:.2f}",
            "source": "statement",
        }
        rows.append(row)
        activity_by_month[month_iso].append(
            {
                "trade_date": f"{iso[5:7]}/{iso[8:10]}/{iso[:4]}",
                "settle_date": f"{iso[5:7]}/{iso[8:10]}/{iso[:4]}",
                "type": "BUY",
                "amount": -amount,
                "text": f"{symbol} - {symbol} SYNTHETIC COM - BUY",
            }
        )

    # Alder dividends: the CSV has no symbol, the statement text does.
    payers = [s for index, s in enumerate(stocks) if index % 3 == 0]
    for month_iso, _, _ in STATEMENT_MONTHS:
        for index, symbol in enumerate(payers):
            if (index + int(month_iso[5:7])) % 4:
                continue
            day = 2 + (index % 25)
            iso = f"{month_iso[:8]}{day:02d}"
            gross = round(rng.uniform(0.05, 1.2), 2)
            per_share = round(rng.uniform(0.1, 1.8), 4)
            withheld = -round(gross * 0.3, 2)
            for tx_type, amount in (("DIV", gross), ("DIVNRA", withheld)):
                rows.append(
                    {
                        "broker": "alder",
                        "date": iso,
                        "type": tx_type,
                        "symbol": "",
                        "qty": "",
                        "price": "",
                        "amount_usd": f"{amount:.2f}",
                        "source": "statement",
                    }
                )
                suffix = (
                    f"TAXCD:A"
                    if tx_type == "DIV"
                    else "NRA withholding @30.00%"
                )
                activity_by_month[month_iso].append(
                    {
                        "trade_date": f"{iso[5:7]}/{iso[8:10]}/{iso[:4]}",
                        "settle_date": f"{iso[5:7]}/{iso[8:10]}/{iso[:4]}",
                        "type": tx_type,
                        "amount": amount,
                        "text": (
                            f"{symbol} - {symbol} SYNTHETIC COM - "
                            f"{tx_type}:{symbol}({per_share:.4f}/sh):{suffix} 0 0.00"
                        ),
                    }
                )

    # Alder funding journals.
    for month_iso in ("2025-09-30", "2025-12-31"):
        rows.append(
            {
                "broker": "alder",
                "date": month_iso[:8] + "08",
                "type": "JNLC",
                "symbol": "",
                "qty": "",
                "price": "",
                "amount_usd": f"{rng.uniform(100.0, 400.0):.2f}",
                "source": "statement",
            }
        )

    rows.sort(key=lambda r: (r["date"], r["broker"], r["type"]))
    return rows, activity_by_month


def _contributions(rows: list[dict]) -> list[dict]:
    months: dict[str, dict[str, float]] = {}
    for row in rows:
        month = row["date"][:7]
        bucket = months.setdefault(
            month, {"cedar_bought": 0.0, "cedar_deposits": 0.0, "alder_bought_known": 0.0}
        )
        amount = abs(float(row["amount_usd"]))
        if row["broker"] == "cedar" and row["type"] == "BUY":
            bucket["cedar_bought"] += amount
        elif row["broker"] == "cedar" and row["type"] == "DEPOSIT":
            bucket["cedar_deposits"] += amount
        elif row["broker"] == "alder" and row["type"] == "BUY":
            bucket["alder_bought_known"] += amount
    return [
        {
            "month": month,
            "cedar_bought": f"{values['cedar_bought']:.2f}",
            "cedar_deposits": f"{values['cedar_deposits']:.2f}",
            "alder_bought_known": f"{values['alder_bought_known']:.2f}",
        }
        for month, values in sorted(months.items())
    ]


def _first_seen_index(stocks: list[str], transactions: list[dict]) -> dict[str, int]:
    """Statement index at which each Alder stock first appears in holdings.

    A stock with a buy ticket appears from its buy month. Most others are in
    the first statement; a few join later. The long fake symbol never
    appears, so the "not recorded" state is exercised.
    """
    months = [month_iso[:7] for month_iso, _, _ in STATEMENT_MONTHS]
    bought = {
        row["symbol"]: row["date"][:7]
        for row in transactions
        if row["broker"] == "alder" and row["type"] == "BUY"
    }
    out: dict[str, int] = {}
    for index, symbol in enumerate(stocks):
        if symbol in LONG_FAKE_SYMBOLS:
            continue
        if symbol in bought:
            out[symbol] = next((i for i, m in enumerate(months) if m >= bought[symbol]), 0)
        elif index % 9 == 4:
            out[symbol] = 4
        elif index % 5 == 2:
            out[symbol] = 1
        else:
            out[symbol] = 0
    return out


def _statements(
    rng: random.Random,
    activity_by_month: dict[str, list[dict]],
    first_seen: dict[str, int] | None = None,
) -> list[dict]:
    out: list[dict] = []
    value = 3200.0
    first_seen = first_seen or {}
    for month_index, (month_iso, start, end) in enumerate(STATEMENT_MONTHS):
        held = sorted(s for s, i in first_seen.items() if i <= month_index)
        deposits = round(rng.choice([0.0, 0.0, 120.0, 310.0]), 2)
        drift = rng.uniform(-0.09, 0.14)
        beginning = value
        value = round(max(500.0, (value + deposits) * (1 + drift)), 2)
        out.append(
            {
                "file": f"synthetic__{end} Statement.pdf",
                "valuation": {
                    "beginning": {"period": round(beginning, 2), "year": round(beginning, 2)},
                    "deposits": {"period": deposits, "year": deposits},
                    "dividend_interest": {
                        "period": round(rng.uniform(0.5, 9.0), 2),
                        "year": round(rng.uniform(5.0, 40.0), 2),
                    },
                    "withdrawals": {"period": 0.0, "year": 0.0},
                    "other_activity": {"period": 0.0, "year": 0.0},
                    "net_change": {
                        "period": round(value - beginning, 2),
                        "year": round(value - beginning, 2),
                    },
                    "ending": {"period": value, "year": value},
                },
                "holdings": [
                    {"symbol": symbol, "name": f"{symbol} SYNTHETIC COM"} for symbol in held
                ],
                "activity": activity_by_month.get(month_iso, []),
                "cash_sweep": round(rng.uniform(1.0, 40.0), 2),
                "period": [start, end],
            }
        )
    return out


def generate(dest: Path | None = None) -> Path:
    """Write the synthetic dataset and return its directory."""
    dest = Path(dest) if dest is not None else SYNTHETIC_DIR
    dest.mkdir(parents=True, exist_ok=True)
    rng = random.Random(SEED)
    stocks, etfs = _split_symbols()

    holdings = _holdings(rng, stocks, etfs)
    transactions, activity_by_month = _transactions(rng, stocks, etfs)
    contributions = _contributions(transactions)
    statements = _statements(
        rng, activity_by_month, _first_seen_index(stocks, transactions)
    )

    _write_csv(dest / "holdings.csv", holdings)
    _write_csv(dest / "transactions.csv", transactions)
    _write_csv(dest / "monthly_contributions.csv", contributions)
    (dest / "alder_statements.json").write_text(
        json.dumps(statements, indent=1), encoding="utf-8"
    )
    (dest / "README.md").write_text(
        "# Synthetic hub dataset\n\n"
        "Generated by `python3 -m app.core.synthetic_data` from a fixed seed.\n"
        "Tickers are the committed theme map plus two fake long symbols; every\n"
        "number is random. Nothing here comes from the private dataset. Used by\n"
        "`PORTFOLIO_SYNTHETIC=1` for screenshots and demos.\n",
        encoding="utf-8",
    )
    return dest


def _write_csv(path: Path, rows: list[dict]) -> None:
    if not rows:
        return
    with path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(rows[0].keys()))
        writer.writeheader()
        writer.writerows(rows)


if __name__ == "__main__":
    print(f"wrote synthetic dataset to {generate()}")
