"""Step 3 of the diagnosis: compare where a shipment is with where it should be.

Plain code, no LLM. Every conclusion carries the event ids and the rule id it
came from, so the agent (and a human) can trace it.
"""
from __future__ import annotations

from datetime import datetime, timedelta
from typing import Optional

from .loader import Dataset, load
from .models import (
    MILESTONE_INDEX, Bottleneck, DataFlag, Diagnosis, PartnerAsk, Promise, Shipment,
    TimelineEntry, Unknown,
)
from .normalize import normalize
from .timefmt import fmt_date, fmt_duration, fmt_limit, fmt_local, local_date, parse_offset
from .timeline import build_timeline

STATUS_LABELS = {
    "ON_TRACK": "On track",
    "DELAYED": "Delayed",
    "STUCK": "Stuck",
    "HOLD": "On hold",
    "EXCEPTION": "Delivery exception",
    "DELIVERED": "Delivered",
    "DELIVERED_LATE": "Delivered late",
    "UNCERTAIN": "Uncertain (conflicting data)",
    "DATA_STALE": "Data out of date",
}

# Which partner feed should report the next event, per stage.
STAGE_FEED = {
    "PICKUP": "xindus_ops",
    "ORIGIN_HUB": "in_broker_api",
    "EXPORT_CUSTOMS": "in_broker_api",
    "AWAITING_FLIGHT": "airline_api",
    "IN_FLIGHT": "airline_api",
    "IMPORT_CUSTOMS": "us_broker_api",
    "US_GATEWAY": "xindus_ops",
}

RULE_CHAIN = ["R01", "R02", "R03", "R04", "R05", "R06", "R07", "R08", "R09", "R10"]
HOLD_TYPES = {"EXPORT_HOLD", "IMPORT_HOLD", "DELIVERY_EXCEPTION", "CONNECTION_MISSED"}


def _hours(a: datetime, b: datetime) -> float:
    return (b - a).total_seconds() / 3600


def holder_name(shp: Shipment, role: str) -> str:
    if role == "seller":
        return shp.seller.name
    if role == "last_mile":
        return shp.last_mile.carrier
    return shp.partners.get(role, role)


def public_role(shp: Shipment, role: str, rules: dict) -> str:
    """How a partner is described outside Xindus. The carrier is named; others are not."""
    if role == "last_mile":
        return shp.last_mile.carrier
    return rules["role_public_names"].get(role, "our partner")


def _rule_for(anchor_type: str, rules: dict) -> Optional[str]:
    return next((rid for rid, r in rules["rules"].items() if r["from"] == anchor_type), None)


def _hold_rule(entry: TimelineEntry, rules: dict) -> Optional[str]:
    for hid, h in rules["holds"].items():
        if h["type"] == entry.type and h.get("reason") in (None, entry.reason):
            return hid
    return None


def _active_hold(real: list[TimelineEntry], rules: dict) -> tuple[Optional[TimelineEntry], Optional[str]]:
    for h in reversed([e for e in real if e.type in HOLD_TYPES]):
        hid = _hold_rule(h, rules)
        released_by = rules["holds"][hid]["released_by"]
        released_by = released_by if isinstance(released_by, list) else [released_by]
        if not any(e.type in released_by and e.time > h.time for e in real):
            return h, hid
    return None, None


def _remaining_expected(start_rule: str, spent_h: float, rules: dict) -> float:
    i = RULE_CHAIN.index(start_rule)
    first = max(0.0, rules["rules"][start_rule]["expected_hours"] - spent_h)
    return first + sum(rules["rules"][r]["expected_hours"] for r in RULE_CHAIN[i + 1:])


def diagnose(sid: str, ds: Optional[Dataset] = None) -> Diagnosis:
    ds = ds or load()
    shp = ds.shipment(sid)
    if shp is None:
        raise KeyError(sid)
    norm, flags = normalize(ds.raw_events(shp.shipment_id), ds.codes)
    timeline, tflags = build_timeline(norm, ds.rules)
    return assess(shp, timeline, flags + tflags, ds)


