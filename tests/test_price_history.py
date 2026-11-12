"""Price cache: synthetic never fetches; real mode degrades to stale cache."""

from __future__ import annotations

import os
import time

from app.core.price_history import (
    CACHE_SUBDIR,
    FRESH_SECONDS,
    cache_dir_for,
    get_histories,
    read_cache,
    synthetic_series,
    write_cache,
)


def _boom(*_args, **_kwargs):
    raise AssertionError("the fetcher must not be called")


def test_synthetic_mode_never_calls_the_fetcher(tmp_path):
    out = get_histories(
        {"ZZA": "2026-01-05"},
        synthetic=True,
        source_dir=tmp_path,
        end_iso="2026-03-31",
        fetcher=_boom,
    )
    assert out["ZZA"].source == "synthetic"
    assert out["ZZA"].dates[0] == "2026-01-05"
    assert not (tmp_path / CACHE_SUBDIR).exists()


def test_synthetic_paths_are_deterministic_and_hit_their_target():
    a = synthetic_series("ZZA", "2026-01-01", "2026-06-30", target_ratio=1.25)
    b = synthetic_series("ZZA", "2026-01-01", "2026-06-30", target_ratio=1.25)
    assert a.closes == b.closes
    assert round(a.closes[-1] / a.closes[0], 3) == 1.25
    assert all(d[:4] == "2026" for d in a.dates)


def test_fresh_cache_is_used_without_fetching(tmp_path):
    cache = cache_dir_for(tmp_path)
    write_cache(cache, "ZZA", [("2026-01-02", 10.0), ("2026-01-05", 11.0)])
    out = get_histories(
        {"ZZA": "2026-01-02"}, synthetic=False, source_dir=tmp_path, end_iso="2026-01-05", fetcher=_boom
    )
    assert out["ZZA"].source == "cache"
    assert out["ZZA"].closes == [10.0, 11.0]


def test_fetch_writes_the_cache_and_trims_to_each_start(tmp_path):
    def fetch(symbols, start, end):
        assert symbols == ["ZZA", "ZZB"] and start == "2026-01-02"
        return {s: [("2026-01-02", 1.0), ("2026-01-05", 2.0), ("2026-01-06", 3.0)] for s in symbols}

    out = get_histories(
        {"ZZA": "2026-01-02", "ZZB": "2026-01-05"},
        synthetic=False,
        source_dir=tmp_path,
        end_iso="2026-01-06",
        fetcher=fetch,
    )
    assert out["ZZA"].source == "yfinance"
    assert out["ZZB"].dates == ["2026-01-05", "2026-01-06"]
    assert read_cache(cache_dir_for(tmp_path), "ZZB").closes == [1.0, 2.0, 3.0]


def test_failed_fetch_falls_back_to_stale_cache(tmp_path):
    cache = cache_dir_for(tmp_path)
    write_cache(cache, "ZZA", [("2026-01-02", 10.0), ("2026-01-05", 11.0)])
    old = time.time() - FRESH_SECONDS - 60
    os.utime(cache / "ZZA.csv", (old, old))

    def offline(*_args):
        raise ConnectionError("offline")

    out = get_histories(
        {"ZZA": "2026-01-02"}, synthetic=False, source_dir=tmp_path, end_iso="2026-02-01", fetcher=offline
    )
    assert out["ZZA"].source == "cache-stale"
    assert out["ZZA"].closes == [10.0, 11.0]
    assert "ConnectionError" in out["ZZA"].error


def test_no_cache_and_no_network_is_an_honest_empty_state(tmp_path):
    def offline(*_args):
        raise TimeoutError("slow")

    out = get_histories(
        {"ZZA": "2026-01-02"}, synthetic=False, source_dir=tmp_path, end_iso="2026-02-01", fetcher=offline
    )
    assert out["ZZA"].source == "none"
    assert out["ZZA"].dates == []
    assert out["ZZA"].error


def test_cache_lives_beside_the_private_dataset(tmp_path):
    assert cache_dir_for(tmp_path) == tmp_path / CACHE_SUBDIR
