"""FastAPI routes for the private assets hub.

The page is a static shell; the figures arrive from ``/api/hub`` as JSON and
are rendered client-side. Read-only: no order endpoint, no broker call, no
outbound network request from the page.
"""

from __future__ import annotations

from pathlib import Path
from typing import Literal

from fastapi import APIRouter, HTTPException, Query
from fastapi.responses import HTMLResponse
from pydantic import BaseModel

from app.agent.evidence import build_evidence, card_key
from app.agent.monitors import build_monitors
from app.agent.propose import build_decisions, record_decision
from app.core.analysis import (
    build_analysis,
    build_basic,
    build_price_grid,
    build_price_path,
)
from app.core.assets_hub import (
    build_assets,
    build_desk,
    build_hub_payload,
    build_income,
    build_meta,
    build_overview,
    build_risk,
    build_timeline,
)
from app.core.private_loader import Dataset, load_dataset

STATIC_DIR = Path(__file__).resolve().parent / "static"

router = APIRouter()


def get_dataset() -> Dataset:
    """Resolve the dataset on every request so an env change needs no restart."""
    return load_dataset()


@router.get("/api/hub")
def hub_payload() -> dict:
    dataset = get_dataset()
    payload = build_hub_payload(dataset)
    payload["basic"] = build_basic(dataset, payload["assets"])
    return payload


@router.get("/api/hub/desk")
def hub_desk() -> dict:
    return build_desk(get_dataset())


@router.get("/api/hub/analysis")
def hub_analysis() -> dict:
    return build_analysis(get_dataset())


@router.get("/api/hub/prices")
def hub_price_grid(broker: str | None = Query(default=None)) -> dict:
    return build_price_grid(get_dataset(), broker)


@router.get("/api/hub/prices/{symbol}")
def hub_price_path(symbol: str, broker: str | None = Query(default=None)) -> dict:
    path = build_price_path(get_dataset(), symbol, broker)
    if path is None:
        raise HTTPException(status_code=404, detail="No such holding")
    return path


@router.get("/api/hub/meta")
def hub_meta() -> dict:
    return build_meta(get_dataset())


@router.get("/api/hub/overview")
def hub_overview() -> dict:
    return build_overview(get_dataset())


@router.get("/api/hub/assets")
def hub_assets() -> dict:
    return build_assets(get_dataset())


@router.get("/api/hub/assets/{broker}/{symbol}")
def hub_asset_detail(broker: str, symbol: str) -> dict:
    rows = build_assets(get_dataset())["rows"]
    for row in rows:
        if row["broker"].lower() == broker.lower() and row["symbol"].upper() == symbol.upper():
            return row
    raise HTTPException(status_code=404, detail="No such holding")


@router.get("/api/hub/timeline")
def hub_timeline() -> dict:
    return build_timeline(get_dataset())


@router.get("/api/hub/income")
def hub_income() -> dict:
    return build_income(get_dataset())


@router.get("/api/hub/risk")
def hub_risk() -> dict:
    return build_risk(get_dataset())


@router.get("/api/hub/monitors")
def hub_monitors() -> dict:
    """Drawdown stage and caps. Reads only; writes nothing."""
    return build_monitors(get_dataset())


@router.get("/api/hub/evidence/{broker}/{symbol}")
def hub_evidence(broker: str, symbol: str) -> dict:
    dataset = get_dataset()
    cards, _ = build_evidence(dataset)
    card = cards.get(card_key(broker, symbol))
    if card is None:
        raise HTTPException(status_code=404, detail="No such holding")
    return card


@router.get("/api/hub/decisions")
def hub_decisions() -> dict:
    """Current paper proposals and monitor states. New proposals are appended
    to the ledger (private folder, or a temp folder in synthetic mode)."""
    return build_decisions(get_dataset())


class DecisionBody(BaseModel):
    decision: Literal["approve", "deny"]


@router.post("/api/hub/decisions/{proposal_id}")
def hub_decide(proposal_id: str, body: DecisionBody) -> dict:
    """Write approve or deny to the ledger. Paper only: nothing is executed."""
    try:
        return record_decision(get_dataset(), proposal_id, body.decision)
    except KeyError:
        raise HTTPException(status_code=404, detail="No such proposal") from None
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from None


