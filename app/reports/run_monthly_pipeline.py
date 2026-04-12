from pathlib import Path
import sys

import pandas as pd

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.append(str(ROOT))

from app.core.build_unified_ledger import main as build_ledger
from app.core.env_utils import load_project_env
from app.dividends.dividend_engine import run_dividend_pipeline
from app.reports.validate_broker_sync import validate_positions
from app.risk.protection_engine import apply_high_watermark_rules, recommend_position_scaler


def _make_synthetic_equity_curve(positions: pd.DataFrame) -> pd.DataFrame:
    total = float(positions["position_value_usd"].sum())
    values = [
        total * 0.98,
        total * 1.01,
        total * 1.04,
        total * 1.00,
        total * 0.96,
        total * 0.93,
        total * 0.95,
    ]
    dates = pd.date_range("2026-04-01", periods=len(values), freq="D")
    return pd.DataFrame({"timestamp": dates.astype(str), "portfolio_value": values})


def render_monthly_markdown(root_dir: Path, risk_df: pd.DataFrame, dividend_df: pd.DataFrame) -> Path:
    out_path = root_dir / "data" / "out" / "monthly_summary.md"
    latest = risk_df.iloc[-1]
    projected = float(dividend_df["projected_income"].sum())
    action = str(latest["action"])
    scaler = recommend_position_scaler(latest)

    content = f"""# Monthly Portfolio Summary

- Latest protection action: `{action}`
- Recommended position scaler: `{scaler:.2f}`
- Current drawdown: `{float(latest['drawdown']):.4f}`
- Floor breach: `{bool(latest['breach_floor'])}`
- Projected monthly dividend income: `${projected:,.2f}`
"""
    out_path.write_text(content, encoding="utf-8")
    return out_path


def main():
    root = ROOT
    load_project_env(root)
    out_dir = root / "data" / "out"
    out_dir.mkdir(parents=True, exist_ok=True)

    build_ledger()
    monthly_dividend_path, unified_path = run_dividend_pipeline(root)

    positions = pd.read_csv(unified_path)
    validated = validate_positions(positions)
    validated.to_csv(out_dir / "broker_validation.csv", index=False)
    equity = _make_synthetic_equity_curve(positions)
    risk_df = apply_high_watermark_rules(equity)
    risk_path = out_dir / "risk_actions.csv"
    risk_df.to_csv(risk_path, index=False)

    dividend_df = pd.read_csv(monthly_dividend_path)
    report_path = render_monthly_markdown(root, risk_df, dividend_df)

    print(f"Wrote reports:\n- {risk_path}\n- {monthly_dividend_path}\n- {report_path}")


if __name__ == "__main__":
    main()
