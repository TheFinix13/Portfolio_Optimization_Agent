# Broker Connection Phase 2 Guide

This phase makes broker sync API-ready with safe CSV fallback.

## How It Works

1. Each broker connector checks for API credentials in environment variables.
2. If credentials are available and API integration exists, it pulls live account data.
3. If not, it falls back to CSV import automatically.
4. All broker data is normalized into the same canonical schema before dashboard/risk/dividend modules consume it.

## Current Status by Broker

- Alder: API-ready wrapper + CSV fallback (active)
- Cedar: API-ready wrapper + CSV fallback (active)
- Birch: API-ready wrapper + CSV fallback (active)
- Maple: API-ready wrapper + CSV fallback (active)

## Setup

1. Copy `.env.example` to `.env`.
2. Fill broker API keys when available.
3. Put CSV exports in `data/sample_imports/` (or update paths in connector setup).

## Run Sync

```bash
python3 app/core/build_unified_ledger.py
```

Output files:
- `data/out/unified_positions.csv`
- `data/out/platform_summary.csv`

## Important Note

Real broker APIs often need additional auth details (session tokens, OAuth redirects, account scopes).  
This phase prepares the architecture and fallback behavior now; final live API pull per broker is done once exact API docs/keys are confirmed.
