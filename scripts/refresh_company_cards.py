#!/usr/bin/env python3
"""Thin wrapper: same CLI as ``python -m app.agent.refresh_cards``.

    python3 scripts/refresh_company_cards.py [--tickers QWBX,QMPX] [--apply] [--offline]
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.agent.refresh_cards import main  # noqa: E402

if __name__ == "__main__":
    raise SystemExit(main())
