from abc import ABC, abstractmethod
import pandas as pd


class BaseConnector(ABC):
    platform_name: str

    @abstractmethod
    def fetch_positions(self) -> pd.DataFrame:
        raise NotImplementedError
