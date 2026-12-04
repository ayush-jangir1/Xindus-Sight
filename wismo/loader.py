"""Load the dataset, rules and partner code maps from data/."""
from __future__ import annotations

import json
import os
from copy import copy
from datetime import datetime, timezone
from functools import lru_cache
from pathlib import Path
from typing import Optional

import yaml

from .models import RawEvent, Shipment

ROOT = Path(__file__).resolve().parent.parent
DATA_DIR = ROOT / "data"


def _parse_utc(s: str) -> datetime:
    return datetime.fromisoformat(s.replace("Z", "+00:00"))


class Dataset:
    def __init__(self, data_dir: Path = DATA_DIR):
        raw = json.loads((data_dir / "shipments.json").read_text(encoding="utf-8"))
        self.as_of: datetime = _parse_utc(raw["as_of"])
        self.shipments: dict[str, Shipment] = {s["shipment_id"]: Shipment(**s) for s in raw["shipments"]}
        self.revisions: dict[str, int] = {}
        self.events: dict[str, list[RawEvent]] = {}
        for e in json.loads((data_dir / "events.json").read_text(encoding="utf-8")):
            self.events.setdefault(e["shipment_id"], []).append(RawEvent(**e))
        self.feeds: dict[tuple[str, str], datetime] = {
            (f["shipment_id"], f["source"]): _parse_utc(f["last_synced_at"])
            for f in json.loads((data_dir / "feeds.json").read_text(encoding="utf-8"))
        }
        self.rules: dict = yaml.safe_load((data_dir / "rules.yaml").read_text(encoding="utf-8"))
        self.codes: dict = yaml.safe_load((data_dir / "partner_codes.yaml").read_text(encoding="utf-8"))
        contacts = data_dir / "contacts.yaml"
        self.contacts: dict = yaml.safe_load(contacts.read_text(encoding="utf-8")) if contacts.exists() else {}

    def shipment(self, sid: str) -> Optional[Shipment]:
        return self.shipments.get(sid.upper())

    def raw_events(self, sid: str) -> list[RawEvent]:
        return self.events.get(sid.upper(), [])

    def feed_synced_at(self, sid: str, source: str) -> Optional[datetime]:
        return self.feeds.get((sid.upper(), source))


@lru_cache(maxsize=1)
def _base() -> Dataset:
    return Dataset()


def with_event(ds: Dataset, event: RawEvent, revision: int) -> Dataset:
    """Produce a snapshot without changing the fixtures or any in-flight request."""
    updated = copy(ds)
    sid = event.shipment_id
    received = _parse_utc(event.received_at)
    updated.events = ds.events | {sid: [*ds.raw_events(sid), event]}
    updated.revisions = ds.revisions | {sid: revision}
    updated.as_of = max(ds.as_of, received)
    key = (sid, event.source)
    updated.feeds = ds.feeds | {key: max(ds.feeds.get(key, received), received)}
    return updated


def load() -> Dataset:
    from .storage import event_rows
    ds = _base()
    for row in event_rows():
        ds = with_event(ds, RawEvent.model_validate_json(row["payload"]), row["seq"])
    if os.getenv("WISMO_CLOCK") == "wall":
        ds = copy(ds)
        ds.as_of = max(ds.as_of, datetime.now(timezone.utc))
    return ds
