"""Names kept beside the private records and never committed.

``hub_names.json`` in the private folder can map the broker names used in those
records to the ones this code uses (``brokers``), and give ``themes`` and
``classes`` for the symbols held. Without the file nothing changes.
"""

from __future__ import annotations

import json

NAMES_FILE = "hub_names.json"


def local_names() -> dict:
    from app.core.private_loader import resolve_private_dir

    folder, synthetic = resolve_private_dir()
    path = folder / NAMES_FILE
    if synthetic or not path.exists():
        return {}
    return json.loads(path.read_text(encoding="utf-8"))


def _swap(text: str, pairs: list[tuple[str, str]]) -> str:
    for old, new in pairs:
        for form in (str.lower, str.title, str.upper):
            text = text.replace(form(old), form(new))
    return text


def localise(text: str) -> str:
    return _swap(text, list(local_names().get("brokers", {}).items()))


def private_file_name(name: str) -> str:
    return _swap(name, [(new, old) for old, new in local_names().get("brokers", {}).items()])
