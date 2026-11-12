from pathlib import Path
import json

import pandas as pd
from fastapi import FastAPI
from fastapi.responses import HTMLResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles

from app.core.env_utils import load_project_env
from app.web.assets_hub import STATIC_DIR
from app.web.assets_hub import router as assets_hub_router


ROOT = Path(__file__).resolve().parents[2]
OUT_DIR = ROOT / "data" / "out"
load_project_env(ROOT)
app = FastAPI(title="Global Portfolio Assistant API", version="0.1.0")
app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")
app.include_router(assets_hub_router)


@app.get("/", include_in_schema=False)
def root() -> RedirectResponse:
    return RedirectResponse(url="/assets")


@app.get("/health")
def health():
    return {"status": "ok"}


@app.get("/portfolio/positions")
def portfolio_positions():
    path = OUT_DIR / "unified_positions.csv"
    if not path.exists():
        return {"error": "Run build_unified_ledger first"}
    df = pd.read_csv(path)
    return {"rows": df.to_dict(orient="records")}


@app.get("/portfolio/summary")
def portfolio_summary():
    path = OUT_DIR / "platform_summary.csv"
    if not path.exists():
        return {"error": "Run build_unified_ledger first"}
    df = pd.read_csv(path)
    total = float(df["total_value_usd"].sum())
    return {"total_value_usd": total, "by_platform": df.to_dict(orient="records")}


@app.get("/dividends/projection")
def dividends_projection():
    path = OUT_DIR / "monthly_dividend_projection.csv"
    if not path.exists():
        return {"error": "Run monthly pipeline first"}
    df = pd.read_csv(path)
    return {"rows": df.to_dict(orient="records")}


@app.get("/risk/latest")
def risk_latest():
    path = OUT_DIR / "risk_actions.csv"
    if not path.exists():
        return {"error": "Run monthly pipeline first"}
    df = pd.read_csv(path)
    latest = df.iloc[-1].to_dict()
    return {"latest": latest}


@app.get("/portfolio/broker/{platform}")
def portfolio_by_broker(platform: str):
    path = OUT_DIR / "unified_positions.csv"
    if not path.exists():
        return {"error": "Run build_unified_ledger first"}
    df = pd.read_csv(path)
    view = df[df["platform"].str.lower() == platform.lower()].copy()
    if view.empty:
        return {"error": f"No rows for platform: {platform}"}
    total = float(view["position_value_usd"].sum())
    return {"platform": platform, "total_value_usd": total, "rows": view.to_dict(orient="records")}


@app.get("/validation/brokers")
def broker_validation():
    path = OUT_DIR / "broker_validation.csv"
    if not path.exists():
        return {"error": "Run monthly pipeline first"}
    df = pd.read_csv(path)
    summary = (
        df.groupby("platform", as_index=False)["is_valid"]
        .mean()
        .rename(columns={"is_valid": "valid_ratio"})
    )
    return {"summary": summary.to_dict(orient="records"), "rows": df.to_dict(orient="records")}


@app.get("/portfolio/cedar/account")
def cedar_account_snapshot():
    path = OUT_DIR / "cedar_account_snapshot.json"
    if not path.exists():
        return {"error": "Run build_unified_ledger first"}
    return json.loads(path.read_text(encoding="utf-8"))


@app.get("/sync/status")
def sync_status():
    path = OUT_DIR / "sync_status.json"
    if not path.exists():
        return {"error": "Run build_unified_ledger first"}
    return json.loads(path.read_text(encoding="utf-8"))


@app.get("/dashboard", response_class=HTMLResponse)
def dashboard():
    summary_path = OUT_DIR / "platform_summary.csv"
    validation_path = OUT_DIR / "broker_validation.csv"
    positions_path = OUT_DIR / "unified_positions.csv"
    if not summary_path.exists() or not positions_path.exists():
        return HTMLResponse("<h2>Run pipeline first: python3 app/reports/run_monthly_pipeline.py</h2>", status_code=200)

    summary_df = pd.read_csv(summary_path)
    positions_df = pd.read_csv(positions_path)
    validation_df = pd.read_csv(validation_path) if validation_path.exists() else pd.DataFrame()
    cedar_snapshot_path = OUT_DIR / "cedar_account_snapshot.json"
    cedar_snapshot = {}
    if cedar_snapshot_path.exists():
        cedar_snapshot = json.loads(cedar_snapshot_path.read_text(encoding="utf-8"))

    summary_html = summary_df.to_html(index=False)
    alder_html = positions_df[positions_df["platform"] == "alder"].to_html(index=False)
    cedar_html = positions_df[positions_df["platform"] == "cedar"].to_html(index=False)
    validation_html = validation_df.to_html(index=False) if not validation_df.empty else "<p>No validation file yet.</p>"
    cedar_portfolio = cedar_snapshot.get("portfolio", {})
    cedar_breakdown = cedar_snapshot.get("breakdown", {})
    cedar_info_html = (
        f"<ul>"
        f"<li>Data Source: {cedar_snapshot.get('data_source', 'unknown')}</li>"
        f"<li>actual_value: {cedar_portfolio.get('actual_value')}</li>"
        f"<li>cash: {cedar_portfolio.get('cash')}</li>"
        f"<li>unsettled_cash: {cedar_portfolio.get('unsettled_cash')}</li>"
        f"<li>withdrawal_cash: {cedar_portfolio.get('withdrawal_cash')}</li>"
        f"<li>equity_value: {cedar_breakdown.get('equity_value')}</li>"
        f"</ul>"
    )
    sync_status_path = OUT_DIR / "sync_status.json"
    sync_info_html = "<p>No sync status yet.</p>"
    if sync_status_path.exists():
        sync_payload = json.loads(sync_status_path.read_text(encoding="utf-8"))
        sync_rows = pd.DataFrame(sync_payload.get("platforms", []))
        sync_info_html = (
            f"<p>Last sync (UTC): {sync_payload.get('generated_at_utc')}</p>"
            + (sync_rows.to_html(index=False) if not sync_rows.empty else "<p>No platform rows.</p>")
        )

    return f"""
    <html>
      <head><title>Global Portfolio Dashboard</title></head>
      <body>
        <h1>Global Portfolio Dashboard</h1>
        <p>Pipeline output only. The private assets hub is at <a href="/assets">/assets</a>.</p>
        <h2>Platform Summary</h2>
        {summary_html}
        <h2>Alder Positions</h2>
        {alder_html}
        <h2>Cedar Positions</h2>
        {cedar_html}
        <h2>Cedar Account Snapshot</h2>
        {cedar_info_html}
        <h2>Sync Status</h2>
        {sync_info_html}
        <h2>Validation Checks</h2>
        {validation_html}
      </body>
    </html>
    """
