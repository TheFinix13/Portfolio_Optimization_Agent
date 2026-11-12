"""Card refresh: sources, dry run vs apply, sticky verdict check, private paths. No network."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

import card_fixtures as fx
from app.agent import refresh_cards as rc
from app.agent.card_sources import Sources, filter_company_facts

TICKERS = ("QWBX", "QMPX", "QMWX", "QKRX")


def _routes():
    drops = {"2026-09-24": -9.0, "2026-05-07": -12.0}
    return {
        "chart/QWBX": fx.yahoo_payload("QWBX", drops, dividends=[("2026-09-01", 0.5)]),
        "chart/QMPX": fx.yahoo_payload("QMPX", {"2026-10-27": -14.0}),
        "chart/QMWX": fx.yahoo_payload("QMWX", {"2026-02-23": -16.0}),
        "chart/QKRX": fx.yahoo_payload("QKRX", {"2026-06-29": -6.5}, splits=[("2026-06-29", 1907, 2000)]),
        "company_tickers.json": {
            str(i): {"cik_str": i + 1, "ticker": t, "title": t} for i, t in enumerate(TICKERS)
        },
        "CIK0000000001": fx.edgar_document(fx.zts_facts()),
        "CIK0000000002": fx.edgar_document(fx.xyl_facts()),
        "CIK0000000003": fx.edgar_document(fx.nvo_facts()),
        "CIK0000000004": fx.edgar_document(fx.hon_facts()),
    }


@pytest.fixture
def private(tmp_path, monkeypatch):
    folder = tmp_path / "private-dataset"
    folder.mkdir()
    monkeypatch.setenv("PORTFOLIO_PRIVATE_DIR", str(folder))
    return folder


def _cli(*args, http=None):
    http = http or fx.fake_http(_routes())
    code = rc.main(["--today", fx.TODAY.isoformat(), *args], http_get=http, now=fx.NOW)
    return code, http


def _tree(folder: Path) -> list[str]:
    return sorted(str(p.relative_to(folder)) for p in folder.rglob("*"))


def test_dry_run_writes_nothing_at_all(private, capsys):
    code, http = _cli("--tickers", "QWBX,QKRX")
    assert code == 0
    assert _tree(private) == []  # no cards, no cache
    assert http.calls  # it did fetch (through the fake) to show what it would do
    out = capsys.readouterr().out
    assert "DRY RUN" in out and "would write" in out and "SHARE_COUNT_BREAK" in out


def test_apply_writes_cards_beside_the_private_dataset_and_a_cache(private, capsys):
    code, _ = _cli("--apply")  # no cards yet: the four reference tickers
    assert code == 0
    cards = {p.stem for p in (private / "cards").glob("*.json")}
    assert cards == set(TICKERS)
    assert (private / "card_cache" / "QKRX.yahoo.json").exists()
    sec_cache = json.loads((private / "card_cache" / "QKRX.sec.json").read_text())
    assert "us-gaap:Revenues" not in sec_cache["facts"]  # filtered to the tags we read
    hon = json.loads((private / "cards" / "QKRX.json").read_text())
    assert hon["as_of"] == "2026-11-01"
    assert "SHARE_COUNT_BREAK" in hon["flags"]
    assert hon["data_dates"]["price"] == fx.LAST_DAY.isoformat()
    assert hon["data_dates"]["fundamentals"] == "2026-10-22"
    nvo = json.loads((private / "cards" / "QMWX.json").read_text())
    assert "NOT_FOUND_DEBT" in nvo["flags"] and nvo["fundamentals"]["debt"]["status"] == "not found"
    for name in TICKERS:
        text = (private / "cards" / f"{name}.json").read_text()
        errors, warnings = rc.find_balance_risks(json.loads(text))
        assert errors == [] and warnings == []


def test_refresh_never_changes_verdict_fields_and_is_idempotent(private):
    cards = private / "cards"
    cards.mkdir()
    original = {
        "ticker": "QWBX", "name": "Zoetis", "verdict": "WAIT", "size_now_usd": 0,
        "steps_usd": [25, 25], "conditions": ["next report out, guidance not cut"],
        "next_review_date": "2027-02-15", "peers": ["IDXX"], "overlap_pct": {"theme": 1.0, "name": 0.0},
        "source_list": ["SEC 10-Q"], "flags": ["DATA_CONFLICT"], "debt_manual_source": "n/a",
    }
    (cards / "QWBX.json").write_text(json.dumps(original))
    assert _cli("--apply", "--tickers", "QWBX")[0] == 0
    first = json.loads((cards / "QWBX.json").read_text())
    for key in ("verdict", "size_now_usd", "steps_usd", "conditions", "next_review_date", "peers", "overlap_pct", "source_list", "name"):
        assert first[key] == original[key], key
    assert first["flags"] == ["DATA_CONFLICT"]
    assert first["units_per_step"] == [round(25 / first["market"]["last_close"], 3)] * 2
    assert _cli("--apply", "--tickers", "QWBX")[0] == 0
    second = json.loads((cards / "QWBX.json").read_text())
    first.pop("refresh"), second.pop("refresh")
    assert first == second


def test_new_card_is_seeded_with_the_markdown_verdict_only(private):
    cards = private / "cards"
    cards.mkdir()
    (cards / "QMPX.md").write_text("# QMPX card\n\n**Verdict: CANDIDATE TO ADD, small and in two steps.** Suggested size: **$25 now**\n")
    assert _cli("--apply", "--tickers", "QMPX")[0] == 0
    card = json.loads((cards / "QMPX.json").read_text())
    assert card["verdict"] == "CANDIDATE"
    assert card["size_now_usd"] is None and card["steps_usd"] == []
    assert "Sizes, conditions" in card["seed_note"]
    assert (cards / "QMPX.md").read_text().startswith("# QMPX card")  # markdown untouched


def test_verdict_check_due_is_raised_by_triggers_and_stays_raised(private):
    cards = private / "cards"
    cards.mkdir()
    previous = {
        "ticker": "QWBX", "verdict": "WAIT", "next_review_date": "2026-10-15",
        "data_dates": {"price": "2026-09-01", "fundamentals": "2026-09-30"},
        "flags": [], "verdict_check_due": False,
    }
    (cards / "QWBX.json").write_text(json.dumps(previous))
    http = fx.fake_http({**_routes(), "chart/QWBX": fx.yahoo_payload("QWBX", {"2026-09-24": -9.0}, dividends=[("2026-08-01", 0.5), ("2026-10-01", 0.6)])})
    assert _cli("--apply", "--tickers", "QWBX", http=http)[0] == 0
    card = json.loads((cards / "QWBX.json").read_text())
    assert card["verdict_check_due"] is True
    text = " | ".join(card["verdict_check_reasons"])
    assert "single-day move -9.0% on 2026-09-24" in text
    assert "dividend per share changed 0.5 to 0.6" in text
    assert "next_review_date 2026-10-15 reached" in text
    assert "new filing" not in text  # latest filing in the fixture (30 Sep) is not newer than the stored date
    assert card["verdict"] == "WAIT"
    # a quiet second run does not lower it
    assert _cli("--apply", "--tickers", "QWBX")[0] == 0
    again = json.loads((cards / "QWBX.json").read_text())
    assert again["verdict_check_due"] is True


def test_new_filing_and_share_change_raise_the_check(private):
    cards = private / "cards"
    cards.mkdir()
    (cards / "QKRX.json").write_text(json.dumps({
        "ticker": "QKRX", "verdict": "WAIT",
        "data_dates": {"price": "2026-10-28", "fundamentals": "2026-04-23"}, "flags": [],
    }))
    assert _cli("--apply", "--tickers", "QKRX")[0] == 0
    card = json.loads((cards / "QKRX.json").read_text())
    text = " | ".join(card["verdict_check_reasons"])
    assert "new filing 10-Q filed 2026-10-22" in text
    assert "share count break -50.0% to 2026-06-30" in text


def test_missing_private_path_falls_back_to_the_gitignored_folder(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("PORTFOLIO_PRIVATE_DIR", str(tmp_path / "gone"))
    fallback = tmp_path / "repo-data-private"
    dirs = rc.resolve_dirs(fallback_root=fallback)
    assert dirs.fallback and dirs.private_dir is None
    assert dirs.cards_dir == fallback / "cards"
    results = rc.run(["QWBX"], apply=True, offline=False, dirs=dirs, today=fx.TODAY, now=fx.NOW, http_get=fx.fake_http(_routes()))
    assert results[0].written and (fallback / "cards" / "QWBX.json").exists()
    assert "gitignored fallback" in capsys.readouterr().out


def test_repo_default_fallback_is_under_data_private_and_gitignored(monkeypatch, tmp_path):
    monkeypatch.setenv("PORTFOLIO_PRIVATE_DIR", str(tmp_path / "gone"))
    dirs = rc.resolve_dirs()
    assert dirs.cards_dir == rc.REPO_ROOT / "data" / "private" / "cards"
    rc.ensure_private_target(dirs.cards_dir)  # allowed
    with pytest.raises(ValueError):
        rc.ensure_private_target(rc.REPO_ROOT / "docs" / "cards")  # inside the repo, not private
    rc.ensure_private_target(tmp_path / "anywhere")  # outside the repo: fine
    assert "data/private/" in (rc.REPO_ROOT / ".gitignore").read_text()


def test_offline_with_no_cache_is_an_error_and_writes_nothing(private, capsys):
    code, http = _cli("--apply", "--offline", "--tickers", "QWBX")
    assert code == 1
    assert http.calls == []
    assert _tree(private) == []
    assert "ERROR" in capsys.readouterr().out


def test_offline_uses_the_seed_cache_of_the_private_pipeline(private):
    seed = private / "research_cache"
    seed.mkdir()
    (seed / "QKRX.yahoo.json").write_text(json.dumps(fx.yahoo_payload("QKRX", splits=[("2026-06-29", 1907, 2000)])))
    (seed / "QKRX.sec.json").write_text(json.dumps(fx.sec_payload(fx.hon_facts())))
    before = (seed / "QKRX.sec.json").read_text()
    code, http = _cli("--apply", "--offline", "--tickers", "QKRX")
    assert code == 0 and http.calls == []
    card = json.loads((private / "cards" / "QKRX.json").read_text())
    assert "SHARE_COUNT_BREAK" in card["flags"]
    assert card["refresh"]["sec"].startswith("seed-cache") and card["refresh"]["yahoo"].startswith("seed-cache")
    assert (seed / "QKRX.sec.json").read_text() == before  # the seed is read-only


def test_live_failure_falls_back_to_stale_cache_and_says_so(private):
    cache = private / "card_cache"
    cache.mkdir()
    (cache / "QWBX.yahoo.json").write_text(json.dumps(fx.yahoo_payload("QWBX", fetched="2026-10-01T00:00:00+00:00")))
    (cache / "QWBX.sec.json").write_text(json.dumps(fx.sec_payload(fx.zts_facts(), fetched="2026-10-01T00:00:00+00:00")))
    code, http = _cli("--apply", "--tickers", "QWBX", http=fx.fake_http({}))
    assert code == 0 and http.calls
    card = json.loads((private / "cards" / "QWBX.json").read_text())
    assert card["refresh"]["yahoo"] == "cache-stale"


def test_fresh_cache_means_no_network_call(private):
    assert _cli("--apply", "--tickers", "QWBX")[0] == 0
    code, http = _cli("--apply", "--tickers", "QWBX", http=fx.fake_http({}))
    assert code == 0 and http.calls == []


def test_sec_calls_use_the_placeholder_user_agent_and_are_throttled(tmp_path):
    seen: list[tuple[str, str]] = []
    sleeps: list[float] = []

    def http_get(url, ua):
        seen.append((url, ua))
        return fx.fake_http(_routes())(url, ua)

    sources = Sources(tmp_path / "c", http_get=http_get, now=fx.NOW, sleep=sleeps.append)
    assert sources.sec("QWBX").origin == "live"
    assert sources.sec("QMPX").origin == "live"
    sec_agents = {ua for url, ua in seen if "sec.gov" in url}
    assert sec_agents == {"PortfolioHubResearch personal-research contact@example.invalid"}
    assert "@gmail" not in "".join(sec_agents)
    assert sleeps  # the gap between SEC requests was enforced


def test_filter_company_facts_keeps_only_tags_it_reads():
    kept = filter_company_facts(fx.edgar_document(fx.hon_facts()))
    assert "dei:EntityCommonStockSharesOutstanding" in kept
    assert "us-gaap:Revenues" not in kept


def test_stale_cards_are_listed_when_not_refreshed(private, capsys):
    cards = private / "cards"
    cards.mkdir()
    (cards / "OLD.json").write_text(json.dumps({"ticker": "OLD", "as_of": "2026-10-01"}))
    (cards / "_numbers_OLD.json").write_text("{}")
    assert _cli("--tickers", "QWBX")[0] == 0
    out = capsys.readouterr().out
    assert "OLD: not refreshed this run, 31 days old" in out
    assert "_numbers_OLD" not in out


def test_cli_rejects_apply_and_dry_run_together(private):
    with pytest.raises(SystemExit):
        rc.main(["--apply", "--dry-run"])
