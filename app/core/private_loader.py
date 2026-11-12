"""Read-only loader for the private portfolio dataset.

The dataset lives outside this repository. The directory comes from
``PORTFOLIO_PRIVATE_DIR`` and falls back to a private notes folder under the home directory.
Nothing here writes to that directory, and no value from it is ever written
back into the repo.

Set ``PORTFOLIO_SYNTHETIC=1`` (or pass ``synthetic=True``) to load the
committed synthetic dataset instead. Synthetic mode is what screenshots and
any shared demo must use.
"""

from __future__ import annotations

import csv
import io
import json
import os
import re
from dataclasses import dataclass, field
from datetime import date, datetime
from pathlib import Path

from app.core.local_names import localise, private_file_name

REPO_ROOT = Path(__file__).resolve().parents[2]

DEFAULT_PRIVATE_DIR = Path.home() / "Documents/GitHub/brain-box/life/finance-research/portfolio-breakdown-2026-10"
SYNTHETIC_DIR = REPO_ROOT / "data" / "sample_imports" / "synthetic_hub"

HOLDINGS_FILE = "holdings.csv"
TRANSACTIONS_FILE = "transactions.csv"
CONTRIBUTIONS_FILE = "monthly_contributions.csv"
STATEMENTS_FILE = "alder_statements.json"
CASH_SNAPSHOT_FILE = "cash_snapshot.csv"
DATA_NOTES_FILE = "DATA_NOTES.md"

#: Dividend-ish transaction types. DIVNRA is non-resident withholding and
#: DIVFT is foreign tax; both arrive as negative amounts.
GROSS_DIVIDEND_TYPES = frozenset({"DIV"})
WITHHOLDING_TYPES = frozenset({"DIVNRA", "DIVFT"})
FUNDING_TYPES = frozenset({"DEPOSIT", "JNLC"})

#: Fallback data-quality items, used when the private notes file is absent
#: (synthetic mode). Deliberately carries no figures.
FALLBACK_DATA_QUALITY_ITEMS: tuple[str, ...] = (
    "Synthetic dataset — open items are listed only in the private notes file.",
)

_PER_SHARE_RE = re.compile(r"\((\d+(?:\.\d+)?)/sh\)")
_OPEN_ITEM_RE = re.compile(r"^\d+\.\s+\*\*(.+?)\*\*")
_DIGITS_RE = re.compile(r"\d[\d,.]*")


def _f(value: str | None, default: float = 0.0) -> float:
    if value is None:
        return default
    text = value.strip().replace(",", "")
    if not text:
        return default
    try:
        return float(text)
    except ValueError:
        return default


def _month_of(iso_date: str) -> str:
    return iso_date[:7]


@dataclass(frozen=True)
class Holding:
    broker: str
    symbol: str
    units: float
    cost_basis_usd: float
    value_usd: float
    gain_usd: float
    gain_pct: float
    units_source: str
    as_of: str

    @property
    def units_estimated(self) -> bool:
        """True unless the units came from a broker statement or order email.

        A ``units_source`` that starts with ``statement`` or
        ``broker order email`` is exact. Everything else (purchase
        quantities, a dividend band, a split adjustment) is an estimate
        and the UI must say so.
        """
        source = self.units_source.strip().lower()
        return not (
            source.startswith("statement")
            or source.startswith("broker order email")
        )


@dataclass(frozen=True)
class Transaction:
    broker: str
    date: str
    type: str
    symbol: str
    qty: float | None
    price: float | None
    amount_usd: float
    source: str
    per_share_usd: float | None = None

    @property
    def month(self) -> str:
        return _month_of(self.date)


@dataclass(frozen=True)
class MonthlyContribution:
    month: str
    cedar_bought: float
    cedar_deposits: float
    alder_bought_known: float


@dataclass(frozen=True)
class AlderMonthEnd:
    month: str
    period_end: str
    ending_value_usd: float
    deposits_usd: float
    dividends_usd: float
    net_change_usd: float
    beginning_value_usd: float = 0.0
    withdrawals_usd: float = 0.0
    #: Symbols listed in the statement's holdings table at period end.
    symbols: tuple[str, ...] = ()
    #: Cash sweep balance at period end.
    cash_usd: float = 0.0


