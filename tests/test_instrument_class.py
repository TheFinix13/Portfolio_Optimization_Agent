"""Instrument classes are the primary grouping; the theme map is a lens."""

from __future__ import annotations

from app.core.instrument_class import (
    CLASS_ORDER,
    COMMODITY_ETP,
    COMMON_STOCK,
    ETF_BROAD,
    ETF_SECTOR,
    INSTRUMENT_CLASS,
    UNCLASSIFIED,
    class_rank,
    instrument_class,
    is_single_name,
    short_label,
)
from app.core.themes import THEME


def test_class_sizes_match_the_book():
    counts: dict[str, int] = {}
    for label in INSTRUMENT_CLASS.values():
        counts[label] = counts.get(label, 0) + 1
    assert counts[COMMON_STOCK] == 35
    assert counts[ETF_BROAD] == 7
    assert counts[ETF_SECTOR] == 4
    assert counts[COMMODITY_ETP] == 4
    assert sum(counts.values()) == 56


def test_every_mapped_ticker_has_exactly_one_class():
    assert set(INSTRUMENT_CLASS) == set(THEME)


def test_lookup_is_case_and_space_insensitive():
    assert instrument_class(" qrdx ") == COMMODITY_ETP
    assert instrument_class("QVFX") == COMMON_STOCK
    assert instrument_class("ZZNOTREAL") == UNCLASSIFIED


def test_unclassified_sorts_last_and_unknown_labels_after_it():
    assert class_rank(COMMON_STOCK) == 0
    assert class_rank(UNCLASSIFIED) == len(CLASS_ORDER) - 1
    assert class_rank("Something else") == len(CLASS_ORDER)


def test_short_labels_and_single_names():
    assert short_label(ETF_BROAD) == "Broad market ETF"
    assert short_label("Odd label") == "Odd label"
    assert is_single_name("QFJX") is True
    assert is_single_name("QZWX") is False
    assert is_single_name("ZZNOTREAL") is False
