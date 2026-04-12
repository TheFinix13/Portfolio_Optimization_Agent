from pathlib import Path
import pandas as pd


def load_dividend_events(csv_path: str) -> pd.DataFrame:
    df = pd.read_csv(csv_path)
    df["pay_date"] = pd.to_datetime(df["pay_date"])
    return df


def project_monthly_dividend_income(
    positions_df: pd.DataFrame,
    dividends_df: pd.DataFrame,
) -> pd.DataFrame:
    pos = positions_df[["symbol", "quantity"]].copy()
    merged = dividends_df.merge(pos, on="symbol", how="left").fillna({"quantity": 0.0})
    merged["projected_income"] = merged["quantity"] * merged["amount"]
    merged["month"] = merged["pay_date"].dt.to_period("M").astype(str)
    out = (
        merged.groupby("month", as_index=False)["projected_income"]
        .sum()
        .sort_values("month")
    )
    return out


def recommend_reinvest_vs_cash(monthly_income: float, monthly_target: float = 500.0) -> str:
    if monthly_income >= monthly_target:
        return "cash_out_allowed"
    return "reinvest_recommended"


def run_dividend_pipeline(root_dir: Path) -> tuple[Path, Path]:
    data_dir = root_dir / "data"
    out_dir = data_dir / "out"
    out_dir.mkdir(parents=True, exist_ok=True)

    positions = pd.read_csv(out_dir / "unified_positions.csv")
    dividends = load_dividend_events(str(data_dir / "sample_imports" / "dividend_events.csv"))
    monthly = project_monthly_dividend_income(positions, dividends)
    monthly["policy"] = monthly["projected_income"].apply(recommend_reinvest_vs_cash)
    monthly_path = out_dir / "monthly_dividend_projection.csv"
    monthly.to_csv(monthly_path, index=False)
    return monthly_path, out_dir / "unified_positions.csv"