def assess(shp: Shipment, timeline: list[TimelineEntry], flags: list[DataFlag], ds: Dataset) -> Diagnosis:
    rules, as_of = ds.rules, ds.as_of
    R, H, ST = rules["rules"], rules["holds"], rules["stages"]
    carrier, tn = shp.last_mile.carrier, shp.last_mile.tracking_number

    real = sorted([e for e in timeline if not e.superseded and not e.inferred], key=lambda e: e.time)
    last_event = real[-1] if real else None
    milestones = [e for e in real if e.type in MILESTONE_INDEX]
    anchor = milestones[-1] if milestones else None
    contradiction = next((f for f in flags if f.code == "CONTRADICTION"), None)
    delivered = next((e for e in real if e.type == "DELIVERED"), None)
    hold, hold_id = _active_hold(real, rules)

    rule_id = _rule_for(anchor.type, rules) if anchor else None
    rule = R.get(rule_id) if rule_id else None
    hours = _hours(anchor.time, as_of) if anchor else None

    status: str
    stage = rule["stage"] if rule else ("DELIVERED" if delivered else "PICKUP")
    bottleneck: Optional[Bottleneck] = None
    next_step = rule["next_step"] if rule else None
    next_due_by: Optional[datetime] = None
    seller_action = consumer_action = None
    partner_ask: Optional[PartnerAsk] = None
    unknowns: list[Unknown] = []

    def d(e: TimelineEntry) -> str:
        return fmt_date(local_date(e.time, e.local_offset))

    def U(text: str, must: bool, vis: str = "all"):
        unknowns.append(Unknown(id=f"U{len(unknowns) + 1}", text=text, must_disclose=must, visibility=vis))

    # ------------------------------------------------------------ status
    if contradiction:
        status = "UNCERTAIN"
        stage = "LAST_MILE" if anchor and MILESTONE_INDEX[anchor.type] >= MILESTONE_INDEX["HANDED_TO_CARRIER"] else stage
        next_step = "confirmation of the real delivery status"
    elif delivered:
        status = "DELIVERED"
        stage = "DELIVERED"
        next_step = None
    elif hold:
        hrule = H[hold_id]
        stage = hrule["stage"]
        if hold.type in ("EXPORT_HOLD", "IMPORT_HOLD"):
            status = "HOLD"
            next_step = ("release by India export customs" if hold.type == "EXPORT_HOLD" else "release by US customs")
        elif hold.type == "DELIVERY_EXCEPTION":
            status = "EXCEPTION"
            next_step = "a new delivery attempt"
        else:  # CONNECTION_MISSED
            rebook = next((e for e in real if e.type == "FLIGHT_REBOOKED" and e.time > hold.time), None)
            if rebook:
                status = "DELAYED"
                sched = rebook.details.get("scheduled_departure")
                next_due_by = datetime.fromisoformat(sched) if sched else None
                next_step = f"departure on rebooked flight {rebook.details.get('flight')}"
            else:
                status = "STUCK" if _hours(hold.time, as_of) > hrule["max_hours_to_rebook"] else "DELAYED"
                next_step = "rebooking onto a flight to the US"
    else:
        if hours <= rule["expected_hours"]:
            status = "ON_TRACK"
        elif hours <= rule["max_hours"]:
            status = "DELAYED"
        else:
            status = "STUCK"
        next_due_by = anchor.time + timedelta(hours=rule["max_hours"] if status == "STUCK" else rule["expected_hours"])

    # ------------------------------------------------------------ who holds it, feed freshness
    holder_role = ST[stage]["holder_role"]
    h_name = holder_name(shp, holder_role) if holder_role != "none" else "-"
    feed_source = shp.last_mile.source if stage in ("LAST_MILE", "OUT_FOR_DELIVERY") else STAGE_FEED.get(stage)
    synced = ds.feed_synced_at(shp.shipment_id, feed_source) if feed_source else None
    stale = False
    if feed_source and status not in ("DELIVERED",):
        if synced is None or _hours(synced, as_of) > rules["thresholds"]["feed_stale_hours"]:
            stale = True
            flags.append(DataFlag(
                code="STALE_FEED", severity="warning",
                message=(f"{feed_source} has not synced for this shipment since {fmt_local(synced, '+00:00')}."
                         if synced else f"No sync record from {feed_source} for this shipment.")))
    if stale and status in ("STUCK", "DELAYED"):
        status = "DATA_STALE"
    if status == "STUCK" and stage == "LAST_MILE" and hold is None:
        flags.append(DataFlag(
            code="NO_SCAN", severity="critical",
            message=f"No scan from {carrier} for {fmt_duration(hours)} (limit {fmt_limit(rule['max_hours'])}), "
                    f"although the {carrier} feed is up to date.",
            evidence=list(anchor.evidence)))

    # ------------------------------------------------------------ delivered on time?
    dest = parse_offset(shp.destination_tz)
    promised = shp.promised_delivery_date
    today = as_of.astimezone(dest).date()
    if delivered and status != "UNCERTAIN":
        ddate = delivered.time.astimezone(dest).date()
        if ddate <= promised:
            promise = Promise(promised_date=promised, state="MET", delivered_date=ddate)
        else:
            promise = Promise(promised_date=promised, state="MISSED", delivered_date=ddate)
            status = "DELIVERED_LATE"
    elif status == "UNCERTAIN":
        promise = Promise(promised_date=promised, state="UNKNOWN")
    elif today > promised:
        promise = Promise(promised_date=promised, state="BREACHED")
    elif status in ("STUCK", "HOLD", "EXCEPTION", "DATA_STALE"):
        promise = Promise(promised_date=promised, state="AT_RISK")
    else:
        if status == "DELAYED" and hold is not None and next_due_by is not None:
            projected = next_due_by + timedelta(hours=_remaining_expected("R05", 0, rules))
        elif status == "DELAYED" and hold is not None:
            projected = as_of + timedelta(hours=24 + _remaining_expected("R05", 0, rules))
        else:
            projected = as_of + timedelta(hours=_remaining_expected(rule_id, hours, rules))
        state = "AT_RISK" if projected.astimezone(dest).date() > promised else "ON_TIME"
        promise = Promise(promised_date=promised, state=state)

    # ------------------------------------------------------------ bottleneck, actions, asks
    pub = lambda role: public_role(shp, role, rules)  # noqa: E731
    stage_label = ST[stage]["label"]

    if status in ("STUCK", "DELAYED", "DATA_STALE") and not hold:
        overdue = max(0.0, hours - rule["max_hours"])
        if anchor.type == "HANDED_TO_CARRIER":
            reason = f"No scan from {carrier} since the handover on {d(anchor)}"
        elif anchor.type == "CARRIER_SCAN":
            reason = f"No new scan from {carrier} since {d(anchor)}"
        elif anchor.type == "BOOKED":
            reason = f"Pickup booked on {d(anchor)} has not happened"
        else:
            reason = f"No {rule['next_step']} reported since {d(anchor)}"
        if status == "DATA_STALE":
            reason += f"; the {carrier if stage in ('LAST_MILE', 'OUT_FOR_DELIVERY') else feed_source} feed is out of date"
        bottleneck = Bottleneck(
            stage=stage, stage_label=stage_label, holder_role=holder_role, holder_name=h_name,
            since=anchor.time, hours_waiting=round(hours, 1), max_hours=rule["max_hours"],
            overdue_hours=round(overdue, 1), reason=reason, action_owner=rule["action_owner"],
            evidence=list(anchor.evidence), rule_id=rule_id)
        if anchor.type == "BOOKED":
            seller_action = rule.get("seller_action")
    elif hold is not None:
        hrule = H[hold_id]
        hh = _hours(hold.time, as_of)
        overdue = None
        if hold.type == "CONNECTION_MISSED" and status == "STUCK":
            overdue = round(hh - hrule["max_hours_to_rebook"], 1)
        reason = hold.details.get("reason") or hold.type.replace("_", " ").lower()
        bottleneck = Bottleneck(
            stage=stage, stage_label=stage_label, holder_role=holder_role, holder_name=h_name,
            since=hold.time, hours_waiting=round(hh, 1),
            max_hours=hrule.get("max_hours_to_rebook"), overdue_hours=overdue,
            reason=reason, action_owner=hrule["action_owner"], evidence=list(hold.evidence), rule_id=hold_id)
        docs = ", ".join(hold.details.get("documents_requested", []))
        if hold.type == "EXPORT_HOLD":
            seller_action = f"share the {docs} with the India customs broker ({shp.partners['india_broker']})"
        elif hold.type == "IMPORT_HOLD" and hold.reason == "DUTY_PENDING":
            amt = hold.details.get("amount_usd")
            seller_action = f"pay the pending import duty of USD {amt:.2f} (DDP terms) so US customs can release the parcel"
        elif hold.type == "IMPORT_HOLD" and hold.reason != "DUTY_PAID":
            seller_action = f"provide the {docs} to the US customs broker ({shp.partners['us_broker']})"
        elif hold.type == "DELIVERY_EXCEPTION":
            consumer_action = hold.details.get("consumer_action")
    elif status == "UNCERTAIN":
        bottleneck = Bottleneck(
            stage=stage, stage_label=stage_label, holder_role="last_mile", holder_name=carrier,
            since=anchor.time if anchor else None, reason=contradiction.message, action_owner="partner",
            evidence=list(contradiction.evidence))

    action_owner = bottleneck.action_owner if bottleneck else "none"

    # Partner ask: what we need from whoever holds the parcel.
    sid = shp.shipment_id
    if status == "STUCK" and hold is None:
        role = rule["partner_role"]
        if anchor.type == "BOOKED":
            ask = f"Please confirm when pickup will be completed for shipment {sid}, booked on {d(anchor)}."
        elif stage == "LAST_MILE":
            ask = (f"Please provide the latest scan or current location for tracking number {tn} "
                   f"(Xindus shipment {sid}); we have had no scan since {d(anchor)}.")
        elif stage == "EXPORT_CUSTOMS":
            ask = (f"Please confirm the current export clearance status of shipment {sid} (filed on {d(anchor)}) "
                   f"and share any customs query or reason for the delay.")
        else:
            ask = f"Please confirm the current status of shipment {sid}; we have had no update since {d(anchor)}."
        partner_ask = PartnerAsk(partner_role=role, partner_name=holder_name(shp, role), ask=ask, evidence=list(anchor.evidence))
    elif status == "STUCK" and hold is not None:  # missed connection, no rebooking
        ask = (f"Please confirm the new flight and departure date for shipment {sid}, which missed connecting flight "
               f"{hold.details.get('flight')} in {(hold.location or '').split(',')[0]} on {d(hold)}.")
        partner_ask = PartnerAsk(partner_role="airline", partner_name=shp.partners["airline"], ask=ask, evidence=list(hold.evidence))
    elif status == "DELAYED" and hold is not None:
        rebook = next((e for e in real if e.type == "FLIGHT_REBOOKED" and e.time > hold.time), None)
        if rebook:
            ask = (f"Please confirm that shipment {sid} is loaded on rebooked flight {rebook.details.get('flight')}, "
                   f"scheduled to depart on {fmt_date(next_due_by)}, and send the departure scan once it leaves.")
            partner_ask = PartnerAsk(partner_role="airline", partner_name=shp.partners["airline"], ask=ask,
                                     evidence=list(rebook.evidence))
    elif status == "DATA_STALE":
        role = "last_mile" if stage in ("LAST_MILE", "OUT_FOR_DELIVERY") else rule["partner_role"]
        ask = (f"Your tracking data for {tn if role == 'last_mile' else sid} has not updated since "
               f"{fmt_date(synced) if synced else 'our last sync'}; please resend the latest events and confirm where the parcel is now.")
        partner_ask = PartnerAsk(partner_role=role, partner_name=holder_name(shp, role), ask=ask, evidence=list(anchor.evidence))
    elif status == "UNCERTAIN":
        dl = delivered
        later = anchor
        ask = (f"Please confirm whether tracking number {tn} was delivered on {d(dl)}, and share proof of delivery: "
               f"a later scan in {(later.location or '').split(',')[0]} on {d(later)} conflicts with it.")
        partner_ask = PartnerAsk(partner_role="last_mile", partner_name=carrier, ask=ask, evidence=dl.evidence + later.evidence)
    elif status == "HOLD":
        role = H[hold_id]["partner_role"]
        if hold.reason == "DUTY_PAID":
            ask = f"Please confirm customs release for shipment {sid} now that duty payment is confirmed."
        elif hold.reason == "DUTY_PENDING":
            ask = (f"Please confirm the exact duty amount due for shipment {sid} and release the parcel as soon as "
                   f"payment is received.")
        else:
            ask = (f"Please confirm the full list of documents customs needs for shipment {sid} and tell us as soon "
                   f"as the parcel is released.")
        partner_ask = PartnerAsk(partner_role=role, partner_name=holder_name(shp, role), ask=ask, evidence=list(hold.evidence))
    elif status == "EXCEPTION":
        ask = (f"Please hold tracking number {tn} at your facility while we get the corrected address from the "
               f"recipient, then schedule a new delivery attempt.")
        partner_ask = PartnerAsk(partner_role="last_mile", partner_name=carrier, ask=ask, evidence=list(hold.evidence))

    # ------------------------------------------------------------ unknowns
    if status == "STUCK":
        U("when the parcel will move again, or its new delivery date", True)
        if hold is None:
            U(f"why {pub(rule['partner_role'])} has not reported any progress", False)
    elif status == "HOLD":
        U("when customs will release the parcel, or its new delivery date", True)
    elif status == "DATA_STALE":
        U(f"where the parcel is right now, because {carrier}'s tracking data is out of date", True)
    elif status == "UNCERTAIN":
        U("whether the parcel has actually been delivered", True)
    elif status == "EXCEPTION":
        U("when the next delivery attempt will be made", True)
    elif status == "DELAYED" and hold is not None:
        U("the new delivery date", True)
        U("whether the rebooked flight will leave on schedule", False)
    elif status == "DELAYED":
        U("the exact delivery date", False)
    elif status == "ON_TRACK":
        U("the exact delivery day", False)
    if any(f.code == "MISSING_EVENT" for f in flags):
        U("the exact flight dates, because the airline did not send flight updates for this parcel", False)

    return Diagnosis(
        shipment_id=sid, as_of=as_of, status=status, status_label=STATUS_LABELS[status],
        stage=stage, stage_label=stage_label, holder_role=holder_role, holder_name=h_name,
        anchor=anchor, last_event=last_event,
        hours_at_stage=round(hours, 1) if hours is not None else None,
        rule_id=rule_id, expected_hours=rule["expected_hours"] if rule else None,
        max_hours=rule["max_hours"] if rule else None,
        next_step=next_step, next_due_by=next_due_by,
        active_issue=hold, hold_rule_id=hold_id, bottleneck=bottleneck, action_owner=action_owner,
        seller_action=seller_action, consumer_action=consumer_action, partner_ask=partner_ask,
        promise=promise, holder_feed_source=feed_source, holder_feed_synced_at=synced,
        flags=flags, unknowns=unknowns, timeline=timeline)
