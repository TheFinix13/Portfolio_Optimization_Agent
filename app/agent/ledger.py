"""Append-only JSONL ledgers for proposals, decisions, telemetry and scores.

Real mode writes beside the private dataset (outside the repository).
Synthetic mode writes to a folder under the system temp directory, so a
demo never touches the private folder. ``PORTFOLIO_AGENT_DIR`` overrides
both (the tests point it at a temp path). Lines are only ever appended;
status is folded from the events at read time.
"""

from __future__ import annotations

import json
import os
import tempfile
from datetime import datetime, timedelta, timezone
from pathlib import Path

from app.core.private_loader import Dataset

PROPOSALS_FILE = "proposals.jsonl"
TELEMETRY_FILE = "blocked_or_allowed.jsonl"
SCORES_FILE = "proposal_scores.jsonl"
#: One frozen record per plan month (kind ``monthly_plan``), append-only.
MONTHLY_PLANS_FILE = "monthly_plans.jsonl"
SYNTHETIC_SUBDIR = "portfolio-hub-synthetic-agent"


def ledger_dir(dataset: Dataset) -> Path:
    env = os.getenv("PORTFOLIO_AGENT_DIR", "").strip()
    if env:
        return Path(env).expanduser()
    if dataset.synthetic:
        return Path(tempfile.gettempdir()) / SYNTHETIC_SUBDIR
    return dataset.source_dir


def ledger_label(dataset: Dataset) -> str:
    if os.getenv("PORTFOLIO_AGENT_DIR", "").strip():
        return "agent folder set by PORTFOLIO_AGENT_DIR"
    return "synthetic temp folder" if dataset.synthetic else "private dataset folder"


def writable(directory: Path, dataset: Dataset) -> bool:
    """Synthetic and override folders are created; the private folder must already exist."""
    if directory.exists():
        return True
    if dataset.synthetic or os.getenv("PORTFOLIO_AGENT_DIR", "").strip():
        directory.mkdir(parents=True, exist_ok=True)
        return True
    return False


def read_events(path: Path) -> list[dict]:
    if not path.exists():
        return []
    out = []
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            out.append(json.loads(line))
        except ValueError:
            continue
    return out


def append_events(path: Path, events: list[dict]) -> None:
    if not events:
        return
    with path.open("a", encoding="utf-8") as handle:
        for event in events:
            handle.write(json.dumps(event, sort_keys=True) + "\n")


def now_utc() -> datetime:
    return datetime.now(timezone.utc).replace(microsecond=0)


def iso(moment: datetime) -> str:
    return moment.astimezone(timezone.utc).isoformat(timespec="seconds")


def parse(text: str) -> datetime:
    return datetime.fromisoformat(text)


def expiry(created: datetime, hours: int) -> datetime:
    return created + timedelta(hours=hours)


def fold(events: list[dict], now: datetime) -> dict[str, dict]:
    """Current state of every proposal: proposed, approved, denied or expired."""
    props: dict[str, dict] = {}
    for event in events:
        kind = event.get("event")
        if kind == "proposed":
            record = {k: v for k, v in event.items() if k != "event"}
            record.update(status="proposed", decision=None, decided_at=None)
            props[record["id"]] = record
        elif kind == "decided":
            record = props.get(event.get("id"))
            if record and record["status"] == "proposed":
                record["decision"] = event["decision"]
                record["decided_at"] = event["decided_at"]
                record["status"] = "approved" if event["decision"] == "approve" else "denied"
    for record in props.values():
        if record["status"] == "proposed" and now >= parse(record["expires"]):
            record["status"] = "expired"
    return props
