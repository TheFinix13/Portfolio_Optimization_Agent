"""Daily adjusted closes per symbol, from its entry date to today.

Real mode fetches from yfinance (``auto_adjust=True``: closes are adjusted for
splits and dividends, so the QGWX and QTRX splits do not show as drops) and
caches one CSV per symbol under ``<private dir>/price_cache/``. That folder
is outside the repository, so nothing fetched here can be committed.

Synthetic mode never touches the network: each symbol gets a deterministic
path from a seed, tilted so that it ends at the holding's own value-to-cost
ratio and agrees with the gain column on screen.

A failed fetch falls back to the cached file (marked stale) and then to an
empty series with an error string. Nothing here raises on a network error.
"""

from __future__ import annotations

import csv
import math
import random
import time
import warnings
import zlib
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Callable

CACHE_SUBDIR = "price_cache"
#: A cache file younger than this is used without asking the network.
FRESH_SECONDS = 12 * 60 * 60
SYNTHETIC_SEED = 20261028

#: fetcher(symbols, start_iso, end_iso) -> {symbol: [(iso_date, close), ...]}
Fetcher = Callable[[list[str], str, str], dict[str, list[tuple[str, float]]]]


@dataclass
class PriceSeries:
    symbol: str
    dates: list[str] = field(default_factory=list)
    closes: list[float] = field(default_factory=list)
    #: yfinance | cache | cache-stale | synthetic | none
    source: str = "none"
    error: str | None = None

    def since(self, start_iso: str) -> "PriceSeries":
        keep = [i for i, d in enumerate(self.dates) if d >= start_iso]
        return PriceSeries(
            symbol=self.symbol,
            dates=[self.dates[i] for i in keep],
            closes=[self.closes[i] for i in keep],
            source=self.source,
            error=self.error,
        )

    def returns(self) -> dict[str, float]:
        """Simple daily returns keyed by the later date."""
        out: dict[str, float] = {}
        for i in range(1, len(self.closes)):
            prev = self.closes[i - 1]
            if prev:
                out[self.dates[i]] = self.closes[i] / prev - 1.0
        return out


def cache_dir_for(source_dir: Path) -> Path:
    return Path(source_dir) / CACHE_SUBDIR


def _cache_path(cache_dir: Path, symbol: str) -> Path:
    safe = "".join(ch for ch in symbol.upper() if ch.isalnum() or ch in "-.")
    return cache_dir / f"{safe}.csv"


def read_cache(cache_dir: Path, symbol: str) -> PriceSeries | None:
    path = _cache_path(cache_dir, symbol)
    if not path.exists():
        return None
    dates: list[str] = []
    closes: list[float] = []
    with path.open(newline="", encoding="utf-8") as handle:
        for row in csv.DictReader(handle):
            try:
                closes.append(float(row["close"]))
                dates.append(row["date"])
            except (KeyError, ValueError):
                continue
    return PriceSeries(symbol=symbol, dates=dates, closes=closes, source="cache")


def write_cache(cache_dir: Path, symbol: str, points: list[tuple[str, float]]) -> None:
    cache_dir.mkdir(parents=True, exist_ok=True)
    path = _cache_path(cache_dir, symbol)
    tmp = path.with_suffix(".tmp")
    with tmp.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.writer(handle)
        writer.writerow(["date", "close"])
        for iso, close in points:
            writer.writerow([iso, f"{close:.6f}"])
    tmp.replace(path)


def _is_fresh(cache_dir: Path, symbol: str, now: float | None = None) -> bool:
    path = _cache_path(cache_dir, symbol)
    if not path.exists():
        return False
    age = (now if now is not None else time.time()) - path.stat().st_mtime
    return age < FRESH_SECONDS


def yfinance_fetcher(
    symbols: list[str], start_iso: str, end_iso: str
) -> dict[str, list[tuple[str, float]]]:
    """Batch download of adjusted closes. Returns only symbols with data."""
    import yfinance as yf  # imported lazily: synthetic mode and tests never need it

    end_exclusive = (date.fromisoformat(end_iso) + timedelta(days=1)).isoformat()
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")  # yfinance's own pandas deprecation noise
        frame = yf.download(
            symbols,
            start=start_iso,
            end=end_exclusive,
            auto_adjust=True,
            progress=False,
            threads=True,
        )
    out: dict[str, list[tuple[str, float]]] = {}
    if frame is None or frame.empty:
        return out
    close = frame["Close"]
    for symbol in symbols:
        if hasattr(close, "columns"):
            if symbol not in close.columns:
                continue
            column = close[symbol]
        else:
            column = close
        points = [
            (index.date().isoformat(), float(value))
            for index, value in column.dropna().items()
            if not math.isnan(float(value))
        ]
        if points:
            out[symbol] = points
    return out


