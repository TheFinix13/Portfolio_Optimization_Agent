from app.connectors.api_base import APIOrCSVConnector


class AlderCSVConnector(APIOrCSVConnector):
    platform_name = "alder"

    def __init__(self, csv_path: str):
        super().__init__(
            csv_path=csv_path,
            api_key_env="ALDER_API_KEY",
            api_secret_env="ALDER_API_SECRET",
        )
