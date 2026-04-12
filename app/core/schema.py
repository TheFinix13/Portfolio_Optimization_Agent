from pydantic import BaseModel, Field


class Account(BaseModel):
    account_id: str
    platform: str
    base_currency: str = "USD"
    account_type: str = "brokerage"


class Position(BaseModel):
    account_id: str
    symbol: str
    asset_type: str = "stock"
    quantity: float = 0.0
    avg_cost: float = 0.0
    market_price: float = 0.0
    currency: str = "USD"


class Transaction(BaseModel):
    account_id: str
    symbol: str
    side: str
    quantity: float
    price: float
    timestamp: str
    fee: float = 0.0
    currency: str = "USD"


class CashBalance(BaseModel):
    account_id: str
    amount: float
    currency: str = "USD"


class FXRate(BaseModel):
    base: str
    quote: str
    rate: float = Field(gt=0)
    as_of: str


class DividendEvent(BaseModel):
    symbol: str
    ex_date: str
    record_date: str | None = None
    pay_date: str
    amount: float
    currency: str = "USD"
