"""Where the card refresh gets its raw data: Yahoo chart API and SEC EDGAR XBRL.

Spec: ``company-card-spec-2026-10.md`` sections 4 and 7.

Every payload carries a UTC fetch stamp. Order of preference per ticker:

1. a cache file younger than its TTL (Yahoo 12 hours, SEC 6 days);
2. a live fetch (skipped with ``offline=True``);
3. any older cache file, reported as stale;
4. nothing: the caller records the gap, it is never filled with a guess.

Cache files live in the *private* tree (never the repo). The refresh also
reads, but never writes, a seed directory (the private pipeline's
``research_cache/``) so a first offline run has data to work from.

SEC fair access: a declared User-Agent with a placeholder contact (no
personal address), at most 10 requests a second (this code keeps well below
that), no login. The network function is injectable, so tests and CI run on
fixtures and never touch the network.
"""

from __future__ import annotations

import datetime as dt
import json
import time
import urllib.error
import urllib.request
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

SEC_USER_AGENT = "PortfolioHubResearch personal-research contact@example.invalid"
YAHOO_USER_AGENT = "Mozilla/5.0"
YAHOO_URL = (
    "https://query1.finance.yahoo.com/v8/finance/chart/{symbol}"
    "?range=10y&interval=1d&events=div%7Csplit"
)
SEC_TICKERS_URL = "https://www.sec.gov/files/company_tickers.json"
SEC_FACTS_URL = "https://data.sec.gov/api/xbrl/companyfacts/CIK{cik}.json"

YAHOO_TTL_SECONDS = 12 * 60 * 60
SEC_TTL_SECONDS = 6 * 24 * 60 * 60
SEC_MIN_GAP_SECONDS = 0.2  # five requests a second at most

#: Facts the card refresh reads; everything else in companyfacts is dropped.
KEEP_TAGS = frozenset(
    {
        "EntityCommonStockSharesOutstanding",
        "CommonStockSharesOutstanding",
        "NumberOfSharesOutstanding",
        "WeightedAverageNumberOfDilutedSharesOutstanding",
        "WeightedAverageShares",
        "LongTermDebt",
        "LongTermDebtNoncurrent",
        "LongTermDebtCurrent",
        "DebtCurrent",
        "ShortTermBorrowings",
        "ConvertibleNotesPayable",
        "LongTermDebtAndCapitalLeaseObligations",
        "NotesPayable",
        "SeniorNotes",
        "DebtInstrumentCarryingAmount",
        "Borrowings",
        "NoncurrentBorrowings",
        "CurrentBorrowings",
        "NoncurrentPortionOfNoncurrentBorrowings",
        "NetCashProvidedByUsedInOperatingActivities",
        "NetCashProvidedByUsedInOperatingActivitiesContinuingOperations",
        "CashFlowsFromUsedInOperatingActivities",
        "PaymentsToAcquirePropertyPlantAndEquipment",
        "PaymentsToAcquireProductiveAssets",
        "PurchaseOfPropertyPlantAndEquipmentClassifiedAsInvestingActivities",
        "PaymentsOfDividendsCommonStock",
        "PaymentsOfDividends",
        "PaymentsOfOrdinaryDividends",
        "DividendsPaidClassifiedAsFinancingActivities",
        "CommonStockDividendsPerShareCashPaid",
        "CommonStockDividendsPerShareDeclared",
    }
)
_KEEP_FIELDS = ("start", "end", "val", "form", "filed", "fy", "fp")

#: http_get(url, user_agent) -> response bytes, or None on any failure.
HttpGet = Callable[[str, str], "bytes | None"]


def default_http_get(url: str, user_agent: str, tries: int = 3, timeout: float = 40.0) -> bytes | None:
    for attempt in range(tries):
        try:
            request = urllib.request.Request(
                url, headers={"User-Agent": user_agent, "Accept-Encoding": "identity"}
            )
            with urllib.request.urlopen(request, timeout=timeout) as response:
                return response.read()
        except urllib.error.HTTPError as error:
            if error.code == 404:
                return None
            time.sleep(2 * (attempt + 1))
        except Exception:  # noqa: BLE001 - any network failure degrades to the cache
            time.sleep(2 * (attempt + 1))
    return None


def _utc_iso(moment: dt.datetime) -> str:
    return moment.astimezone(dt.timezone.utc).replace(microsecond=0).isoformat()


def _parse_stamp(text: str | None) -> dt.datetime | None:
    if not text:
        return None
    try:
        parsed = dt.datetime.fromisoformat(text)
    except ValueError:
        return None
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=dt.timezone.utc)


def filter_company_facts(raw: dict) -> dict:
    """Reduce an EDGAR companyfacts document to the tags the refresh reads."""
    out: dict[str, dict] = {}
    for taxonomy in ("us-gaap", "dei", "ifrs-full"):
        for tag, body in (raw.get("facts", {}).get(taxonomy) or {}).items():
            if tag not in KEEP_TAGS:
                continue
            units = {
                unit: [{k: e[k] for k in _KEEP_FIELDS if k in e} for e in entries]
                for unit, entries in (body.get("units") or {}).items()
            }
            out[f"{taxonomy}:{tag}"] = units
    return out


@dataclass
class SourceResult:
    payload: dict | None
    #: live | cache | cache-stale | seed-cache | seed-cache-stale | none
    origin: str
    error: str | None = None

    @property
    def ok(self) -> bool:
        return self.payload is not None


