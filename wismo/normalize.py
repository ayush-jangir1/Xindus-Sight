"""Step 1 of the diagnosis: map raw partner events to canonical events in UTC."""
from __future__ import annotations

from datetime import datetime, timezone

from .models import DataFlag, NormEvent, RawEvent
from .timefmt import offset_of, parse_offset


def _parse_time(value: str, default_offset: str) -> tuple[datetime, str, bool]:
    """Return (utc time, offset the partner reported in, tz_assumed)."""
    dt = datetime.fromisoformat(value.replace("Z", "+00:00"))
    assumed = False
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=parse_offset(default_offset))
        assumed = True
    return dt.astimezone(timezone.utc), offset_of(dt), assumed


def normalize(raw_events: list[RawEvent], codes: dict) -> tuple[list[NormEvent], list[DataFlag]]:
    sources = codes["sources"]
    code_map = codes["codes"]
    out: list[NormEvent] = []
    flags: list[DataFlag] = []
    assumed_ids: list[str] = []

    for ev in raw_events:
        src = sources.get(ev.source)
        mapping = code_map.get(ev.source, {}).get(ev.raw_code) if src else None
        if mapping is None:
            flags.append(DataFlag(
                code="UNMAPPED_CODE", severity="info",
                message=f"{ev.source} sent unknown status code '{ev.raw_code}'; it was left out of the timeline.",
                evidence=[ev.event_id]))
            continue
        etype, reason = (mapping["type"], mapping.get("reason")) if isinstance(mapping, dict) else (mapping, None)
        t, off, assumed = _parse_time(ev.event_time, src["default_tz"])
        if assumed:
            assumed_ids.append(ev.event_id)
        out.append(NormEvent(
            event_id=ev.event_id, shipment_id=ev.shipment_id, source=ev.source, role=src["role"],
            raw_code=ev.raw_code, type=etype, reason=reason, time=t, local_offset=off,
            received_at=datetime.fromisoformat(ev.received_at.replace("Z", "+00:00")),
            location=ev.location, details=ev.details, tz_assumed=assumed))

    if assumed_ids:
        flags.append(DataFlag(
            code="TZ_ASSUMED", severity="info",
            message="Some timestamps had no timezone; the partner's default timezone was assumed.",
            evidence=assumed_ids))
    return out, flags