@dataclass(frozen=True)
class CashSnapshot:
    """Optional per-broker cash line from ``cash_snapshot.csv``."""

    broker: str
    cash_usd: float
    as_of: str
    label: str = ""


@dataclass
class Dataset:
    holdings: list[Holding] = field(default_factory=list)
    transactions: list[Transaction] = field(default_factory=list)
    contributions: list[MonthlyContribution] = field(default_factory=list)
    alder_month_ends: list[AlderMonthEnd] = field(default_factory=list)
    cash_snapshots: list[CashSnapshot] = field(default_factory=list)
    data_quality_items: list[str] = field(default_factory=list)
    source_dir: Path = SYNTHETIC_DIR
    synthetic: bool = True
    missing_files: list[str] = field(default_factory=list)

    @property
    def as_of(self) -> str:
        dates = {h.as_of for h in self.holdings if h.as_of}
        return max(dates) if dates else ""

    @property
    def brokers(self) -> list[str]:
        return sorted({h.broker for h in self.holdings})


def resolve_private_dir(
    private_dir: str | Path | None = None, synthetic: bool | None = None
) -> tuple[Path, bool]:
    """Return the directory to read and whether it is the synthetic dataset."""
    if synthetic is None:
        synthetic = os.getenv("PORTFOLIO_SYNTHETIC", "").strip().lower() in {
            "1",
            "true",
            "yes",
            "on",
        }
    if synthetic:
        return SYNTHETIC_DIR, True
    if private_dir is not None:
        return Path(private_dir).expanduser(), False
    env_dir = os.getenv("PORTFOLIO_PRIVATE_DIR", "").strip()
    if env_dir:
        return Path(env_dir).expanduser(), False
    return DEFAULT_PRIVATE_DIR, False


def _text(path: Path) -> str:
    return localise(path.read_text(encoding="utf-8"))


def _read_holdings(path: Path) -> list[Holding]:
    with io.StringIO(_text(path), newline="") as handle:
        return [
            Holding(
                broker=row["broker"].strip(),
                symbol=row["symbol"].strip().upper(),
                units=_f(row.get("units")),
                cost_basis_usd=_f(row.get("cost_basis_usd")),
                value_usd=_f(row.get("value_usd")),
                gain_usd=_f(row.get("gain_usd")),
                gain_pct=_f(row.get("gain_pct")),
                units_source=(row.get("units_source") or "").strip(),
                as_of=(row.get("as_of") or "").strip(),
            )
            for row in csv.DictReader(handle)
            if (row.get("symbol") or "").strip()
        ]


def _read_transactions(path: Path) -> list[Transaction]:
    with io.StringIO(_text(path), newline="") as handle:
        rows = list(csv.DictReader(handle))
    out: list[Transaction] = []
    for row in rows:
        iso = (row.get("date") or "").strip()
        if not iso:
            continue
        qty = row.get("qty")
        price = row.get("price")
        out.append(
            Transaction(
                broker=row["broker"].strip(),
                date=iso,
                type=(row.get("type") or "").strip().upper(),
                symbol=(row.get("symbol") or "").strip().upper(),
                qty=_f(qty) if (qty or "").strip() else None,
                price=_f(price) if (price or "").strip() else None,
                amount_usd=_f(row.get("amount_usd")),
                source=(row.get("source") or "").strip(),
                per_share_usd=_f(price) if (price or "").strip() else None,
            )
        )
    return out


def _read_contributions(path: Path) -> list[MonthlyContribution]:
    with io.StringIO(_text(path), newline="") as handle:
        rows = [
            MonthlyContribution(
                month=row["month"].strip(),
                cedar_bought=_f(row.get("cedar_bought")),
                cedar_deposits=_f(row.get("cedar_deposits")),
                alder_bought_known=_f(row.get("alder_bought_known")),
            )
            for row in csv.DictReader(handle)
            if (row.get("month") or "").strip()
        ]
    return sorted(rows, key=lambda r: r.month)