class Sources:
    """Cache-first access to Yahoo and SEC payloads for the card refresh."""

    def __init__(
        self,
        cache_dir: Path,
        *,
        seed_dir: Path | None = None,
        offline: bool = False,
        write_cache: bool = False,
        http_get: HttpGet | None = None,
        now: dt.datetime | None = None,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        self.cache_dir = Path(cache_dir)
        self.seed_dir = Path(seed_dir) if seed_dir else None
        self.offline = offline
        self.write_cache = write_cache
        self.http_get = http_get or default_http_get
        self.now = now or dt.datetime.now(dt.timezone.utc)
        self._sleep = sleep
        self._memory: dict[tuple[str, str], dict] = {}
        self._last_sec_call = 0.0
        self._sec_map: dict[str, str] | None = None

    # -- cache plumbing -------------------------------------------------

    def _read(self, directory: Path | None, ticker: str, kind: str) -> dict | None:
        if directory is None:
            return None
        path = directory / f"{ticker.upper()}.{kind}.json"
        if not path.exists():
            return None
        try:
            return json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None

    def _store(self, ticker: str, kind: str, payload: dict) -> None:
        self._memory[(ticker.upper(), kind)] = payload
        if not self.write_cache:
            return
        self.cache_dir.mkdir(parents=True, exist_ok=True)
        path = self.cache_dir / f"{ticker.upper()}.{kind}.json"
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps(payload), encoding="utf-8")
        tmp.replace(path)

    def _best_cached(self, ticker: str, kind: str) -> tuple[dict | None, str]:
        memory = self._memory.get((ticker.upper(), kind))
        if memory is not None:
            return memory, "cache"
        own = self._read(self.cache_dir, ticker, kind)
        seed = self._read(self.seed_dir, ticker, kind)
        candidates = [(own, "cache"), (seed, "seed-cache")]
        candidates = [(p, o) for p, o in candidates if p]
        if not candidates:
            return None, "none"
        candidates.sort(key=lambda c: c[0].get("fetched") or "", reverse=True)
        return candidates[0]

    def _is_fresh(self, payload: dict, ttl: float) -> bool:
        stamp = _parse_stamp(payload.get("fetched"))
        return stamp is not None and (self.now - stamp).total_seconds() < ttl

    def _resolve(self, ticker, kind, ttl, fetch) -> SourceResult:
        cached, origin = self._best_cached(ticker, kind)
        if cached is not None and self._is_fresh(cached, ttl):
            return SourceResult(cached, origin)
        if self.offline:
            if cached is not None:
                return SourceResult(cached, f"{origin}-stale" if origin != "cache" else "cache-stale")
            return SourceResult(None, "none", f"offline and no cached {kind} data for {ticker}")
        live = fetch(ticker, cached)
        if live is not None:
            self._store(ticker, kind, live)
            return SourceResult(live, "live")
        if cached is not None:
            return SourceResult(cached, f"{origin}-stale", f"live {kind} fetch failed; using older cache")
        return SourceResult(None, "none", f"live {kind} fetch failed and no cache for {ticker}")

    # -- Yahoo ----------------------------------------------------------

    def yahoo(self, ticker: str, symbol: str | None = None) -> SourceResult:
        symbol = symbol or ticker

        def fetch(_ticker, _cached):
            body = self.http_get(YAHOO_URL.format(symbol=symbol), YAHOO_USER_AGENT)
            if not body:
                return None
            try:
                raw = json.loads(body)
                if not raw["chart"]["result"]:
                    return None
            except (ValueError, KeyError, TypeError):
                return None
            return {"fetched": _utc_iso(self.now), "symbol": symbol, "raw": raw}

        return self._resolve(ticker, "yahoo", YAHOO_TTL_SECONDS, fetch)

    # -- SEC ------------------------------------------------------------

    def _throttle(self) -> None:
        wait = SEC_MIN_GAP_SECONDS - (time.monotonic() - self._last_sec_call)
        if wait > 0:
            self._sleep(wait)
        self._last_sec_call = time.monotonic()

    def _cik_for(self, ticker: str, cached: dict | None) -> str | None:
        if cached and cached.get("cik"):
            return str(cached["cik"]).zfill(10)
        if self._sec_map is None:
            self._throttle()
            body = self.http_get(SEC_TICKERS_URL, SEC_USER_AGENT)
            try:
                rows = json.loads(body).values() if body else []
            except ValueError:
                rows = []
            self._sec_map = {r["ticker"].upper(): str(r["cik_str"]).zfill(10) for r in rows}
        return self._sec_map.get(ticker.upper())

    def sec(self, ticker: str) -> SourceResult:
        def fetch(_ticker, cached):
            cik = self._cik_for(ticker, cached)
            if not cik:
                return None
            self._throttle()
            body = self.http_get(SEC_FACTS_URL.format(cik=cik), SEC_USER_AGENT)
            if not body:
                return None
            try:
                raw = json.loads(body)
            except ValueError:
                return None
            return {
                "fetched": _utc_iso(self.now),
                "cik": cik,
                "entity": raw.get("entityName"),
                "facts": filter_company_facts(raw),
            }

        return self._resolve(ticker, "sec", SEC_TTL_SECONDS, fetch)
