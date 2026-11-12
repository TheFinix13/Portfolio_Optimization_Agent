"""Route behaviour for the assets hub, driven by the fixture dataset."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from app.web.main import app


@pytest.fixture
def client(fixture_dir, monkeypatch):
    monkeypatch.setenv("PORTFOLIO_PRIVATE_DIR", str(fixture_dir))
    with TestClient(app) as test_client:
        yield test_client


def test_page_is_a_static_shell(client):
    response = client.get("/assets")
    assert response.status_code == 200
    body = response.text
    assert "Assets hub" in body
    assert "Analysis, not advice" in body
    assert "/static/hub.css" in body
    assert "/static/hub.js" in body
    # No figure is baked into the HTML; the shell is safe to cache or share.
    assert "150.00" not in body


def test_root_redirects_to_the_hub(client):
    response = client.get("/", follow_redirects=False)
    assert response.status_code in (302, 307)
    assert response.headers["location"] == "/assets"


def test_static_assets_are_served(client):
    for path in ("/static/hub.css", "/static/hub.js"):
        response = client.get(path)
        assert response.status_code == 200
        assert response.text.strip()


def test_hub_payload_has_every_view(client):
    payload = client.get("/api/hub").json()
    assert set(payload) == {"meta", "overview", "assets", "desk", "timeline", "income", "risk", "basic"}
    assert payload["meta"]["position_count"] == 4
    assert payload["meta"]["synthetic"] is False
    assert payload["overview"]["totals"]["value_usd"] == 390.0


@pytest.mark.parametrize(
    "path",
    [
        "/api/hub/meta",
        "/api/hub/overview",
        "/api/hub/assets",
        "/api/hub/desk",
        "/api/hub/timeline",
        "/api/hub/income",
        "/api/hub/risk",
    ],
)
def test_each_view_endpoint_answers(client, path):
    response = client.get(path)
    assert response.status_code == 200
    assert response.json()


def test_asset_detail_lookup_is_case_insensitive(client):
    response = client.get("/api/hub/assets/ALPHA/zza")
    assert response.status_code == 200
    assert response.json()["symbol"] == "ZZA"


def test_asset_detail_404s_on_an_unknown_holding(client):
    assert client.get("/api/hub/assets/alpha/NOPE").status_code == 404


def test_dataset_is_resolved_per_request(client, tmp_path, monkeypatch):
    monkeypatch.setenv("PORTFOLIO_PRIVATE_DIR", str(tmp_path / "gone"))
    payload = client.get("/api/hub/meta").json()
    assert payload["position_count"] == 0
    assert "holdings.csv" in payload["missing_files"]


def test_synthetic_mode_loads_the_committed_sample(client, monkeypatch):
    monkeypatch.setenv("PORTFOLIO_SYNTHETIC", "1")
    payload = client.get("/api/hub/meta").json()
    assert payload["synthetic"] is True
    assert payload["position_count"] > 0
    assert payload["source_dir_name"] == "synthetic_hub"


@pytest.fixture
def synthetic_client(client, monkeypatch):
    monkeypatch.setenv("PORTFOLIO_SYNTHETIC", "1")
    return client


def test_price_path_in_synthetic_mode_is_offline(synthetic_client, monkeypatch):
    import app.core.price_history as ph

    monkeypatch.setattr(ph, "yfinance_fetcher", lambda *a, **k: (_ for _ in ()).throw(AssertionError("network")))
    response = synthetic_client.get("/api/hub/prices/QVFX?broker=alder")
    assert response.status_code == 200
    body = response.json()
    assert body["state"] == "ok"
    assert body["source"] == "synthetic"
    assert body["indexed"][0] == 100.0


def test_price_grid_lists_one_broker(synthetic_client):
    body = synthetic_client.get("/api/hub/prices?broker=cedar").json()
    assert body["paths"]
    assert {p["broker"] for p in body["paths"]} == {"cedar"}


def test_price_path_404s_on_an_unknown_symbol(synthetic_client):
    assert synthetic_client.get("/api/hub/prices/NOPE").status_code == 404


def test_analysis_route_in_synthetic_mode(synthetic_client):
    body = synthetic_client.get("/api/hub/analysis").json()
    assert body["book_backcast"]["n_days"] > 20
    assert len(body["correlation"]["symbols"]) == 10
    assert body["concentration"]["effective_n"] > 1


def test_no_order_or_write_route_exists(client):
    schema = client.get("/openapi.json").json()["paths"]
    assert not any("order" in path or "trade" in path for path in schema)
    writes = {(path, method.upper()) for path, item in schema.items() for method in item if method.upper() != "GET"}
    # The one write is a paper approve/deny appended to the proposal ledger.
    assert writes == {("/api/hub/decisions/{proposal_id}", "POST")}