def _parse_statement_date(text: str) -> str:
    """'September 30, 2025' or '09/30/2025' -> ISO date string."""
    text = text.strip()
    for fmt in ("%B %d, %Y", "%m/%d/%Y", "%Y-%m-%d"):
        try:
            return datetime.strptime(text, fmt).date().isoformat()
        except ValueError:
            continue
    return ""


def _read_statements(path: Path) -> tuple[list[AlderMonthEnd], dict]:
    """Month-end records plus a (date, type, amount) -> symbol overlay.

    The transactions file carries no symbol on Alder dividend rows; the
    statement activity lines do, inside their free-text description. The
    overlay lets the hub attribute dividends per asset without retyping any
    amount.
    """
    payload = json.loads(_text(path))
    month_ends: list[AlderMonthEnd] = []
    overlay: dict[tuple[str, str, float], list[tuple[str, float | None]]] = {}

    for entry in payload:
        period = entry.get("period") or ["", ""]
        end_iso = _parse_statement_date(period[-1] if period else "")
        valuation = entry.get("valuation") or {}

        def _period_value(key: str) -> float:
            node = valuation.get(key) or {}
            return _f(str(node.get("period", 0.0)))

        if end_iso:
            symbols = tuple(
                sorted(
                    {
                        str(item.get("symbol", "")).strip().upper()
                        for item in entry.get("holdings") or []
                        if str(item.get("symbol", "")).strip()
                    }
                )
            )
            month_ends.append(
                AlderMonthEnd(
                    month=_month_of(end_iso),
                    period_end=end_iso,
                    ending_value_usd=_period_value("ending"),
                    deposits_usd=_period_value("deposits"),
                    dividends_usd=_period_value("dividend_interest"),
                    net_change_usd=_period_value("net_change"),
                    beginning_value_usd=_period_value("beginning"),
                    withdrawals_usd=_period_value("withdrawals"),
                    symbols=symbols,
                    cash_usd=_f(str(entry.get("cash_sweep", 0.0))),
                )
            )

        for activity in entry.get("activity") or []:
            iso = _parse_statement_date(str(activity.get("trade_date", "")))
            text = str(activity.get("text", ""))
            symbol = text.split(" - ")[0].strip().upper()
            if not re.fullmatch(r"[A-Z]{1,5}", symbol):
                symbol = ""
            match = _PER_SHARE_RE.search(text)
            per_share = float(match.group(1)) if match else None
            key = (
                iso,
                str(activity.get("type", "")).strip().upper(),
                round(_f(str(activity.get("amount", 0.0))), 2),
            )
            overlay.setdefault(key, []).append((symbol, per_share))

    month_ends.sort(key=lambda m: m.period_end)
    return month_ends, overlay


def _apply_symbol_overlay(
    transactions: list[Transaction], overlay: dict
) -> list[Transaction]:
    """Fill in missing symbols / per-share figures from the statement overlay."""
    if not overlay:
        return transactions
    pools = {key: list(values) for key, values in overlay.items()}
    out: list[Transaction] = []
    for tx in transactions:
        if tx.symbol and tx.per_share_usd is not None:
            out.append(tx)
            continue
        key = (tx.date, tx.type, round(tx.amount_usd, 2))
        pool = pools.get(key)
        if not pool:
            out.append(tx)
            continue
        symbol, per_share = pool.pop(0)
        out.append(
            Transaction(
                broker=tx.broker,
                date=tx.date,
                type=tx.type,
                symbol=tx.symbol or symbol,
                qty=tx.qty,
                price=tx.price,
                amount_usd=tx.amount_usd,
                source=tx.source,
                per_share_usd=(
                    tx.per_share_usd if tx.per_share_usd is not None else per_share
                ),
            )
        )
    return out


def _read_cash_snapshots(path: Path) -> list[CashSnapshot]:
    """Optional per-broker cash lines. Absent file means empty list."""
    with io.StringIO(_text(path), newline="") as handle:
        rows = []
        for row in csv.DictReader(handle):
            broker = (row.get("broker") or "").strip()
            if not broker:
                continue
            rows.append(
                CashSnapshot(
                    broker=broker,
                    cash_usd=_f(row.get("cash_usd")),
                    as_of=(row.get("as_of") or "").strip(),
                    label=(row.get("label") or "").strip(),
                )
            )
    return rows


