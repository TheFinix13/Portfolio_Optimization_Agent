import os
from typing import Any

import pandas as pd
import requests

from app.connectors.api_base import APIOrCSVConnector


class CedarCSVConnector(APIOrCSVConnector):
    platform_name = "cedar"

    def __init__(self, csv_path: str):
        # Cedar tenant credentials are app_key + username + password.
        super().__init__(csv_path=csv_path, api_key_env="CEDAR_APP_KEY")
        self.last_account_snapshot: dict[str, Any] = {}
        self.last_data_source: str = "csv"

    def _api_credentials_present(self) -> bool:
        # Token call needs base URL, app-key, and tenant username/password only.
        # x-user-id / x-request-source default to CEDAR_USERNAME when unset (see Cedar API docs:
        # x-request-source is "The tenant's username"; x-user-id is tenant user context).
        required = [
            "CEDAR_BASE_URL",
            "CEDAR_APP_KEY",
            "CEDAR_USERNAME",
            "CEDAR_PASSWORD",
        ]
        return all(bool(os.getenv(k)) for k in required)

    @staticmethod
    def _tenant_username() -> str:
        return (os.getenv("CEDAR_USERNAME") or "").strip()

    @classmethod
    def _effective_user_id(cls) -> str:
        uid = (os.getenv("CEDAR_USER_ID") or "").strip()
        return uid if uid else cls._tenant_username()

    @classmethod
    def _effective_request_source(cls) -> str:
        src = (os.getenv("CEDAR_REQUEST_SOURCE") or "").strip()
        return src if src else cls._tenant_username()

    def _token_headers(self) -> dict[str, str]:
        return {
            "content-type": "application/json",
            "accept-language": os.getenv("CEDAR_ACCEPT_LANGUAGE", "en"),
            "app-key": os.getenv("CEDAR_APP_KEY", ""),
        }

    def _user_headers(self, x_client_token: str) -> dict[str, str]:
        return {
            "content-type": "application/json",
            "accept-language": os.getenv("CEDAR_ACCEPT_LANGUAGE", "en"),
            "x-user-id": self._effective_user_id(),
            "x-subject-type": os.getenv("CEDAR_SUBJECT_TYPE", "tenant"),
            "x-client-token": x_client_token,
            "x-request-source": self._effective_request_source(),
        }

    @staticmethod
    def _safe_float(value: Any, default: float = 0.0) -> float:
        try:
            return float(value)
        except (TypeError, ValueError):
            return default

    def _map_my_stocks(self, payload: dict[str, Any]) -> pd.DataFrame:
        stocks = payload.get("stocks", [])
        if isinstance(stocks, dict):
            stocks = [stocks]
        rows = []
        account_id = os.getenv("CEDAR_ACCOUNT_ID", "cedar_main")
        currency_code = payload.get("currency_code", "USD")
        for s in stocks:
            quantity = self._safe_float(s.get("quantity"), 0.0)
            market_price = self._safe_float(s.get("market_price", s.get("price")), 0.0)
            cost_basis = self._safe_float(s.get("cost_basis"), 0.0)
            avg_cost = (cost_basis / quantity) if quantity > 0 else market_price
            rows.append(
                {
                    "account_id": account_id,
                    "symbol": str(s.get("symbol", "")).upper(),
                    "asset_type": "stock",
                    "quantity": quantity,
                    "avg_cost": avg_cost,
                    "market_price": market_price,
                    "currency": currency_code,
                }
            )
        return pd.DataFrame(rows)

    def _authenticate(self) -> str:
        base_url = os.getenv("CEDAR_BASE_URL", "").rstrip("/")
        token_url = f"{base_url}/oauth/token"
        timeout = float(os.getenv("CEDAR_HTTP_TIMEOUT_SECONDS", "20"))
        token_payload = {
            "username": os.getenv("CEDAR_USERNAME", ""),
            "password": os.getenv("CEDAR_PASSWORD", ""),
        }
        token_res = requests.post(
            token_url,
            headers=self._token_headers(),
            json=token_payload,
            timeout=timeout,
        )
        token_res.raise_for_status()
        return token_res.json().get("access_token", "")

    def _fetch_account_snapshot(self, x_client_token: str) -> dict[str, Any]:
        base_url = os.getenv("CEDAR_BASE_URL", "").rstrip("/")
        timeout = float(os.getenv("CEDAR_HTTP_TIMEOUT_SECONDS", "20"))
        headers = self._user_headers(x_client_token=x_client_token)
        portfolio_url = f"{base_url}/api/portfolio"
        breakdown_url = f"{base_url}/api/portfolio/breakdown"
        fx_url = f"{base_url}/api/tenant/exchange_rate"

        portfolio = {}
        breakdown = {}
        exchange_rates = {}

        try:
            res = requests.get(portfolio_url, headers=headers, timeout=timeout)
            res.raise_for_status()
            portfolio = res.json()
        except Exception:
            portfolio = {}
        try:
            res = requests.get(breakdown_url, headers=headers, timeout=timeout)
            res.raise_for_status()
            breakdown = res.json()
        except Exception:
            breakdown = {}
        try:
            fx_headers = {
                "content-type": "application/json",
                "accept-language": os.getenv("CEDAR_ACCEPT_LANGUAGE", "en"),
                "x-client-token": x_client_token,
            }
            res = requests.get(fx_url, headers=fx_headers, timeout=timeout)
            res.raise_for_status()
            exchange_rates = res.json()
        except Exception:
            exchange_rates = {}

        return {
            "platform": "cedar",
            "data_source": "api",
            "portfolio": portfolio,
            "breakdown": breakdown,
            "exchange_rates": exchange_rates,
        }

    def _snapshot_from_positions(self, df: pd.DataFrame) -> dict[str, Any]:
        total_equity = float((df["quantity"] * df["market_price"]).sum())
        return {
            "platform": "cedar",
            "data_source": "csv",
            "portfolio": {
                "actual_value": total_equity,
                "cash": None,
                "unsettled_cash": None,
                "withdrawal_cash": None,
                "currency_code": str(df["currency"].iloc[0]) if not df.empty else "USD",
            },
            "breakdown": {"equity_value": total_equity},
            "exchange_rates": {},
        }

    def fetch_positions(self) -> pd.DataFrame:
        if self._api_credentials_present():
            try:
                x_client_token = self._authenticate()
                if x_client_token:
                    positions = self.fetch_positions_from_api_with_token(x_client_token)
                    if not positions.empty:
                        positions["platform"] = self.platform_name
                        positions["data_source"] = "api"
                        self.last_data_source = "api"
                        self.last_account_snapshot = self._fetch_account_snapshot(x_client_token=x_client_token)
                        return positions
            except Exception:
                pass

        df = self.fetch_positions_from_csv()
        df["platform"] = self.platform_name
        df["data_source"] = "csv"
        self.last_data_source = "csv"
        self.last_account_snapshot = self._snapshot_from_positions(df)
        return df

    def fetch_positions_from_api(self) -> pd.DataFrame:
        x_client_token = self._authenticate()
        if not x_client_token:
            return pd.DataFrame()
        return self.fetch_positions_from_api_with_token(x_client_token=x_client_token)

    def fetch_positions_from_api_with_token(self, x_client_token: str) -> pd.DataFrame:
        base_url = os.getenv("CEDAR_BASE_URL", "").rstrip("/")
        profile_url = f"{base_url}/api/my_stocks"
        timeout = float(os.getenv("CEDAR_HTTP_TIMEOUT_SECONDS", "20"))
        portfolio_res = requests.get(
            profile_url,
            headers=self._user_headers(x_client_token=x_client_token),
            timeout=timeout,
        )
        portfolio_res.raise_for_status()
        return self._map_my_stocks(portfolio_res.json())
