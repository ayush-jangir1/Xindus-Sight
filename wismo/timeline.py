"""Step 2 of the diagnosis: rebuild one clean timeline from normalized events.

- Duplicates (same event type, same key, within the dedupe window) are merged,
  keeping every source event id as evidence.
- Conflicting reports of a one-time event are settled in favour of the partner
  that is authoritative for that event type (rules.yaml `authority`).
- A milestone that goes backwards in time (e.g. a scan after "delivered") is a
  contradiction. If the authority rule can't settle it, it stays unresolved.
- Missing steps implied by later milestones are added as `inferred` entries with
  no timestamp. We never invent a time for them.
"""
from __future__ import annotations

from .models import MILESTONE_INDEX, MILESTONES, DataFlag, NormEvent, TimelineEntry

KEYED_BY_FLIGHT = {"FLIGHT_DEPARTED", "TRANSIT_ARRIVED", "CONNECTION_MISSED", "FLIGHT_REBOOKED", "FLIGHT_ARRIVED"}
ONE_SHOT = {
    "BOOKED", "PICKED_UP", "RECEIVED_AT_HUB", "EXPORT_FILED", "EXPORT_CLEARED", "FLIGHT_DEPARTED",
    "FLIGHT_ARRIVED", "IMPORT_ENTRY_FILED", "IMPORT_CLEARED", "HANDED_TO_CARRIER", "DELIVERED",
}
CORE_CHAIN = MILESTONES[: MILESTONE_INDEX["HANDED_TO_CARRIER"] + 1]  # steps every shipment must pass

INFERRED_LABEL = {
    "BOOKED": "Booking",
    "PICKED_UP": "Pickup from the seller",
    "EXPORT_FILED": "Export customs filing",
    "EXPORT_CLEARED": "India export customs clearance",
    "FLIGHT_DEPARTED": "Flight departure from India",
    "FLIGHT_ARRIVED": "Flight arrival in the US",
    "IMPORT_CLEARED": "US customs release",
    "HANDED_TO_CARRIER": "Handover to the delivery carrier",
}


def _key(e) -> tuple:
    if e.type in KEYED_BY_FLIGHT:
        return (e.type, (e.details or {}).get("flight"))
    if e.type == "IMPORT_HOLD":
        return (e.type, e.reason)
    return (e.type,)


def _entry(e: NormEvent) -> TimelineEntry:
    return TimelineEntry(
        type=e.type, raw_code=e.raw_code, reason=e.reason, time=e.time, local_offset=e.local_offset,
        location=e.location, source=e.source, role=e.role, details=dict(e.details), evidence=[e.event_id])


