from app.connectors.api_base import APIOrCSVConnector


class MapleCSVConnector(APIOrCSVConnector):
    platform_name = "maple"

    def __init__(self, csv_path: str):
        super().__init__(
            csv_path=csv_path,
            api_key_env="MAPLE_API_KEY",
            api_secret_env="MAPLE_API_SECRET",
        )
