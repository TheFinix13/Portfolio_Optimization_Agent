# Broker API Onboarding (Cedar + Alder)

This guide explains how to connect live broker APIs safely and verify that data in the dashboard is correct.

## 1) Cedar API credentials to request

From Cedar partner support, request:

- Tenant `app-key`
- Tenant `username`
- Tenant `password` (for `/oauth/token`)
- Base URL for your environment (sandbox/prod)
- Tenant user context values:
  - `x-user-id`
  - `x-request-source`
  - `x-subject-type` (usually `tenant`)
- Access to `Portfolio Reporting` endpoints (`/api/my_stocks`, `/api/portfolio`)
- Access to `Portfolio Reporting` endpoint `/api/portfolio/breakdown`
- Access to utilities endpoint `/api/tenant/exchange_rate`
- Confirm required headers for your tenant:
  - `accept-language`
  - `x-user-id`
  - `x-subject-type`
  - `x-request-source`

The authentication flow used by the connector is:

1. `POST /oauth/token` with `app-key` + username/password
2. Read `access_token` as `x-client-token`
3. Call `GET /api/my_stocks` with required headers

## 2) Environment variables

Copy `.env.example` to `.env` and set:

- `CEDAR_BASE_URL` (sandbox default in `.env.example`, or production URL from Cedar)
- `CEDAR_APP_KEY` (**required** — issued by Cedar; see [Authentication](https://sandbox.example.com). It is not derivable from username/password.)
- `CEDAR_USERNAME` / `CEDAR_PASSWORD` (tenant API credentials from Cedar)

Optional overrides (otherwise the connector uses `CEDAR_USERNAME` for both, matching the API description of `x-request-source` as the tenant’s username):

- `CEDAR_USER_ID`
- `CEDAR_REQUEST_SOURCE`

Do not commit `.env` to source control.

## 3) Validate Cedar integration

Run:

```bash
python3 app/core/build_unified_ledger.py
python3 app/reports/validate_broker_sync.py
python3 -m uvicorn app.web.main:app --app-dir . --port 8001
```

Open:

- `http://127.0.0.1:8001/portfolio/broker/cedar`
- `http://127.0.0.1:8001/validation/brokers`
- `http://127.0.0.1:8001/dashboard`

If API credentials are valid, Cedar rows will show `data_source=api`.
If unavailable/invalid, the system automatically falls back to CSV (`data_source=csv`).

You can inspect account-level values (cash, unsettled cash, withdrawal cash) at:
- `http://127.0.0.1:8001/portfolio/cedar/account`

## 4) Alder API request checklist

If Alder API docs are not public, send support this checklist:

- Portfolio/holdings endpoint (symbols, quantity, avg cost, market price, currency)
- Account balance endpoint (cash, unsettled cash, withdrawable cash)
- Dividends endpoint (symbol, ex-date, pay-date, amount, currency)
- Authentication method (API key, OAuth, JWT)
- Rate limits + token expiry + refresh requirements
- Sandbox credentials

Until Alder API is available, use CSV exports and keep validation enabled.

## 5) Security and operations

- Rotate Cedar credentials before 24h expiry if running scheduled jobs.
- Keep credentials in environment variables only.
- Start with read-only endpoints (`/api/my_stocks`, `/api/portfolio`) before any order endpoints.
