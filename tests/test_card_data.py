"""Spec section 9 tests for the card calculations. Fixtures only, no network."""

from __future__ import annotations

import datetime as dt
import json
from pathlib import Path

from app.agent import card_data as cd
from app.agent import refresh_cards as rc
from app.agent.card_sources import SourceResult
import card_fixtures as fx

NO_MD = Path("/nonexistent/no-card.md")

DROPS = {
    "2026-05-07": -12.0,
    "2026-09-24": -9.0,
    "2026-02-10": -7.5,
    "2026-08-11": -6.0,
    "2026-03-20": -5.0,
    "2026-10-27": -4.0,
}


def _price(symbol="QWBX", **kwargs):
    return cd.parse_yahoo_chart(fx.yahoo_payload(symbol, **kwargs))


def _card(ticker, price, facts, prev=None, **kwargs):
    sec = SourceResult(fx.sec_payload(facts), "cache") if facts is not None else SourceResult(None, "none", "no sec")
    prev = prev if prev is not None else rc.seed_card(ticker, NO_MD, price.name)
    return rc.update_card(prev, ticker, price, sec, today=fx.TODAY, now_iso=fx.NOW_ISO, yahoo_origin="cache", **kwargs)


# ---- 1. split / reverse split sets SHARE_COUNT_BREAK and blanks the multiples


def test_reverse_split_in_share_history_flags_break_and_blanks_multiples():
    price = _price("QKRX", splits=[("2026-06-29", 1907, 2000)])
    prev = rc.seed_card("QKRX", NO_MD, price.name)
    prev["multiples"] = {"pe_ttm": 9.9, "ps_ttm": 1.8}
    card = _card("QKRX", price, fx.hon_facts(), prev)
    assert rc.FLAG_BREAK in card["flags"]
    assert rc.BLOCKING_FLAGS & set(card["flags"])
    assert card["multiples"] == {"pe_ttm": None, "ps_ttm": None}
    assert card["multiples_blank"] is True
    assert "SHARE_COUNT_BREAK" in card["multiples_blank_reason"]
    assert card["market"]["range_comparable"] is False
    event = [e for e in card["share_count"]["events"] if e["kind"] == "break"][0]
    assert (event["from_end"], event["to_end"]) == ("2026-03-31", "2026-06-30")
    assert 0.49 < event["ratio"] < 0.51
    # dividend cover is withheld too, with the reason, but keeps its label
    assert card["fundamentals"]["dividend_cover"]["cover_x"] is None
    assert card["fundamentals"]["dividend_cover"]["blanked_reason"] == "SHARE_COUNT_BREAK"


def test_yahoo_reverse_split_alone_sets_break_even_without_sec_history():
    price = _price("XYZ", splits=[("2026-08-03", 1, 2)])
    card = _card("XYZ", price, None)
    assert rc.FLAG_BREAK in card["flags"]
    assert rc.FLAG_UNVERIFIED in card["flags"]


def test_small_buyback_is_not_a_break_and_a_clean_series_clears_an_old_flag():
    price = _price("QWBX")
    prev = rc.seed_card("QWBX", NO_MD, price.name)
    prev["flags"] = [rc.FLAG_BREAK, "DATA_CONFLICT"]
    card = _card("QWBX", price, fx.zts_facts(), prev)
    assert rc.FLAG_BREAK not in card["flags"]
    assert "DATA_CONFLICT" in card["flags"]  # not the refresh's flag: kept
    assert card["share_count"]["status"] == "checked"
    assert card["multiples_blank"] is False


def test_share_count_change_over_5pct_is_an_event_but_not_a_break():
    history = [
        {"end": "2026-03-31", "val": 100.0, "filed": "2026-04-20", "form": "10-Q"},
        {"end": "2026-06-30", "val": 108.0, "filed": "2026-07-20", "form": "10-Q"},
    ]
    result = cd.detect_share_count(history, [], fx.TODAY)
    assert result["break"] is False
    assert result["events"][0]["kind"] == "change"
    assert result["events"][0]["pct"] == 8.0


def test_unverifiable_share_count_keeps_a_previous_break_flag():
    price = _price("QKRX")
    prev = rc.seed_card("QKRX", NO_MD, price.name)
    prev["flags"] = [rc.FLAG_BREAK]
    card = _card("QKRX", price, None, prev)
    assert rc.FLAG_BREAK in card["flags"] and rc.FLAG_UNVERIFIED in card["flags"]


# ---- 2. foreign filer with no debt tag: "not found", never zero


def test_foreign_filer_without_debt_tag_writes_not_found_never_zero():
    price = _price("QMWX")
    card = _card("QMWX", price, fx.nvo_facts())
    debt = card["fundamentals"]["debt"]
    assert debt["status"] == "not found"
    assert debt["debt_total"] is None
    assert debt["tags"] == []
    assert rc.FLAG_DEBT in card["flags"]
    assert any(line.startswith("debt: not found") for line in card["not_found"])
    assert "0" not in json.dumps(debt).replace("not found", "")  # no zero anywhere in the debt block


