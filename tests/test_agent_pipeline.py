"""Evidence cards, monitors, the append-only ledger, scoring and the routes.

Price histories are injected, or synthetic, so no test touches the network.
The ledger folder is a temp path set by the autouse fixture in conftest.
"""

from __future__ import annotations

import json
import os
import tempfile
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.agent import ledger
from app.agent.evidence import build_evidence, card_key, price_metrics
from app.agent.monitors import build_monitors
from app.agent.propose import build_decisions, record_decision
from app.agent.score import horizon_return, score_ledger, slice_paths
from app.core.price_history import PriceSeries
from app.core.private_loader import REPO_ROOT, load_dataset
from app.web.main import app

NOW = datetime(2026, 10, 28, 12, 0, tzinfo=timezone.utc)


def business_days(start: str, n: int) -> list[str]:
    out, day = [], date.fromisoformat(start)
    while len(out) < n:
        if day.weekday() < 5:
            out.append(day.isoformat())
        day += timedelta(days=1)
    return out


def series(symbol: str, start: str, closes: list[float]) -> PriceSeries:
    return PriceSeries(symbol=symbol, dates=business_days(start, len(closes)), closes=closes, source="cache")


@pytest.fixture
def synthetic():
    return load_dataset(synthetic=True)


# ---------- evidence ----------

def test_price_metrics_measure_the_52_week_high():
    closes = [100.0] * 100 + [150.0] + [120.0] * 200
    s = series("ZZA", "2025-09-01", closes)
    m = price_metrics(s, s.dates[-1])
    assert m["high"] == 150.0
    assert m["under_high_pct"] == pytest.approx(-20.0)
    assert m["full_year"] is True
    assert m["window_label"] == "52-week high"
    assert m["vol_annual_pct"] > 0
    assert m["age_days"] == 0


def test_short_history_says_so():
    s = series("ZZA", "2026-08-03", [10.0, 11.0, 9.0, 10.0])
    m = price_metrics(s, s.dates[-1])
    assert m["full_year"] is False
    assert m["window_label"].startswith("high since 2026-08-03")
    assert price_metrics(None, "2026-10-27")["state"] == "none"


def test_synthetic_evidence_is_deterministic(synthetic):
    a, _ = build_evidence(synthetic, today=date(2026, 10, 28))
    b, _ = build_evidence(synthetic, today=date(2026, 10, 28))
    assert a == b
    assert len(a) == len(synthetic.holdings)
    with_research = [c for c in a.values() if c["research"]]
    assert 0 < len(with_research) < len(a)
    assert all(c["research_source"] == "synthetic" for c in with_research)
    exits = [c["symbol"] for c in a.values() if c["thesis"]["break"]]
    assert exits == ["ZZQQLONGNAME"]
    for c in a.values():
        assert c["class_weight"]["after_pct"] > c["class_weight"]["before_pct"]
        assert c["theme_weight"]["after_pct"] >= c["theme_weight"]["before_pct"] or c["theme_weight"]["before_pct"] > 99


def test_real_mode_merges_the_research_table(dataset, fixture_dir):
    (fixture_dir / "research_table.json").write_text(
        json.dumps([{"ticker": "ZZA", "tier": 2, "bucket": "Fixture bucket", "flags": ["BIG_RUN"], "note": "fixture", "price": 1.0}]),
        encoding="utf-8",
    )
    (fixture_dir / "exit_triggers.json").write_text(json.dumps({"ZZB": {"reason": "Fixture thesis broke", "written": "2026-10-01"}}), encoding="utf-8")
    hist = {"ZZA": series("ZZA", "2025-10-01", [10.0] * 260), "QRDX": series("QRDX", "2025-10-01", [5.0] * 260)}
    cards, _ = build_evidence(dataset, histories=hist, today=date(2026, 10, 28))
    zza = cards[card_key("alpha", "ZZA")]
    assert zza["research"]["tier"] == 2
    assert zza["research"]["flags"] == ["BIG_RUN"]
    assert "price" not in zza["research"]  # only the tier fields are merged
    assert cards[card_key("alpha", "ZZB")]["thesis"]["break"] is True
    assert cards[card_key("beta", "QRDX")]["research"] is None
    # ZZA has a buy ticket dated 2025-03-05.
    assert zza["last_tranche"]["source"] == "buy ticket"
    assert zza["last_tranche"]["days_since"] == (date(2026, 10, 28) - date(2025, 3, 5)).days
    assert cards[card_key("alpha", "ZZB")]["last_tranche"]["days_since"] is None


# ---------- monitors ----------

