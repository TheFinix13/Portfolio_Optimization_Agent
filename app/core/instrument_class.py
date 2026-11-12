"""Instrument classes: the primary grouping of the assets hub.

Each symbol maps to one official class label (what the instrument *is*),
not to an investment theme. Themes live in ``themes.py`` and are a secondary
lens on the Risk view only.
"""

from __future__ import annotations

from app.core.local_names import local_names

COMMON_STOCK = "Equity — Common stock"
ETF_BROAD = "Equity ETF — Broad market"
ETF_INTERNATIONAL = "Equity ETF — International"
ETF_DIVIDEND = "Equity ETF — Dividend"
ETF_SECTOR = "Equity ETF — Sector"
ETF_THEMATIC = "Equity ETF — Thematic"
COMMODITY_ETP = "Commodity ETP"
UNCLASSIFIED = "Unclassified"

#: Display order, broadest first. Unclassified always sorts last.
CLASS_ORDER: tuple[str, ...] = (
    COMMON_STOCK,
    ETF_BROAD,
    ETF_INTERNATIONAL,
    ETF_DIVIDEND,
    ETF_SECTOR,
    ETF_THEMATIC,
    COMMODITY_ETP,
    UNCLASSIFIED,
)

_MEMBERS: dict[str, tuple[str, ...]] = {
    COMMON_STOCK: (
        "QMKX", "QCKX", "QBRX", "QGJX", "QCTX", "QRCX", "QKVX", "QFDX", "QNGX",
        "QCDX", "QPWX", "QKTX", "QTPX", "QLKX", "QKNX", "QNCX", "QHFX", "QFJX",
        "QGWX", "QVFX", "QFSX", "QVCX", "QRLX", "QPVX", "QCLX", "QBCX", "QHGX",
        "QRHX", "QWNX", "QBPX", "QNMX", "QWTX", "QSSX", "QDCX", "QCGX",
    ),
    ETF_BROAD: ("QSMX", "QKWX", "QFGX", "QDJX", "QDLX", "QZWX", "QFMX"),
    ETF_INTERNATIONAL: ("QRFX", "QNKX"),
    ETF_DIVIDEND: ("QBTX", "QLGX"),
    ETF_SECTOR: ("QDSX", "QHZX", "QTRX", "QGPX"),
    ETF_THEMATIC: ("QSFX", "QJZX"),
    COMMODITY_ETP: ("QRDX", "QHNX", "QPFX", "QWCX"),
}

INSTRUMENT_CLASS: dict[str, str] = {
    symbol: label for label, symbols in _MEMBERS.items() for symbol in symbols
}

#: Short forms for narrow columns and chart labels.
SHORT_LABELS: dict[str, str] = {
    COMMON_STOCK: "Common stock",
    ETF_BROAD: "Broad market ETF",
    ETF_INTERNATIONAL: "International ETF",
    ETF_DIVIDEND: "Dividend ETF",
    ETF_SECTOR: "Sector ETF",
    ETF_THEMATIC: "Thematic ETF",
    COMMODITY_ETP: "Commodity ETP",
    UNCLASSIFIED: "Unclassified",
}


def instrument_class(symbol: str) -> str:
    """Official class label for a ticker; ``Unclassified`` when unmapped."""
    key = symbol.strip().upper()
    return local_names().get("classes", {}).get(key) or INSTRUMENT_CLASS.get(key, UNCLASSIFIED)


def class_rank(label: str) -> int:
    try:
        return CLASS_ORDER.index(label)
    except ValueError:
        return len(CLASS_ORDER)


def short_label(label: str) -> str:
    return SHORT_LABELS.get(label, label)


def is_single_name(symbol: str) -> bool:
    return instrument_class(symbol) == COMMON_STOCK
