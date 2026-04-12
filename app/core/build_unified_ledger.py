from pathlib import Path
import sys
import json
from datetime import datetime, UTC

import pandas as pd

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.append(str(ROOT))

from app.connectors import (
    CedarCSVConnector,
    MapleCSVConnector,
    BirchCSVConnector,
    AlderCSVConnector,
)
from app.core.env_utils import load_project_env


DATA_DIR = ROOT / "data"
SAMPLE_DIR = DATA_DIR / "sample_imports"
OUT_DIR = DATA_DIR / "out"


def normalize_to_usd(df: pd.DataFrame, fx_map: dict[str, float]) -> pd.DataFrame:
    out = df.copy()
    out["fx_to_usd"] = out["currency"].map(fx_map).fillna(1.0)
    out["market_price_usd"] = out["market_price"] * out["fx_to_usd"]
    out["position_value_usd"] = out["quantity"] * out["market_price_usd"]
    out["cost_basis_usd"] = out["quantity"] * out["avg_cost"] * out["fx_to_usd"]
    out["unrealized_pnl_usd"] = out["position_value_usd"] - out["cost_basis_usd"]
    return out


def build_unified_positions() -> pd.DataFrame:
    connectors = [
        AlderCSVConnector(str(SAMPLE_DIR / "alder_positions.csv")),
        CedarCSVConnector(str(SAMPLE_DIR / "cedar_positions.csv")),
        BirchCSVConnector(str(SAMPLE_DIR / "birch_positions.csv")),
        MapleCSVConnector(str(SAMPLE_DIR / "maple_positions.csv")),
    ]
    frames = []
    cedar_snapshot = {}
    for c in connectors:
        if c.csv_path.exists():
            df = c.fetch_positions()
            frames.append(df)
            if getattr(c, "platform_name", "") == "cedar":
                cedar_snapshot = getattr(c, "last_account_snapshot", {})
    if not frames:
        return pd.DataFrame()
    unified = pd.concat(frames, ignore_index=True)
    fx_map = {"USD": 1.0, "NGN": 1.0 / 1500.0, "SGD": 0.74, "HKD": 0.128}
    unified = normalize_to_usd(unified, fx_map=fx_map)
    if cedar_snapshot:
        snapshot_path = OUT_DIR / "cedar_account_snapshot.json"
        snapshot_path.write_text(json.dumps(cedar_snapshot, indent=2), encoding="utf-8")
    return unified


def main():
    load_project_env(ROOT)
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    unified = build_unified_positions()
    if unified.empty:
        raise ValueError("No connector data found. Add broker CSVs or valid API credentials.")
    unified_path = OUT_DIR / "unified_positions.csv"
    unified.to_csv(unified_path, index=False)

    summary = (
        unified.groupby("platform", as_index=False)["position_value_usd"].sum()
        .rename(columns={"position_value_usd": "total_value_usd"})
        .sort_values("total_value_usd", ascending=False)
    )
    summary_path = OUT_DIR / "platform_summary.csv"
    summary.to_csv(summary_path, index=False)
    sync_summary = (
        unified.groupby("platform", as_index=False)
        .agg(
            row_count=("symbol", "count"),
            total_value_usd=("position_value_usd", "sum"),
            data_source=("data_source", "first"),
        )
        .sort_values("platform")
    )
    sync_status = {
        "generated_at_utc": datetime.now(UTC).isoformat(),
        "platforms": sync_summary.to_dict(orient="records"),
    }
    sync_status_path = OUT_DIR / "sync_status.json"
    sync_status_path.write_text(json.dumps(sync_status, indent=2), encoding="utf-8")
    print(f"Wrote unified ledger:\n- {unified_path}\n- {summary_path}")


if __name__ == "__main__":
    main()
