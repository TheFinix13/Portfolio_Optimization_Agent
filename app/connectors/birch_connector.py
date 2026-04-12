from app.connectors.api_base import APIOrCSVConnector


class BirchCSVConnector(APIOrCSVConnector):
    platform_name = "birch"

    def __init__(self, csv_path: str):
        super().__init__(
            csv_path=csv_path,
            api_key_env="BIRCH_API_KEY",
            api_secret_env="BIRCH_API_SECRET",
        )
