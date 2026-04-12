from pathlib import Path

import pandas as pd


def validate_positions(df: pd.DataFrame) -> pd.DataFrame:
    checks = []
    for _, row in df.iterrows():
        problems = []
        if float(row["quantity"]) < 0:
            problems.append("negative_quantity")
        if float(row["market_price"]) <= 0:
            problems.append("non_positive_price")
        if str(row["currency"]).strip() == "":
            problems.append("missing_currency")
        checks.append(",".join(problems))
    out = df.copy()
    out["validation_flags"] = checks
    out["is_valid"] = out["validation_flags"].eq("")
    return out


def main():
    root = Path(__file__).resolve().parents[2]
    unified_path = root / "data" / "out" / "unified_positions.csv"
    out_path = root / "data" / "out" / "broker_validation.csv"

    df = pd.read_csv(unified_path)
    checked = validate_positions(df)
    checked.to_csv(out_path, index=False)

    summary = (
        checked.groupby("platform", as_index=False)["is_valid"]
        .mean()
        .rename(columns={"is_valid": "valid_ratio"})
    )
    print("Broker validation summary:")
    print(summary.to_string(index=False))
    print(f"\nWrote: {out_path}")


if __name__ == "__main__":
    main()
