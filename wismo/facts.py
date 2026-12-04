"""Step 4 of the diagnosis: turn a Diagnosis into a numbered fact sheet.

The fact sheet is the ONLY thing the agent sees. Each fact:
  - has an id (F1, F2, ...) that replies must cite,
  - lists the raw event ids (or the shipment record) it comes from, plus a rule id
    if a rule was applied,
  - is marked `all` (safe for the consumer) or `internal` (seller and partner only).

Dates are written as "29 Nov 2026" and durations as "5 days" / "72 hours", so the
guardrails can parse them back out and check every date in a reply.
"""
from __future__ import annotations

import re
from typing import Optional

from .diagnose import holder_name, public_role
from .loader import Dataset, load
from .models import Diagnosis, Fact, FactSheet, Shipment, TimelineEntry
from .timefmt import fmt_date, fmt_duration, fmt_limit, fmt_local, local_date
from .timeline import INFERRED_LABEL

AIRPORTS = {
    "DEL": "Delhi", "BOM": "Mumbai", "MAA": "Chennai", "BLR": "Bengaluru", "DXB": "Dubai",
    "FRA": "Frankfurt", "JFK": "New York (JFK)", "ORD": "Chicago (ORD)", "LAX": "Los Angeles (LAX)",
}
COUNTRIES = {"IN", "AE", "DE", "US"}


def place(loc: Optional[str]) -> str:
    """'Delhi, IN (DEL)' -> 'Delhi'; 'New York, US (JFK)' -> 'New York (JFK)'; 'Jamaica, NY' unchanged."""
    if not loc:
        return "an unknown location"
    m = re.match(r"^(.*?), ([A-Z]{2})(?: \(([A-Z]{3})\))?$", loc)
    if not m or m.group(2) not in COUNTRIES:
        return loc
    city, country, code = m.groups()
    return f"{city} ({code})" if country == "US" and code else city


def describe(e: TimelineEntry, shp: Shipment) -> str:
    """Plain-language description of a timeline entry, safe to show the consumer."""
    loc, det, carrier = place(e.location), e.details or {}, shp.last_mile.carrier
    t = e.type
    if e.inferred:
        return f"{INFERRED_LABEL.get(t, t)}: no update was received for this step; it is implied by later events"
    flight = det.get("flight")
    if t == "BOOKED":
        return f"Shipment booked with Xindus in {loc}"
    if t == "PICKED_UP":
        return f"Picked up from the seller in {loc}"
    if t == "RECEIVED_AT_HUB":
        return f"Received at the Xindus hub in {loc}"
    if t == "EXPORT_FILED":
        return f"Export customs filing submitted in {loc}"
    if t == "EXPORT_HOLD":
        return f"India export customs put the parcel on hold in {loc} and asked for additional documents"
    if t == "EXPORT_CLEARED":
        return f"Cleared India export customs in {loc}"
    if t == "FLIGHT_DEPARTED":
        return f"Departed {AIRPORTS.get(det.get('from'), loc)} on flight {flight} to {AIRPORTS.get(det.get('to'), 'its next airport')}"
    if t == "TRANSIT_ARRIVED":
        return f"Arrived at the transit hub in {loc} on flight {flight}"
    if t == "CONNECTION_MISSED":
        return f"Missed its connecting flight {flight} in {loc}"
    if t == "FLIGHT_REBOOKED":
        from datetime import datetime
        sched = det.get("scheduled_departure")
        when = ""
        if sched:
            sdt = datetime.fromisoformat(sched)
            when = f", scheduled to depart on {fmt_local(sdt, sched[-6:])}"
        return (f"Rebooked onto flight {flight} from {AIRPORTS.get(det.get('from'), loc)} to "
                f"{AIRPORTS.get(det.get('to'), 'the US')}{when}")
    if t == "FLIGHT_ARRIVED":
        return f"Arrived in the US at {loc}"
    if t == "IMPORT_ENTRY_FILED":
        return f"US customs entry filed at {loc}"
    if t == "IMPORT_HOLD":
        if e.reason == "DUTY_PAID":
            return f"Import duty payment confirmed at {loc}; customs release is pending"
        if e.reason == "DUTY_PENDING":
            return f"Held by US customs at {loc} until the import duty is paid"
        return f"Held by US customs at {loc}, which asked for additional documents"
    if t == "IMPORT_CLEARED":
        return f"Released by US customs at {loc}"
    if t == "HANDED_TO_CARRIER":
        return f"Handed over to {det.get('carrier', carrier)} at {loc} (tracking number {det.get('tracking_number', shp.last_mile.tracking_number)})"
    if t == "CARRIER_SCAN":
        return f"{carrier} scan in {loc}: {det.get('desc') or e.raw_code}"
    if t == "OUT_FOR_DELIVERY":
        return f"Out for delivery with {carrier} in {loc}"
    if t == "DELIVERED":
        return f"{carrier} reported it delivered in {loc} ({det.get('desc') or e.raw_code})"
    if t == "DELIVERY_EXCEPTION":
        return f"{carrier} could not deliver it in {loc}: {det.get('reason') or e.raw_code}"
    return f"{t} in {loc}"