def _market_shock(iso_day: str) -> float:
    """One shared daily move per date, so synthetic names correlate like equities."""
    return random.Random(SYNTHETIC_SEED ^ zlib.crc32(iso_day.encode("utf-8"))).gauss(0.0, 0.009)


def synthetic_series(
    symbol: str, start_iso: str, end_iso: str, target_ratio: float | None = None
) -> PriceSeries:
    """Deterministic business-day path; ends at ``target_ratio`` × its start."""
    rng = random.Random(SYNTHETIC_SEED ^ zlib.crc32(symbol.encode("utf-8")))
    start = date.fromisoformat(start_iso)
    end = date.fromisoformat(end_iso)
    days: list[str] = []
    cursor = start
    while cursor <= end:
        if cursor.weekday() < 5:
            days.append(cursor.isoformat())
        cursor += timedelta(days=1)
    if not days:
        return PriceSeries(symbol=symbol, source="synthetic")
    beta = rng.uniform(0.5, 1.5)
    vol = rng.uniform(0.006, 0.018)
    log_price = math.log(rng.uniform(20.0, 420.0))
    logs = [log_price]
    for day in days[1:]:
        log_price += beta * _market_shock(day) + rng.gauss(0.0, vol)
        logs.append(log_price)
    if target_ratio and target_ratio > 0 and len(logs) > 1:
        gap = math.log(target_ratio) - (logs[-1] - logs[0])
        steps = len(logs) - 1
        logs = [value + gap * i / steps for i, value in enumerate(logs)]
    closes = [round(math.exp(value), 4) for value in logs]
    return PriceSeries(symbol=symbol, dates=days, closes=closes, source="synthetic")


def get_histories(
    requests: dict[str, str],
    *,
    synthetic: bool,
    source_dir: Path,
    end_iso: str | None = None,
    targets: dict[str, float] | None = None,
    fetcher: Fetcher | None = None,
    now: float | None = None,
) -> dict[str, PriceSeries]:
    """Histories for ``{symbol: start_iso}``, each trimmed to its own start.

    Synthetic mode builds every path locally. Real mode reads fresh cache
    files, fetches the rest in one batch, and falls back to stale cache.
    """
    end_iso = end_iso or date.today().isoformat()
    out: dict[str, PriceSeries] = {}
    if synthetic:
        for symbol, start in requests.items():
            out[symbol] = synthetic_series(
                symbol, start, end_iso, (targets or {}).get(symbol)
            )
        return out

    cache_dir = cache_dir_for(source_dir)
    to_fetch: dict[str, str] = {}
    for symbol, start in requests.items():
        cached = read_cache(cache_dir, symbol)
        covers_start = bool(
            cached
            and cached.dates
            and cached.dates[0] <= (date.fromisoformat(start) + timedelta(days=6)).isoformat()
        )
        if cached and covers_start and _is_fresh(cache_dir, symbol, now):
            out[symbol] = cached.since(start)
        else:
            to_fetch[symbol] = start

    if to_fetch:
        fetch = fetcher or yfinance_fetcher
        earliest = min(to_fetch.values())
        error: str | None = None
        try:
            fetched = fetch(sorted(to_fetch), earliest, end_iso)
        except Exception as exc:  # network, parsing, rate limit: all degrade
            fetched = {}
            error = f"{type(exc).__name__}: price fetch failed"
        for symbol, start in to_fetch.items():
            points = fetched.get(symbol)
            if points:
                write_cache(cache_dir, symbol, points)
                series = PriceSeries(
                    symbol=symbol,
                    dates=[p[0] for p in points],
                    closes=[p[1] for p in points],
                    source="yfinance",
                )
                out[symbol] = series.since(start)
                continue
            cached = read_cache(cache_dir, symbol)
            if cached and cached.dates:
                stale = cached.since(start)
                stale.source = "cache-stale"
                stale.error = error or "no fresh data returned"
                out[symbol] = stale
            else:
                out[symbol] = PriceSeries(
                    symbol=symbol,
                    source="none",
                    error=error or "no price data for this symbol",
                )
    return out


def weekly(series: PriceSeries) -> PriceSeries:
    """Every fifth close plus the last one, for small multiples."""
    if len(series.dates) <= 2:
        return series
    keep = list(range(0, len(series.dates), 5))
    if keep[-1] != len(series.dates) - 1:
        keep.append(len(series.dates) - 1)
    return PriceSeries(
        symbol=series.symbol,
        dates=[series.dates[i] for i in keep],
        closes=[series.closes[i] for i in keep],
        source=series.source,
        error=series.error,
    )


def parse_iso(text: str) -> date | None:
    try:
        return datetime.strptime(text[:10], "%Y-%m-%d").date()
    except ValueError:
        return None
