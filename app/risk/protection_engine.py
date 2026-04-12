import pandas as pd


def apply_high_watermark_rules(
    equity_curve: pd.DataFrame,
    preserve_ratio: float = 0.95,
    per_trade_de_risk: float = 0.25,
) -> pd.DataFrame:
    """
    equity_curve columns: timestamp, portfolio_value
    Produces action recommendations based on 95% high-watermark preservation.
    """
    df = equity_curve.copy().sort_values("timestamp").reset_index(drop=True)
    df["high_watermark"] = df["portfolio_value"].cummax()
    df["preserve_floor"] = df["high_watermark"] * preserve_ratio
    df["drawdown"] = 1.0 - (df["portfolio_value"] / df["high_watermark"].clip(lower=1e-8))
    df["breach_floor"] = df["portfolio_value"] < df["preserve_floor"]
    df["action"] = "hold"
    df.loc[df["breach_floor"], "action"] = f"de_risk_{int(per_trade_de_risk * 100)}pct"
    return df


def recommend_position_scaler(latest_row: pd.Series) -> float:
    """
    Returns position scaling factor [0,1].
    """
    if bool(latest_row["breach_floor"]):
        return 0.25
    drawdown = float(latest_row["drawdown"])
    if drawdown >= 0.08:
        return 0.50
    if drawdown >= 0.04:
        return 0.75
    return 1.00