def build_timeline(events: list[NormEvent], rules: dict) -> tuple[list[TimelineEntry], list[DataFlag]]:
    th = rules["thresholds"]
    authority = rules["authority"]
    window_s = th["dedupe_window_minutes"] * 60
    flags: list[DataFlag] = []

    # Late-arriving events (partner sent them long after they happened).
    late = [e for e in events if (e.received_at - e.time).total_seconds() / 3600 > th["late_arrival_hours"]]
    if late:
        flags.append(DataFlag(
            code="LATE_ARRIVING_EVENT", severity="info",
            message=f"{len(late)} event(s) reached Xindus more than {th['late_arrival_hours']} hours after they happened.",
            evidence=[e.event_id for e in late]))

    # 1) Merge duplicates.
    entries: list[TimelineEntry] = []
    merged_ids: list[str] = []
    for e in sorted(events, key=lambda x: (x.time, MILESTONE_INDEX.get(x.type, 0))):
        k = _key(e)
        match = next((x for x in entries if _key(x) == k and abs((x.time - e.time).total_seconds()) <= window_s), None)
        if match is None:
            entries.append(_entry(e))
            continue
        match.evidence.append(e.event_id)
        merged_ids.append(e.event_id)
        if e.role == authority.get(e.type) and match.role != authority.get(match.type):
            # keep the authoritative partner's version of the event
            match.time, match.local_offset, match.source, match.role = e.time, e.local_offset, e.source, e.role
            match.location, match.details, match.raw_code = e.location, dict(e.details), e.raw_code
    if merged_ids:
        flags.append(DataFlag(
            code="DUPLICATES_MERGED", severity="info",
            message=f"{len(merged_ids)} duplicate event(s) from different partners were merged.",
            evidence=merged_ids))

    # 2) Settle conflicting reports of one-time events.
    groups: dict[tuple, list[TimelineEntry]] = {}
    for x in entries:
        if x.type in ONE_SHOT:
            groups.setdefault(_key(x), []).append(x)
    for k, grp in groups.items():
        if len(grp) < 2:
            continue
        auth = [x for x in grp if x.role == authority.get(x.type)]
        keep = auth[0] if len(auth) == 1 else min(grp, key=lambda x: x.time)
        for x in grp:
            if x is not keep:
                x.superseded = True
                x.note = f"Conflicts with the {keep.source} report; superseded."
        ev = [i for x in grp for i in x.evidence]
        if len(auth) == 1:
            flags.append(DataFlag(code="CONFLICT_RESOLVED", severity="info",
                                  message=f"Conflicting times for {k[0]}; kept the authoritative {keep.source} report.",
                                  evidence=ev))
        else:
            flags.append(DataFlag(code="CONFLICTING_TIMES", severity="warning",
                                  message=f"Conflicting times for {k[0]} and no authoritative source; kept the earliest.",
                                  evidence=ev))

    # 3) Detect milestones that go backwards in time.
    entries.sort(key=lambda x: x.time)
    max_idx, max_entry = -1, None
    for x in entries:
        if x.superseded or x.type not in MILESTONE_INDEX:
            continue
        idx = MILESTONE_INDEX[x.type]
        scan_after_attempt = idx >= MILESTONE_INDEX["CARRIER_SCAN"] and max_idx == MILESTONE_INDEX["OUT_FOR_DELIVERY"]
        if idx < max_idx and not scan_after_attempt:
            x_auth = x.role == authority.get(x.type)
            m_auth = max_entry.role == authority.get(max_entry.type)
            if m_auth and not x_auth:
                x.superseded = True
                x.note = f"Out of sequence after {max_entry.type}; superseded by the authoritative report."
                flags.append(DataFlag(code="CONFLICT_RESOLVED", severity="info",
                                      message=f"{x.type} from {x.source} arrived out of sequence and was ignored.",
                                      evidence=x.evidence + max_entry.evidence))
                continue
            if x_auth and not m_auth:
                max_entry.superseded = True
                max_entry.note = f"Contradicted by the authoritative {x.source} report; superseded."
                flags.append(DataFlag(code="CONFLICT_RESOLVED", severity="info",
                                      message=f"{max_entry.type} from {max_entry.source} contradicted the authoritative source and was ignored.",
                                      evidence=x.evidence + max_entry.evidence))
                max_idx, max_entry = idx, x
                continue
            x.note = f"Contradicts the earlier {max_entry.type} report."
            flags.append(DataFlag(
                code="CONTRADICTION", severity="critical",
                message=f"{x.source} reported {x.type} after it had already reported {max_entry.type}.",
                evidence=max_entry.evidence + x.evidence))
            continue
        if idx >= max_idx:
            max_idx, max_entry = idx, x

    # 4) Fill gaps implied by later milestones (no timestamps invented).
    present = {x.type for x in entries if not x.superseded}
    reached = max((MILESTONE_INDEX[t] for t in present if t in MILESTONE_INDEX), default=-1)
    missing = [m for m in CORE_CHAIN if MILESTONE_INDEX[m] < reached and m not in present]
    timeline = list(entries)
    for m in missing:
        inferred = TimelineEntry(type=m, inferred=True,
                                 note="No event received for this step; it is implied by later events.")
        pos = next((i for i, x in enumerate(timeline)
                    if not x.superseded and MILESTONE_INDEX.get(x.type, -1) > MILESTONE_INDEX[m]), len(timeline))
        timeline.insert(pos, inferred)
    if missing:
        roles = sorted({authority.get(m, "partner") for m in missing})
        flags.append(DataFlag(
            code="MISSING_EVENT", severity="warning",
            message=f"No event received for: {', '.join(INFERRED_LABEL[m].lower() for m in missing)} "
                    f"(expected from: {', '.join(roles)}). These steps are implied by later events.",
            evidence=[]))
    return timeline, flags