def entry_text(e: TimelineEntry, shp: Shipment) -> str:
    if e.inferred or e.time is None:
        return describe(e, shp) + "."
    return f"{describe(e, shp)} on {fmt_local(e.time, e.local_offset)}."


def build_facts(d: Diagnosis, ds: Optional[Dataset] = None) -> FactSheet:
    ds = ds or load()
    rules = ds.rules
    shp = ds.shipment(d.shipment_id)
    carrier, tn = shp.last_mile.carrier, shp.last_mile.tracking_number
    facts: list[Fact] = []
    ship_ev = [f"shipment:{shp.shipment_id}"]

    def add(key, text, vis="all", evidence=None, rule_id=None) -> Fact:
        f = Fact(id=f"F{len(facts) + 1}", key=key, text=text, visibility=vis,
                 evidence=list(evidence or []), rule_id=rule_id)
        facts.append(f)
        return f

    def dt(e: TimelineEntry) -> str:
        return fmt_date(local_date(e.time, e.local_offset))

    pub = lambda role: public_role(shp, role, rules)  # noqa: E731
    a, issue, b = d.anchor, d.active_issue, d.bottleneck
    as_of_text = fmt_local(d.as_of, shp.destination_tz)

    # --- the order itself
    add("shipment", f"Order {shp.shipment_id}: {shp.product} from {shp.seller.name} in {shp.seller.city}, India, "
                    f"to {shp.consumer.city}, {shp.consumer.state}.", evidence=ship_ev)
    add("as_of", f"This information is current as of {as_of_text}.", evidence=ship_ev)

    # --- current status (the headline fact)
    st = d.status
    hours, exp, mx = d.hours_at_stage, d.expected_hours, d.max_hours
    stage_label = d.stage_label.replace("the delivery carrier", carrier)
    ev = list(a.evidence) if a else []
    if st == "ON_TRACK":
        text = (f"The parcel is {stage_label}, and it is moving normally: the last update was {fmt_duration(hours)} "
                f"ago, within the usual {fmt_limit(exp)} for this step.")
    elif st == "DELAYED" and issue is None:
        text = (f"The parcel is {stage_label}; this step is taking longer than usual ({fmt_duration(hours)} so far "
                f"against a usual {fmt_limit(exp)}), but it is still within the normal maximum of {fmt_limit(mx)}.")
    elif st == "DELAYED":
        text = (f"The parcel missed its connecting flight in {place(issue.location)} on {dt(issue)} and has been "
                f"rebooked, so it is running behind schedule.")
        ev = list(issue.evidence)
    elif st == "STUCK" and issue is not None:
        text = (f"The parcel missed its connecting flight in {place(issue.location)} on {dt(issue)} and no new flight "
                f"has been booked in the {fmt_duration(b.hours_waiting)} since; rebooking normally happens within "
                f"{fmt_limit(b.max_hours)}.")
        ev = list(issue.evidence)
    elif st == "STUCK" and a.type == "BOOKED":
        text = (f"The parcel has not yet been picked up from the seller: pickup was booked on {dt(a)}, "
                f"{fmt_duration(hours)} ago, and normally happens within {fmt_limit(mx)}.")
    elif st == "STUCK" and a.type == "HANDED_TO_CARRIER":
        text = (f"The parcel was handed to {carrier} on {dt(a)} and {carrier} has not scanned it since, "
                f"{fmt_duration(hours)} ago; a first scan normally happens within {fmt_limit(mx)}.")
    elif st == "STUCK" and a.type == "CARRIER_SCAN":
        text = (f"The parcel is with {carrier} and has had no new scan for {fmt_duration(hours)}, since {dt(a)}; "
                f"scans normally happen at least every {fmt_limit(mx)}.")
    elif st == "STUCK":
        text = (f"The parcel is {stage_label} and there has been no update for {fmt_duration(hours)}, since {dt(a)}; "
                f"this step normally takes up to {fmt_limit(mx)}.")
    elif st == "HOLD" and issue.type == "EXPORT_HOLD":
        text = f"The parcel has been on hold at India export customs since {dt(issue)}: customs has asked for additional documents."
        ev = list(issue.evidence)
    elif st == "HOLD" and issue.reason == "DUTY_PAID":
        text = "The import duty payment is confirmed. The parcel is still awaiting US customs release."
        ev = list(issue.evidence)
    elif st == "HOLD" and issue.reason == "DUTY_PENDING":
        text = f"The parcel has been on hold at US customs since {dt(issue)}, waiting for the import duty to be paid."
        ev = list(issue.evidence)
    elif st == "HOLD":
        text = f"The parcel has been on hold at US customs since {dt(issue)}: customs has asked for additional documents."
        ev = list(issue.evidence)
    elif st == "EXCEPTION":
        text = (f"{carrier} could not deliver the parcel on {dt(issue)} in {place(issue.location)} because "
                f"{issue.details.get('reason', 'of a delivery problem')}.")
        ev = list(issue.evidence)
    elif st in ("DELIVERED", "DELIVERED_LATE"):
        dl = next(e for e in d.timeline if e.type == "DELIVERED" and not e.superseded)
        text = f"The parcel was delivered on {dt(dl)} in {place(dl.location)}."
        if st == "DELIVERED_LATE":
            text = text[:-1] + f", after the promised date of {fmt_date(d.promise.promised_date)}."
        ev = list(dl.evidence)
    elif st == "UNCERTAIN":
        dl = next(e for e in d.timeline if e.type == "DELIVERED" and not e.superseded)
        text = (f"Our tracking data conflicts: {carrier} reported the parcel delivered on {dt(dl)} in "
                f"{place(dl.location)}, but then scanned it again in {place(a.location)} on {dt(a)}, so we cannot "
                f"confirm that it has been delivered.")
        ev = list(dl.evidence) + list(a.evidence)
    elif st == "DATA_STALE":
        synced = d.holder_feed_synced_at
        text = (f"The last scan we have from {carrier} was on {dt(a)} in {place(a.location)}, and {carrier}'s "
                f"tracking data for this parcel has not updated since {fmt_date(synced) if synced else 'our last sync'}, "
                f"so our information may be out of date.")
    else:
        text = f"Current status: {d.status_label}."
    add("status", text, evidence=ev, rule_id=d.hold_rule_id or d.rule_id)

    # --- latest real event
    if d.last_event:
        add("last_event", f"Latest update received: {entry_text(d.last_event, shp)}", evidence=d.last_event.evidence)

    # --- promise
    p = fmt_date(d.promise.promised_date)
    add("promise", f"The promised delivery date is {p}.", evidence=ship_ev)
    as_of_date = fmt_date(local_date(d.as_of, shp.destination_tz))
    ps = d.promise.state
    promise_text = {
        "ON_TIME": "At its current pace, the parcel is on course for the promised delivery date.",
        "AT_RISK": f"As of {as_of_date}, the promised delivery date of {p} is at risk.",
        "BREACHED": f"The promised delivery date of {p} has passed and the parcel has not been delivered.",
        "MET": f"It was delivered on or before the promised date of {p}.",
        "MISSED": f"It was delivered after the promised date of {p}.",
        "UNKNOWN": f"Because of the conflicting data, we cannot yet say whether the promised date of {p} was met.",
    }[ps]
    add("promise_state", promise_text, evidence=ship_ev + ev, rule_id=d.rule_id if ps in ("ON_TIME", "AT_RISK") else None)

    # --- carrier details once the carrier is involved
    if d.stage in ("LAST_MILE", "OUT_FOR_DELIVERY", "DELIVERED") or st in ("UNCERTAIN", "DATA_STALE", "EXCEPTION"):
        ho = next((e for e in d.timeline if e.type == "HANDED_TO_CARRIER" and not e.inferred), None)
        add("carrier", f"Delivery carrier: {carrier}, tracking number {tn}.", evidence=ho.evidence if ho else ship_ev)

    # --- next step
    if st in ("ON_TRACK",):
        add("next_step", f"Next expected step: {d.next_step}, which normally happens within {fmt_limit(exp)} of the previous step.",
            evidence=ev, rule_id=d.rule_id)
    elif st == "DELAYED" and issue is None:
        add("next_step", f"Next expected step: {d.next_step}.", evidence=ev, rule_id=d.rule_id)
    elif st == "STUCK" and issue is None and d.next_due_by:
        add("next_step", f"Next expected step: {d.next_step}. Under standard transit times it should have happened by "
                         f"{fmt_date(local_date(d.next_due_by, a.local_offset))}.", evidence=ev, rule_id=d.rule_id)
    elif st in ("STUCK", "DELAYED") and issue is not None:
        add("next_step", f"Next expected step: {d.next_step}.", evidence=list(issue.evidence), rule_id=d.hold_rule_id)
    elif st == "HOLD" and issue.reason == "DUTY_PAID":
        add("next_step", "Next expected step: release by US customs.", evidence=issue.evidence, rule_id=d.hold_rule_id)
    elif st == "HOLD":
        cond = "the import duty is paid" if issue.reason == "DUTY_PENDING" else "the requested documents are accepted"
        add("next_step", f"Next expected step: {d.next_step}, once {cond}.", evidence=list(issue.evidence), rule_id=d.hold_rule_id)
    elif st == "EXCEPTION":
        add("next_step", "Next expected step: a new delivery attempt once the address is corrected.",
            evidence=list(issue.evidence), rule_id=d.hold_rule_id)

    # --- full timeline (each step citable)
    for e in d.timeline:
        if e.superseded:
            continue
        add("timeline", entry_text(e, shp), evidence=e.evidence)

    # --- data quality notes the consumer may hear about
    missing = next((f for f in d.flags if f.code == "MISSING_EVENT"), None)
    if missing:
        steps = [INFERRED_LABEL[e.type].lower() for e in d.timeline if e.inferred]
        add("data_note", f"We did not receive updates for these steps: {', '.join(steps)}. They are implied by later events.")

    # --- holder feed freshness
    if d.holder_feed_source and st not in ("DELIVERED", "DELIVERED_LATE"):
        synced = d.holder_feed_synced_at
        role = ("last_mile" if d.stage in ("LAST_MILE", "OUT_FOR_DELIVERY")
                else "first_mile" if d.stage == "PICKUP" else _feed_role(d.holder_feed_source))
        if synced:
            add("feed", f"Our latest data sync from {pub(role)} for this parcel was on {fmt_local(synced, shp.destination_tz)}.",
                evidence=[f"feed:{shp.shipment_id}:{d.holder_feed_source}"])

    # --- consumer action
    if d.consumer_action:
        add("consumer_action", f"Action needed from the recipient: {d.consumer_action}.", evidence=list(issue.evidence),
            rule_id=d.hold_rule_id)

    # --- follow-up the consumer can be told about
    if d.partner_ask:
        role = d.partner_ask.partner_role
        who = (f"its {'India hub' if role == 'xindus_india' else 'US gateway'} team" if role.startswith("xindus")
               else pub(role))
        add("follow_up", f"The next step is to ask {who} for confirmation.", evidence=d.partner_ask.evidence)

    # --- internal facts (seller and partner only)
    if d.holder_role not in ("none",):
        add("holder", f"The parcel is currently with {d.holder_name} ({_role_text(d.holder_role, rules, shp)}).",
            vis="internal", evidence=ev)
    if b:
        owner = {"seller": "the seller", "consumer": "the recipient", "xindus_ops": "Xindus operations",
                 "partner": b.holder_name}.get(b.action_owner, b.action_owner)
        btext = f"Bottleneck: {b.stage_label.replace('the delivery carrier', carrier)}"
        if b.hours_waiting is not None:
            btext += f", for {fmt_duration(b.hours_waiting)}"
        if b.overdue_hours:
            btext += f", which is {fmt_duration(b.overdue_hours)} past the {fmt_limit(b.max_hours)} limit"
        btext += f". Action owner: {owner}."
        add("bottleneck", btext, vis="internal", evidence=b.evidence, rule_id=b.rule_id)
    if issue is not None and issue.type != "DELIVERY_EXCEPTION":
        det = issue.details
        docs = ", ".join(det.get("documents_requested", []))
        if issue.type == "EXPORT_HOLD":
            itext = f"Customs query reported by {shp.partners['india_broker']}: {det.get('reason')}. Documents requested: {docs}."
        elif issue.reason == "DUTY_PAID":
            itext = "The US customs broker confirmed duty payment. Customs release is still pending."
        elif issue.reason == "DUTY_PENDING":
            itext = (f"Reported by {shp.partners['us_broker']}: {det.get('reason')}; amount due USD "
                     f"{det.get('amount_usd', 0):.2f}, payable by the seller under DDP terms.")
        elif issue.type == "IMPORT_HOLD":
            itext = f"Reported by {shp.partners['us_broker']}: {det.get('reason')}. Documents requested: {docs}."
        else:
            itext = f"Airline report from {shp.partners['airline']}: {det.get('reason')}."
        add("issue_detail", itext, vis="internal", evidence=list(issue.evidence), rule_id=d.hold_rule_id)
    if d.seller_action:
        add("seller_action", f"Action needed from the seller: {d.seller_action}.", vis="internal",
            evidence=b.evidence if b else ev, rule_id=b.rule_id if b else None)
    elif st not in ("DELIVERED", "DELIVERED_LATE"):
        add("seller_action", "No action is needed from the seller right now.", vis="internal", evidence=ev)
    if d.partner_ask:
        add("partner_ask", f"Request to {d.partner_ask.partner_name}: {d.partner_ask.ask}", vis="internal",
            evidence=d.partner_ask.evidence, rule_id=b.rule_id if b else None)

    return FactSheet(shipment_id=d.shipment_id, as_of_text=as_of_text, facts=facts, unknowns=list(d.unknowns))


def _feed_role(source: str) -> str:
    return {"xindus_ops": "xindus_us", "in_broker_api": "india_broker", "airline_api": "airline",
            "us_broker_api": "us_broker"}.get(source, "last_mile")


def _role_text(role: str, rules: dict, shp: Shipment) -> str:
    return {
        "seller": "the seller; not yet collected",
        "xindus_india": "Xindus processing hub in India",
        "india_broker": "India export customs broker",
        "airline": "airline",
        "us_broker": "US customs broker",
        "xindus_us": "Xindus US gateway",
        "last_mile": "last-mile carrier",
    }.get(role, role)


def diagnose_with_facts(sid: str) -> tuple[Diagnosis, FactSheet]:
    from .diagnose import diagnose
    d = diagnose(sid)
    return d, build_facts(d)
