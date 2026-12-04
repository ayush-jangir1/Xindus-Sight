"""Accept demo partner updates, validate their impact, then trigger an Ops run."""
from datetime import datetime, timedelta

from . import storage
from .diagnose import diagnose
from .facts import build_facts
from .loader import load, with_event
from .models import RawEvent
from .normalize import normalize
from .workflows import scan


async def receive(event: RawEvent):
    ds = load()
    sid = event.shipment_id.upper()
    event = event.model_copy(update={"shipment_id": sid})
    if not ds.shipment(sid):
        raise KeyError(sid)
    existing = next((e for group in ds.events.values() for e in group if e.event_id == event.event_id), None)
    if existing and existing != event:
        raise ValueError("Event ID already belongs to another report.")
    if not existing:
        if event.source not in ds.codes["sources"] or not event.event_id.strip():
            raise ValueError("A known partner source and an event ID are required.")
        if event.source.endswith("_api") and ds.codes["sources"][event.source]["role"] == "last_mile":
            if event.source != ds.shipment(sid).last_mile.source:
                raise ValueError("This carrier is not assigned to the shipment.")
        received = datetime.fromisoformat(event.received_at)
        if received.utcoffset() is None:
            raise ValueError("received_at must include a UTC offset.")
        datetime.fromisoformat(event.event_time)
        normalized, _ = normalize([event], ds.codes)
        if normalized and normalized[0].time > received:
            raise ValueError("A scan cannot be received before it occurred.")
        # Exercise the typed domain rules before changing the durable snapshot.
        try:
            preview = with_event(ds, event, ds.revisions.get(sid, 0) + 1)
            build_facts(diagnose(sid, preview), preview)
        except (ValueError, TypeError, KeyError, AttributeError) as err:
            raise ValueError("Invalid partner event details for this milestone.") from err
        inserted = storage.save_event(event)
    else:
        inserted = False
    return {"accepted": inserted, "shipment_id": sid, "scan": await scan(sid)}


def duty_demo(step):
    sid = "XS2007"
    ds = load()
    eid = f"demo-{sid}-{step}"
    previous = next((e for e in ds.raw_events(sid) if e.event_id == eid), None)
    if previous:
        return previous
    d = diagnose(sid, ds)
    expected = "DUTY_PENDING" if step == "payment" else "DUTY_PAID"
    if not d.active_issue or d.active_issue.reason != expected:
        raise ValueError("This update does not match the current duty case.")
    at = (ds.as_of + timedelta(minutes=1)).isoformat()
    return RawEvent(event_id=eid, shipment_id=sid, source="us_broker_api",
                    raw_code="DUTY_PAYMENT_CONFIRMED" if step == "payment" else "CBP_RELEASED",
                    event_time=at, received_at=at, location=d.active_issue.location,
                    details={"reason": "Payment confirmed; awaiting customs release"} if step == "payment" else {})
