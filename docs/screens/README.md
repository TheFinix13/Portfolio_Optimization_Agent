# Assets hub screenshots

Every image here was captured with `PORTFOLIO_SYNTHETIC=1`, so every figure
is generated from a fixed seed by `app/core/synthetic_data.py` and every price
path by `app/core/price_history.synthetic_series` (no network). No private
figure appears in this folder. Each view carries a yellow "Synthetic sample"
note in that mode, which is how to tell a synthetic capture from a private one.

Captured 2026-12-29 in headless Chrome at three viewport
sizes.

| File | View | Viewport |
|---|---|---|
| `desk_1440x900.png` | Desk: Alder and Cedar side by side, grouped by instrument class | 1440x900 |
| `desk-with-detail_1440x900.png` | Desk with the position drawer open (entry source, path since entry) | 1440x900 |
| `desk_1100x700.png` | Desk, laptop width | 1100x700 |
| `desk_390x844.png` | Desk, columns stacked, rows on two lines | 390x844 |
| `desk-detail_390x844.png` | Position drawer, full width | 390x844 |
| `assets_1440x900.png` | Assets, sortable ledger with broker and class filters | 1440x900 |
| `assets-with-detail_1440x900.png` | Assets with the drawer open | 1440x900 |
| `assets_1100x700.png` | Assets, laptop width | 1100x700 |
| `assets_390x844.png` | Assets on a phone, with the sort select | 390x844 |
| `paths_1440x900.png` | Price paths: selected path indexed to 100, small multiples below | 1440x900 |
| `paths_1100x700.png` | Price paths, laptop width | 1100x700 |
| `paths_390x844.png` | Price paths, phone | 390x844 |
| `income_1440x900.png` | Income, net by month and by holding | 1440x900 |
| `income_1100x700.png` / `income_390x844.png` | Income at the smaller sizes | — |
| `risk_1440x900.png` | Risk: reference lines, class shares, theme lens | 1440x900 |
| `risk_1100x700.png` / `risk_390x844.png` | Risk at the smaller sizes | — |
| `analysis_1440x900.png` | Analysis, first screen | 1440x900 |
| `analysis-full_1440x900.png` | Analysis, whole page: concentration, returns, correlation, behaviour | 1440x900 |
| `analysis_1100x700.png` / `analysis_390x844.png` | Analysis at the smaller sizes | — |
| `menu_390x844.png` | Phone navigation sheet | 390x844 |
| `decisions_1440x900.png` | Decisions: paper frame, monitor states, one synthetic exit review approved (greyed with its timestamp), adds held back by a gate | 1440x900 |
| `decisions_390x844.png` | Decisions on a phone | 390x844 |
| `risk-stage_1440x900.png` | Risk: drawdown stage dial and the caps table, both labelled "proposed threshold, not calibrated" | 1440x900 |
| `assets-evidence_1440x900.png` | Assets drawer with the evidence card (under the 52-week high, volatility, last tranche, weights before and after a $100 add, research tier) | 1440x900 |

The four Decisions-pass images were captured on 2026-10-28 against a ledger in a
temp folder (`PORTFOLIO_AGENT_DIR`), so the approval shown never touched the
private folder. `risk_*` and `income_*` above predate the stage dial and the
payment-lines panel.

To regenerate the data and run the hub:

```bash
python3 -m app.core.synthetic_data
PORTFOLIO_SYNTHETIC=1 ./.venv/bin/python -m uvicorn app.web.main:app --port 8001
```

Then open `http://localhost:8001/assets`.
