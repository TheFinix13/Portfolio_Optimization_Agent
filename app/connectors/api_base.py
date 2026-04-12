import os
from pathlib import Path

import pandas as pd

from app.connectors.base import BaseConnector


class APIOrCSVConnector(BaseConnector):
    platform_name = "unknown"

    def __init__(
        self,
        csv_path: str,
        api_key_env: str | None = None,
        api_secret_env: str | None = None,
    ):
        self.csv_path = Path(csv_path)
        self.api_key_env = api_key_env
        self.api_secret_env = api_secret_env

    def _api_credentials_present(self) -> bool:
        if not self.api_key_env:
            return False
        has_key = bool(os.getenv(self.api_key_env))
        if self.api_secret_env:
            return has_key and bool(os.getenv(self.api_secret_env))
        return has_key

    def fetch_positions(self) -> pd.DataFrame:
        if self._api_credentials_present():
            try:
                df = self.fetch_positions_from_api()
                if not df.empty:
                    df["platform"] = self.platform_name
                    df["data_source"] = "api"
                    return df
            except Exception:
                # Fall back to CSV if API path fails.
                pass
        df = self.fetch_positions_from_csv()
        df["platform"] = self.platform_name
        df["data_source"] = "csv"
        return df

    def fetch_positions_from_api(self) -> pd.DataFrame:
        # Placeholder for real API integration after credentials and endpoint validation.
        return pd.DataFrame()

    def fetch_positions_from_csv(self) -> pd.DataFrame:
        return pd.read_csv(self.csv_path)