def test_manual_debt_source_suppresses_the_debt_flag():
    price = _price("QMWX")
    prev = rc.seed_card("QMWX", NO_MD, price.name)
    prev["debt_manual_source"] = "interim report 4 Aug 2026, p. 12"
    card = _card("QMWX", price, fx.nvo_facts(), prev)
    assert rc.FLAG_DEBT not in card["flags"]
    assert card["fundamentals"]["debt"]["status"] == "not found"  # the feed still has none


# ---- 3. dividend with no cash-dividend tag: cover labelled "estimate"


def test_dividend_without_cash_paid_tag_labels_cover_estimate():
    cover = cd.dividend_cover(fx.zts_facts(), _price("QWBX", dividends=[("2026-09-01", 0.5)]), fx.TODAY)
    assert cover["basis"] == "estimate"
    assert cover["cover_x"] == 4.0  # 800m free cash flow over 2.0 x 100m shares
    assert "estimate" in cover["note"]


def test_dividend_with_cash_paid_tag_is_reported():
    cover = cd.dividend_cover(fx.xyl_facts(), _price("QMPX"), fx.TODAY)
    assert cover["basis"] == "reported"
    assert cover["cover_x"] == 2.0


def test_no_dividend_is_not_applicable_not_zero():
    cover = cd.dividend_cover(fx.DEBT_FACTS, _price("ZZZ"), fx.TODAY)
    assert cover["basis"] == "not applicable"
    assert cover["cover_x"] is None


# ---- 4. worst days: known days appear, every row has an event or "reason not found"


def test_worst_days_lists_the_known_days_and_labels_every_row():
    price = _price("QWBX", drops=DROPS, splits=[("2026-08-11", 1907, 2000)])
    rows = cd.worst_days(price, [{"date": "2026-05-07", "event": "Q1 guidance cut", "source": "8-K 7 May 2026"}])
    assert [r["date"] for r in rows] == [
        "2026-05-07", "2026-09-24", "2026-02-10", "2026-08-11", "2026-03-20", "2026-10-27",
    ]
    assert [r["move_pct"] for r in rows] == [-12.0, -9.0, -7.5, -6.0, -5.0, -4.0]
    assert len(rows) == cd.WORST_N
    for row in rows:
        assert row["event"], row
        assert row["status"] in ("event", cd.REASON_NOT_FOUND)
        assert (row["event"] == cd.REASON_NOT_FOUND) == (row["status"] == cd.REASON_NOT_FOUND)
        assert (row["source"] is None) == (row["status"] == cd.REASON_NOT_FOUND)
    by_date = {r["date"]: r for r in rows}
    assert by_date["2026-05-07"]["event"] == "Q1 guidance cut"
    assert "corporate-action" in by_date["2026-08-11"]["event"]
    assert by_date["2026-09-24"]["event"] == cd.REASON_NOT_FOUND


def test_unexplained_worst_days_land_in_not_found_and_explained_ones_do_not():
    price = _price("QWBX", drops=DROPS)
    prev = rc.seed_card("QWBX", NO_MD, price.name)
    prev["events"] = [{"date": "2026-05-07", "event": "Q1 guidance cut", "source": "8-K"}]
    prev["not_found"] = ["segment margin: not found"]
    card = _card("QWBX", price, fx.zts_facts(), prev)
    assert "segment margin: not found" in card["not_found"]
    assert not any("2026-05-07" in line for line in card["not_found"])
    assert any(line.startswith("worst day 2026-09-24 -9.0%") for line in card["not_found"])


def test_worst_days_use_the_window_only():
    price = _price("QWBX", drops={"2024-12-02": -30.0, "2026-09-24": -9.0}, n_days=900)
    dates = [r["date"] for r in cd.worst_days(price)]
    assert "2024-12-02" not in dates and "2026-09-24" in dates


def test_52_week_range_uses_raw_closes_over_365_days():
    price = _price("QWBX", drops={"2026-03-20": -20.0})
    rng = cd.range_52w(price)
    assert rng["price_date"] == fx.LAST_DAY.isoformat()
    assert rng["hi52"] >= rng["last_close"] >= rng["lo52"]
    assert (fx.LAST_DAY - dt.date.fromisoformat(rng["hi52_date"])).days <= 365
    assert rng["pct_below_hi52"] == round((rng["last_close"] / rng["hi52"] - 1) * 100, 1)


# ---- 5. no card file contains a dollar balance


def test_generated_cards_hold_no_balances():
    price = _price("QWBX", drops=DROPS)
    prev = rc.seed_card("QWBX", NO_MD, price.name)
    prev.update(steps_usd=[25, 25], conditions=["next report out and guidance not cut"])
    card = _card("QWBX", price, fx.zts_facts(), prev)
    errors, warnings = rc.find_balance_risks(card)
    assert errors == [] and warnings == []
    assert card["units_per_step"] == [round(25 / card["market"]["last_close"], 3)] * 2


def test_privacy_check_rejects_balance_keys_and_warns_on_odd_dollar_text():
    errors, _ = rc.find_balance_risks({"ticker": "ZZZ", "holdings_value": 1})
    assert errors
    errors, _ = rc.find_balance_risks({"x": {"position_value_usd": 5}})
    assert errors
    errors, warnings = rc.find_balance_risks({"conditions": ["add $25 or $50", "guided $2.1bn", "you hold $4,321"]})
    assert errors == [] and len(warnings) == 1 and "$4,321" in warnings[0]