def test_monitors_stage_and_breaches(dataset):
    hist = {
        "ZZA": series("ZZA", "2025-03-05", [100.0] * 20 + [110.0] + [88.0] * 20),
        "QRDX": series("QRDX", "2025-04-10", [50.0] * 41),
    }
    m = build_monitors(dataset, histories=hist)
    assert m["stage"]["measured"] is True
    assert m["stage"]["drawdown_pct"] < -5.0
    assert m["stage"]["value"] == 1 + (m["stage"]["drawdown_pct"] <= -10) + (m["stage"]["drawdown_pct"] <= -20)
    kinds = {b["kind"] for b in m["breaches"]}
    # Fixture weights are 38%, 26%, 21% and 15% of a four-name book.
    assert "position" in kinds
    assert "cash" in kinds
    assert m["cash"]["below"] is True
    assert all(c["state"] for c in m["caps"])
    assert m["theme_lines"]["look_through"] is False
    assert m["calibration_note"] == "proposed threshold, not calibrated"


# ---------- ledger ----------

def _lines(path: Path) -> list[str]:
    return path.read_text(encoding="utf-8").splitlines()


def test_one_proposal_per_position_and_the_ledger_only_grows(synthetic):
    out = build_decisions(synthetic, now=NOW)
    assert len(out["proposals"]) == len(synthetic.holdings)
    assert sum(out["counts"].values()) == len(synthetic.holdings)
    assert out["frame"].startswith("Paper decisions.")
    path = ledger.ledger_dir(synthetic) / ledger.PROPOSALS_FILE
    first = _lines(path)
    assert len(first) == len(synthetic.holdings)

    again = build_decisions(synthetic, now=NOW + timedelta(hours=1))
    assert [p["id"] for p in again["proposals"]] == [p["id"] for p in out["proposals"]]
    assert _lines(path) == first

    target = next(p for p in out["proposals"] if p["action"] != "do_nothing")
    decided = record_decision(synthetic, target["id"], "approve", now=NOW + timedelta(hours=2))
    assert decided["status"] == "approved"
    assert "manual execution in the broker app" in decided["note"]
    grown = _lines(path)
    assert grown[: len(first)] == first
    assert json.loads(grown[-1]) == {"event": "decided", "id": target["id"], "decision": "approve", "decided_at": "2026-10-28T14:00:00+00:00"}

    view = build_decisions(synthetic, now=NOW + timedelta(hours=3))
    shown = next(p for p in view["proposals"] if p["id"] == target["id"])
    assert shown["status"] == "approved"

    with pytest.raises(ValueError):
        record_decision(synthetic, target["id"], "deny", now=NOW + timedelta(hours=4))
    with pytest.raises(KeyError):
        record_decision(synthetic, "p-nope", "approve", now=NOW)


def test_proposals_expire_after_a_day_and_are_then_renewed(synthetic):
    out = build_decisions(synthetic, now=NOW)
    pid = out["proposals"][0]["id"]
    with pytest.raises(ValueError, match="expired"):
        record_decision(synthetic, pid, "approve", now=NOW + timedelta(hours=25))
    later = build_decisions(synthetic, now=NOW + timedelta(hours=25))
    assert pid not in {p["id"] for p in later["proposals"]}
    assert all(p["status"] == "proposed" for p in later["proposals"])


def test_synthetic_ledger_never_lands_in_the_repo(synthetic, monkeypatch):
    monkeypatch.delenv("PORTFOLIO_AGENT_DIR")
    where = ledger.ledger_dir(synthetic)
    assert where.is_relative_to(Path(tempfile.gettempdir()))
    assert not where.resolve().is_relative_to(REPO_ROOT)


def test_real_mode_writes_beside_the_private_dataset(dataset, monkeypatch):
    monkeypatch.delenv("PORTFOLIO_AGENT_DIR")
    assert ledger.ledger_dir(dataset) == dataset.source_dir


def test_missing_private_folder_is_never_created(tmp_path, monkeypatch):
    monkeypatch.delenv("PORTFOLIO_AGENT_DIR")
    gone = tmp_path / "gone"
    out = build_decisions(load_dataset(gone, synthetic=False), now=NOW)
    assert out["proposals"] == []
    assert out["ledger"]["persisted"] is False
    assert not gone.exists()


def test_blocked_or_allowed_table_is_written(synthetic):
    build_decisions(synthetic, now=NOW)
    rows = ledger.read_events(ledger.ledger_dir(synthetic) / ledger.TELEMETRY_FILE)
    assert rows
    assert {r["decision"] for r in rows} <= {"blocked", "allowed"}
    assert all(r["layer"] and r["proposal_id"].startswith("p-") for r in rows)


# ---------- scoring ----------

