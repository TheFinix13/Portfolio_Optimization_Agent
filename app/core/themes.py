"""Theme buckets for the private assets hub.

The dictionary below is copied verbatim (symbols only, no amounts) from the
`THEME` map in the private `analyse.py` so the hub and the private analysis
agree on buckets. If a symbol is added there, add it here too.
"""

from __future__ import annotations

from app.core.local_names import local_names

# Theme buckets: one label per holding. AI_CAPEX = names whose revenue or
# valuation leans on data-centre / AI spend.
THEME: dict[str, str] = {
    # Alder single stocks
    "QVFX": "AI_CAPEX",
    "QBRX": "AI_CAPEX",
    "QGJX": "AI_CAPEX",
    "QDCX": "AI_CAPEX",
    "QCKX": "AI_CAPEX",
    "QFJX": "AI_CAPEX",
    "QFSX": "AI_CAPEX",
    "QHFX": "AI_CAPEX",
    "QNGX": "AI_CAPEX",
    "QRLX": "AI_CAPEX",
    "QKTX": "AI_CAPEX",
    "QPVX": "AI_CAPEX",
    "QWNX": "SOFTWARE_OTHER",
    "QMKX": "MEGACAP_OTHER",
    "QSSX": "MEGACAP_OTHER",
    "QGWX": "MEGACAP_OTHER",
    "QNMX": "MEGACAP_OTHER",
    "QLKX": "FINANCIALS",
    "QCDX": "FINANCIALS",
    "QRCX": "FINANCIALS",
    "QCTX": "FINANCIALS",
    "QCGX": "FINANCIALS",
    "QBPX": "FINANCIALS",
    "QPWX": "FINANCIALS",
    "QHGX": "FINANCIALS",
    "QVCX": "FINANCIALS",
    "QKNX": "HEALTHCARE",
    "QTPX": "HEALTHCARE",
    "QCLX": "HEALTHCARE",
    "QRHX": "HEALTHCARE",
    "QKVX": "INDUSTRIALS",
    "QFDX": "STAPLES",
    "QNCX": "STAPLES",
    "QWTX": "TELECOM",
    "QBCX": "OTHER",
    # Cedar ETFs
    "QZWX": "TECH_GROWTH_ETF",
    "QDSX": "TECH_GROWTH_ETF",
    "QFMX": "TECH_GROWTH_ETF",
    "QSMX": "BROAD_US_ETF",
    "QKWX": "BROAD_US_ETF",
    "QFGX": "BROAD_US_ETF",
    "QDJX": "BROAD_US_ETF",
    "QDLX": "BROAD_US_ETF",
    "QBTX": "DIVIDEND_ETF",
    "QLGX": "DIVIDEND_ETF",
    "QNKX": "INTL_DIV_ETF",
    "QRFX": "INTL_ETF",
    "QRDX": "METALS",
    "QHNX": "METALS",
    "QPFX": "METALS",
    "QWCX": "METALS",
    "QJZX": "COMMODITY_EQUITY",
    "QSFX": "COMMODITY_EQUITY",
    "QHZX": "SECTOR_ETF",
    "QTRX": "SECTOR_ETF",
    "QGPX": "SECTOR_ETF",
}

UNKNOWN_THEME = "UNMAPPED"

# Display names. A bucket missing here falls back to its key in title case.
THEME_LABELS: dict[str, str] = {
    "AI_CAPEX": "AI capex",
    "SOFTWARE_OTHER": "Software (other)",
    "MEGACAP_OTHER": "Megacap (other)",
    "FINANCIALS": "Financials",
    "HEALTHCARE": "Healthcare",
    "INDUSTRIALS": "Industrials",
    "STAPLES": "Staples",
    "TELECOM": "Telecom",
    "OTHER": "Other",
    "TECH_GROWTH_ETF": "Tech growth ETF",
    "BROAD_US_ETF": "Broad US ETF",
    "DIVIDEND_ETF": "Dividend ETF",
    "INTL_DIV_ETF": "International dividend ETF",
    "INTL_ETF": "International ETF",
    "METALS": "Metals",
    "COMMODITY_EQUITY": "Commodity equity",
    "SECTOR_ETF": "Sector ETF",
    UNKNOWN_THEME: "Unmapped",
}


def theme_for(symbol: str) -> str:
    """Theme bucket for a ticker, or UNMAPPED when the symbol is not in the map."""
    key = symbol.strip().upper()
    return local_names().get("themes", {}).get(key) or THEME.get(key, UNKNOWN_THEME)


def theme_label(theme: str) -> str:
    return THEME_LABELS.get(theme, theme.replace("_", " ").title())