def _read_data_quality_items(path: Path) -> list[str]:
    """Open-item titles from the private notes, with every figure scrubbed.

    Only the bold title of each numbered open item is taken, and any digit
    group inside it is replaced, so the card can never surface a balance.
    """
    items: list[str] = []
    in_section = False
    for line in path.read_text(encoding="utf-8").splitlines():
        if line.startswith("## "):
            in_section = "does not reconcile" in line.lower()
            continue
        if not in_section:
            continue
        match = _OPEN_ITEM_RE.match(line.strip())
        if match:
            title = _DIGITS_RE.sub("\u2026", match.group(1)).strip().rstrip(".")
            items.append(title)
    return items


def load_dataset(
    private_dir: str | Path | None = None, synthetic: bool | None = None
) -> Dataset:
    """Load the dataset read-only. Missing files degrade, they do not raise."""
    source_dir, is_synthetic = resolve_private_dir(private_dir, synthetic)
    dataset = Dataset(source_dir=source_dir, synthetic=is_synthetic)

    holdings_path = source_dir / HOLDINGS_FILE
    if holdings_path.exists():
        dataset.holdings = _read_holdings(holdings_path)
    else:
        dataset.missing_files.append(HOLDINGS_FILE)

    transactions_path = source_dir / TRANSACTIONS_FILE
    transactions: list[Transaction] = []
    if transactions_path.exists():
        transactions = _read_transactions(transactions_path)
    else:
        dataset.missing_files.append(TRANSACTIONS_FILE)

    contributions_path = source_dir / CONTRIBUTIONS_FILE
    if contributions_path.exists():
        dataset.contributions = _read_contributions(contributions_path)
    else:
        dataset.missing_files.append(CONTRIBUTIONS_FILE)

    statements_path = source_dir / STATEMENTS_FILE
    if not statements_path.exists():
        statements_path = source_dir / private_file_name(STATEMENTS_FILE)
    overlay: dict = {}
    if statements_path.exists():
        dataset.alder_month_ends, overlay = _read_statements(statements_path)
    else:
        dataset.missing_files.append(STATEMENTS_FILE)

    dataset.transactions = _apply_symbol_overlay(transactions, overlay)

    cash_path = source_dir / CASH_SNAPSHOT_FILE
    if cash_path.exists():
        dataset.cash_snapshots = _read_cash_snapshots(cash_path)

    notes_path = source_dir / DATA_NOTES_FILE
    if notes_path.exists():
        dataset.data_quality_items = _read_data_quality_items(notes_path)
    if not dataset.data_quality_items:
        dataset.data_quality_items = list(FALLBACK_DATA_QUALITY_ITEMS)

    return dataset


def first_buy_dates(transactions: list[Transaction]) -> dict[tuple[str, str], str]:
    """Earliest BUY date per (broker, symbol). Absent key means date unknown."""
    out: dict[tuple[str, str], str] = {}
    for tx in transactions:
        if tx.type != "BUY" or not tx.symbol:
            continue
        key = (tx.broker, tx.symbol)
        if key not in out or tx.date < out[key]:
            out[key] = tx.date
    return out


def statement_first_seen(month_ends: list[AlderMonthEnd]) -> dict[str, str]:
    """Period-end date of the first statement whose holdings list each symbol."""
    out: dict[str, str] = {}
    for record in sorted(month_ends, key=lambda m: m.period_end):
        for symbol in record.symbols:
            out.setdefault(symbol, record.period_end)
    return out


def earliest_statement_month(month_ends: list[AlderMonthEnd]) -> str:
    return month_ends[0].month if month_ends else ""


def months_between(start_month: str, end_month: str) -> list[str]:
    """Inclusive list of 'YYYY-MM' strings."""
    if not start_month or not end_month or start_month > end_month:
        return []
    out: list[str] = []
    year, month = (int(part) for part in start_month.split("-"))
    end_year, end_month_num = (int(part) for part in end_month.split("-"))
    while (year, month) <= (end_year, end_month_num):
        out.append(f"{year:04d}-{month:02d}")
        month += 1
        if month > 12:
            year, month = year + 1, 1
    return out


def today_iso() -> str:
    return date.today().isoformat()