PAGE = """<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="robots" content="noindex, nofollow">
<meta name="color-scheme" content="light">
<title>Assets hub</title>
<link rel="preload" href="/static/fonts/geist-latin-var.woff2" as="font" type="font/woff2" crossorigin>
<link rel="stylesheet" href="/static/hub.css">
</head>
<body>
<a class="skip" href="#view">Skip to content</a>
<div class="shell">
<aside class="sidebar" id="sidebar" aria-label="Assets hub">
  <div class="product">
    <svg class="mark" viewBox="0 0 24 24" width="24" height="24" aria-hidden="true">
      <rect x="1" y="1" width="22" height="22" rx="5" fill="none" stroke="currentColor" stroke-width="1.5"/>
      <rect x="6" y="9" width="4.5" height="9" rx="1" fill="currentColor"/>
      <rect x="13.5" y="5.5" width="4.5" height="12.5" rx="1" fill="currentColor" opacity=".45"/>
    </svg>
    <div class="product-text">
      <p class="product-name">Assets hub</p>
      <p class="product-scope" id="scope-line">Private book</p>
    </div>
  </div>
  <nav class="nav" aria-label="Views">
    <p class="nav-group">Book</p>
    <a class="nav-item" href="#desk" data-view="desk"><svg viewBox="0 0 16 16" aria-hidden="true"><rect x="1.75" y="2.75" width="5" height="10.5" rx="1"/><rect x="9.25" y="2.75" width="5" height="10.5" rx="1"/></svg><span>Desk</span></a>
    <a class="nav-item" href="#assets" data-view="assets"><svg viewBox="0 0 16 16" aria-hidden="true"><path d="M2 4h12M2 8h12M2 12h12"/></svg><span>Assets</span></a>
    <a class="nav-item" href="#paths" data-view="paths"><svg viewBox="0 0 16 16" aria-hidden="true"><path d="M1.75 12.5 5.5 8l3 2.5 5.75-6.5"/></svg><span>Price paths</span></a>
    <a class="nav-item" href="#income" data-view="income"><svg viewBox="0 0 16 16" aria-hidden="true"><path d="M2.5 13.25h11M4.5 13V9M8 13V5.5M11.5 13V7.5"/></svg><span>Income</span></a>
    <p class="nav-group">Review</p>
    <a class="nav-item" href="#risk" data-view="risk"><svg viewBox="0 0 16 16" aria-hidden="true"><path d="M8 1.75 13.25 4v4c0 3-2.25 5.25-5.25 6.25C5 13.25 2.75 11 2.75 8V4z"/></svg><span>Risk</span></a>
    <a class="nav-item" href="#analysis" data-view="analysis"><svg viewBox="0 0 16 16" aria-hidden="true"><rect x="1.75" y="1.75" width="5" height="5" rx="1"/><rect x="9.25" y="1.75" width="5" height="5" rx="1"/><rect x="1.75" y="9.25" width="5" height="5" rx="1"/><rect x="9.25" y="9.25" width="5" height="5" rx="1"/></svg><span>Analysis</span></a>
    <a class="nav-item" href="#decisions" data-view="decisions"><svg viewBox="0 0 16 16" aria-hidden="true"><rect x="2" y="1.75" width="12" height="12.5" rx="1.5"/><path d="M5 6.25 6.5 7.75 9 5.25M5 10.75h6"/></svg><span>Today&rsquo;s plan</span></a>
  </nav>
  <div class="sidebar-foot">
    <p class="stamp" id="stamp">Reading the dataset\u2026</p>
  </div>
</aside>

<header class="phonebar">
  <button type="button" class="menu-button" id="menu-button" aria-expanded="false" aria-controls="sidebar">
    <svg viewBox="0 0 16 16" aria-hidden="true"><path d="M2 4.5h12M2 8h12M2 11.5h12"/></svg>
    <span class="sr-only">Open views</span>
  </button>
  <p class="phonebar-title" id="phonebar-title">Desk</p>
  <svg class="mark" viewBox="0 0 24 24" width="22" height="22" aria-hidden="true">
    <rect x="1" y="1" width="22" height="22" rx="5" fill="none" stroke="currentColor" stroke-width="1.5"/>
    <rect x="6" y="9" width="4.5" height="9" rx="1" fill="currentColor"/>
    <rect x="13.5" y="5.5" width="4.5" height="12.5" rx="1" fill="currentColor" opacity=".45"/>
  </svg>
</header>

<div class="canvas">
  <main id="view" tabindex="-1" aria-live="polite">
    <p class="loading-line">Reading the dataset\u2026</p>
  </main>
  <footer class="footer">
    <p id="footer-note">Analysis, not advice. No figure here is a buy or sell signal.</p>
    <p class="whisper">Read-only. No orders and no broker keys. Prices come from Yahoo Finance through this local server and are cached outside the repository.</p>
  </footer>
</div>
</div>

<aside class="drawer" id="drawer" hidden role="dialog" aria-modal="false" aria-labelledby="drawer-title">
  <div class="drawer-head">
    <div>
      <h2 id="drawer-title">Holding</h2>
      <p class="drawer-sub" id="drawer-sub"></p>
    </div>
    <button type="button" class="button ghost" id="drawer-close">Close<span class="sr-only"> detail</span></button>
  </div>
  <div class="drawer-body" id="drawer-body"></div>
</aside>
<p class="sr-only" id="live" aria-live="polite"></p>

<script src="/static/charts.js"></script>
<script src="/static/hub.js"></script>
</body>
</html>
"""


@router.get("/assets", response_class=HTMLResponse)
def assets_hub_page() -> HTMLResponse:
    return HTMLResponse(PAGE)