def test_slice_paths_follow_the_table():
    assert slice_paths("add_tranche", "approve", 0.1, 0.04) == (0.1, 0.0, 0.04)
    assert slice_paths("add_tranche", "deny", 0.1, 0.04) == (0.0, 0.0, 0.04)
    assert slice_paths("trim_review", "approve", -0.2, 0.0) == (0.0, -0.2, 0.0)
    assert slice_paths("trim_review", "deny", -0.2, 0.0) == (-0.2, -0.2, 0.0)
    assert slice_paths("do_nothing", None, 0.05, 0.02) == (0.05, 0.05, 0.02)


def test_horizon_return_waits_for_the_horizon():
    # 20 business days end on 28 Jan; the first close on or after 31 Jan is 110.
    s = series("ZZA", "2026-01-01", [100.0] * 20 + [110.0] * 10)
    assert horizon_return(s, "2026-01-01", 30) == pytest.approx(0.10)
    assert horizon_return(s, "2026-01-01", 90) is None


def test_scores_are_stored_once_when_matured(synthetic):
    out = build_decisions(synthetic, now=NOW)
    pid = out["proposals"][0]["id"]
    record_decision(synthetic, pid, "deny", now=NOW)
    later = NOW + timedelta(days=40)
    hist = {s: series(s, "2026-10-28", [100.0] * 20 + [105.0] * 20) for s in {h.symbol for h in synthetic.holdings}}
    first = score_ledger(synthetic, histories=hist, now=later)
    assert first["decided"] == 1
    assert first["new"] == 1  # 30 days matured; 90 and 180 pending
    assert first["pending"] == 2
    again = score_ledger(synthetic, histories=hist, now=later)
    assert again["new"] == 0
    rows = ledger.read_events(ledger.ledger_dir(synthetic) / ledger.SCORES_FILE)
    assert len(rows) == 1 and rows[0]["horizon_days"] == 30
    assert rows[0]["symbol_return_pct"] == pytest.approx(5.0)


# ---------- income ----------

def test_income_lines_pair_gross_and_withholding(payload):
    by = {(r["broker"], r["symbol"]): r for r in payload["income"]["by_asset"]}
    zza = by[("alpha", "ZZA")]["lines"]
    assert zza == [
        {
            "date": "2026-01-15",
            "per_share_usd": 0.5,
            "gross_usd": 2.0,
            "withheld_usd": -0.6,
            "withholding": "US non-resident tax",
            "source": "statement",
            "net_usd": 1.4,
            "withheld_rate_pct": 30.0,
        }
    ]
    gld = by[("beta", "QRDX")]
    assert gld["lines"][0]["withheld_usd"] is None  # no line in the feed: a dash, not a zero
    assert gld["lines"][0]["withheld_rate_pct"] is None
    assert gld["has_withholding_line"] is False
    assert payload["income"]["positions_without_dividend"] == 2


# ---------- routes ----------

@pytest.fixture
def synthetic_client(monkeypatch):
    monkeypatch.setenv("PORTFOLIO_SYNTHETIC", "1")
    with TestClient(app) as client:
        yield client


def test_decisions_route_and_paper_approval(synthetic_client):
    body = synthetic_client.get("/api/hub/decisions").json()
    assert body["frame"] == "Paper decisions. Nothing here places an order; execution is manual in the broker app."
    assert body["monitors"]["stage"]["value"] in (0, 1, 2, 3)
    target = next(p for p in body["proposals"] if p["action"] == "exit_review")
    ok = synthetic_client.post(f"/api/hub/decisions/{target['id']}", json={"decision": "approve"})
    assert ok.status_code == 200
    assert ok.json()["status"] == "approved"
    assert "manual execution in the broker app" in ok.json()["note"]
    assert synthetic_client.post(f"/api/hub/decisions/{target['id']}", json={"decision": "deny"}).status_code == 409
    assert synthetic_client.post("/api/hub/decisions/p-unknown", json={"decision": "approve"}).status_code == 404
    assert synthetic_client.post(f"/api/hub/decisions/{target['id']}", json={"decision": "buy"}).status_code == 422


def test_no_order_route_exists():
    paths = {getattr(r, "path", "") for r in app.routes}
    assert not any("order" in p or "execute" in p or "trade" in p for p in paths)


def test_monitors_and_evidence_routes(synthetic_client):
    m = synthetic_client.get("/api/hub/monitors").json()
    assert {"stage", "caps", "breaches", "cash"} <= set(m)
    card = synthetic_client.get("/api/hub/evidence/alder/ZZQQLONGNAME").json()
    assert card["thesis"]["break"] is True
    assert synthetic_client.get("/api/hub/evidence/alder/NOPE").status_code == 404
    # Reading monitors or evidence writes nothing.
    assert not (Path(os.environ["PORTFOLIO_AGENT_DIR"]) / ledger.PROPOSALS_FILE).exists()
