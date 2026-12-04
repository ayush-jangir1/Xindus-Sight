"""View models for the three web experiences.

Each function returns only what that person should see:
  - shopper (consumer): consumer-safe facts only, no partner names or internal details
  - seller: their own orders, the bottleneck, what they must do, what Xindus is doing
  - Xindus team: everything, including the partner message
"""
from __future__ import annotations

import re
from typing import Optional

from .agent.router import read_context
from .agent.templates import consumer_draft
from .diagnose import diagnose
from .facts import build_facts, describe
from .loader import Dataset, load
from .models import Diagnosis, Shipment
from .timefmt import fmt_date, fmt_local, local_date

TONE = {
    "ON_TRACK": "good", "DELIVERED": "good", "DELAYED": "warning", "DELIVERED_LATE": "warning",
    "UNCERTAIN": "warning", "DATA_STALE": "warning", "HOLD": "serious", "EXCEPTION": "serious", "STUCK": "critical",
}
CONSUMER_LABEL = {
    "ON_TRACK": "On its way", "DELIVERED": "Delivered", "DELIVERED_LATE": "Delivered", "DELAYED": "Running late",
    "STUCK": "Delayed", "HOLD": "Held at customs", "EXCEPTION": "Action needed", "UNCERTAIN": "Checking with carrier",
    "DATA_STALE": "Awaiting carrier update",
}
SELLER_LABEL = {
    "ON_TRACK": "On track", "DELIVERED": "Delivered", "DELIVERED_LATE": "Delivered late", "DELAYED": "Delayed",
    "STUCK": "Stuck", "HOLD": "On hold", "EXCEPTION": "Delivery failed", "UNCERTAIN": "Unconfirmed",
    "DATA_STALE": "No recent data",
}
PROMISE_LABEL = {
    "ON_TIME": "On schedule", "AT_RISK": "May arrive late", "BREACHED": "Promised date passed",
    "MET": "Arrived on time", "MISSED": "Arrived late", "UNKNOWN": "Being confirmed",
}
PROMISE_TONE = {"ON_TIME": "good", "MET": "good", "AT_RISK": "warning", "UNKNOWN": "warning",
                "BREACHED": "critical", "MISSED": "warning"}

STEPS = [
    ("booked", "Order booked"), ("pickup", "Picked up in India"), ("export", "India customs"),
    ("flight", "Flight to the US"), ("import", "US customs"), ("carrier", "With delivery carrier"),
    ("delivered", "Delivered"),
]
STAGE_STEP = {
    "PICKUP": 1, "ORIGIN_HUB": 2, "EXPORT_CUSTOMS": 2, "AWAITING_FLIGHT": 3, "IN_FLIGHT": 3,
    "IMPORT_CUSTOMS": 4, "US_GATEWAY": 5, "LAST_MILE": 5, "OUT_FOR_DELIVERY": 5, "DELIVERED": 7,
}
DONE_BY = {0: ["BOOKED"], 1: ["PICKED_UP"], 2: ["EXPORT_CLEARED"], 3: ["FLIGHT_ARRIVED"], 4: ["IMPORT_CLEARED"],
           5: ["OUT_FOR_DELIVERY", "DELIVERED"], 6: ["DELIVERED"]}


def _short(d) -> str:
    return f"{d.day} {d.strftime('%b')}"


def _slug(name: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")


def journey(d: Diagnosis) -> list[dict]:
    active = STAGE_STEP.get(d.stage, 0)
    live = [e for e in d.timeline if not e.superseded]
    out = []
    for i, (key, label) in enumerate(STEPS):
        state = "done" if i < active else ("current" if i == active else "upcoming")
        date = None
        if state == "done":
            e = next((x for t in DONE_BY[i] for x in live if x.type == t), None)
            if e is not None:
                date = _short(local_date(e.time, e.local_offset)) if e.time else "no scan"
        note = None
        if state == "current":
            if d.stage == "OUT_FOR_DELIVERY":
                label = "Out for delivery"
            anchor = d.active_issue or d.anchor
            if anchor and anchor.time:
                note = f"since {_short(local_date(anchor.time, anchor.local_offset))}"
        out.append({"key": key, "label": label, "state": state, "date": date, "note": note,
                    "tone": TONE[d.status] if state == "current" else None})
    return out


def _updates(d: Diagnosis, shp: Shipment) -> list[dict]:
    rows = []
    for e in reversed(d.timeline):
        if e.superseded:
            continue
        rows.append({"when": fmt_local(e.time, e.local_offset) if e.time else None,
                     "text": describe(e, shp), "inferred": e.inferred})
    return rows


def _you(text: str) -> str:
    return re.sub(r"^The parcel\b", "Your parcel", text)


# ---------------------------------------------------------------- shopper
def consumer_list(ds: Optional[Dataset] = None) -> list[dict]:
    ds = ds or load()
    out = []
    for sid, shp in ds.shipments.items():
        d = diagnose(sid, ds)
        out.append({"id": sid, "name": f"{shp.consumer.first_name} {shp.consumer.last_name}",
                    "city": f"{shp.consumer.city}, {shp.consumer.state}", "product": shp.product,
                    "scenario": shp.scenario, "tone": TONE[d.status] if d.status != "DELIVERED_LATE" else "good"})
    return out


def consumer_order(sid: str, ds: Optional[Dataset] = None) -> dict:
    ds = ds or load()
    shp = ds.shipment(sid)
    d = diagnose(sid, ds)
    sheet = build_facts(d, ds)
    label = "Out for delivery" if d.stage == "OUT_FOR_DELIVERY" and d.status == "ON_TRACK" else CONSUMER_LABEL[d.status]
    tone = "good" if d.status == "DELIVERED_LATE" else TONE[d.status]
    return {
        "id": sid, "first_name": shp.consumer.first_name, "name": f"{shp.consumer.first_name} {shp.consumer.last_name}",
        "city": f"{shp.consumer.city}, {shp.consumer.state}", "product": shp.product, "seller": shp.seller.name,
        "origin": shp.origin, "carrier": shp.last_mile.carrier, "tracking": shp.last_mile.tracking_number,
        "carrier_assigned": d.stage in ("LAST_MILE", "OUT_FOR_DELIVERY", "DELIVERED") or d.status in ("UNCERTAIN", "DATA_STALE", "EXCEPTION"),
        "promised": fmt_date(d.promise.promised_date), "promise_label": PROMISE_LABEL[d.promise.state],
        "promise_tone": PROMISE_TONE[d.promise.state],
        "status_label": label, "tone": tone, "headline": _you(sheet.by_key("status").text),
        "journey": journey(d), "updates": _updates(d, shp), "as_of": sheet.as_of_text, "scenario": shp.scenario,
    }


# ---------------------------------------------------------------- seller
def seller_list(ds: Optional[Dataset] = None) -> list[dict]:
    ds = ds or load()
    sellers: dict[str, dict] = {}
    for sid, shp in ds.shipments.items():
        s = sellers.setdefault(_slug(shp.seller.name), {
            "slug": _slug(shp.seller.name), "name": shp.seller.name, "contact": shp.seller.contact,
            "city": shp.seller.city, "orders": 0, "needs_action": 0})
        s["orders"] += 1
        if diagnose(sid, ds).seller_action:
            s["needs_action"] += 1
    return sorted(sellers.values(), key=lambda s: (-s["needs_action"], s["name"]))


def seller_of(sid: str, ds: Optional[Dataset] = None) -> Optional[str]:
    shp = (ds or load()).shipment(sid)
    return _slug(shp.seller.name) if shp else None


def seller_orders(slug: str, ds: Optional[Dataset] = None) -> Optional[dict]:
    ds = ds or load()
    ships = [s for s in ds.shipments.values() if _slug(s.seller.name) == slug]
    if not ships:
        return None
    orders, actions = [], []
    kpi = {"in_transit": 0, "needs_action": 0, "at_risk": 0, "delivered": 0}
    for shp in ships:
        d = diagnose(shp.shipment_id, ds)
        delivered = d.status in ("DELIVERED", "DELIVERED_LATE")
        kpi["delivered" if delivered else "in_transit"] += 1
        if d.seller_action:
            kpi["needs_action"] += 1
            actions.append({"id": shp.shipment_id, "product": shp.product, "action": d.seller_action[0].upper() + d.seller_action[1:] + "."})
        if d.promise.state in ("AT_RISK", "BREACHED"):
            kpi["at_risk"] += 1
        last = d.last_event
        orders.append({
            "id": shp.shipment_id, "product": shp.product,
            "customer": f"{shp.consumer.first_name} {shp.consumer.last_name[0]}.", "city": f"{shp.consumer.city}, {shp.consumer.state}",
            "status": d.status, "label": SELLER_LABEL[d.status], "tone": TONE[d.status],
            "stage_label": d.stage_label.replace("the delivery carrier", shp.last_mile.carrier),
            "journey": journey(d), "promised": fmt_date(d.promise.promised_date),
            "promise_label": PROMISE_LABEL[d.promise.state], "promise_tone": PROMISE_TONE[d.promise.state],
            "needs_action": bool(d.seller_action),
            "last_update": {"when": fmt_local(last.time, last.local_offset) if last else None,
                            "text": describe(last, shp) if last else None},
        })
    order_rank = {"critical": 0, "serious": 1, "warning": 2, "good": 3}
    orders.sort(key=lambda o: (not o["needs_action"], order_rank[o["tone"]], o["id"]))
    s = ships[0].seller
    return {"seller": {"slug": slug, "name": s.name, "contact": s.contact, "first_name": s.contact.split()[0], "city": s.city},
            "kpis": kpi, "actions": actions, "orders": orders, "as_of": fmt_local(ds.as_of, "+05:30")}


def seller_order(sid: str, ds: Optional[Dataset] = None) -> dict:
    ds = ds or load()
    shp = ds.shipment(sid)
    d = diagnose(sid, ds)
    sheet = build_facts(d, ds)
    f = sheet.by_key
    must = [u.text for u in sheet.unknowns if u.must_disclose]
    doing = None
    if d.partner_ask:
        doing = f"Draft request to {d.partner_ask.partner_name}: {d.partner_ask.ask}"
    consumer_msg = consumer_draft(d, sheet, shp, read_context("")).message
    return {
        "id": sid, "product": shp.product, "customer": f"{shp.consumer.first_name} {shp.consumer.last_name}",
        "city": f"{shp.consumer.city}, {shp.consumer.state}", "label": SELLER_LABEL[d.status], "tone": TONE[d.status],
        "headline": f("status").text, "holder": f("holder").text if f("holder") else None,
        "bottleneck": f("bottleneck").text if f("bottleneck") and not d.seller_action else None,
        "issue": f("issue_detail").text if f("issue_detail") else None,
        "action": (d.seller_action[0].upper() + d.seller_action[1:] + ".") if d.seller_action else None,
        "doing": doing, "unknowns": must,
        "promised": fmt_date(d.promise.promised_date), "promise_label": PROMISE_LABEL[d.promise.state],
        "promise_tone": PROMISE_TONE[d.promise.state], "promise_text": f("promise_state").text,
        "carrier": shp.last_mile.carrier, "tracking": shp.last_mile.tracking_number,
        "journey": journey(d), "updates": _updates(d, shp), "consumer_message": consumer_msg,
    }


# ---------------------------------------------------------------- Xindus team
def ops_overview(ds: Optional[Dataset] = None) -> dict:
    ds = ds or load()
    rows = []
    kpi = {"total": 0, "on_track": 0, "attention": 0, "data_issues": 0, "promise_risk": 0}
    for sid, shp in ds.shipments.items():
        d = diagnose(sid, ds)
        flags = sorted({f.code for f in d.flags if f.severity != "info"})
        kpi["total"] += 1
        if d.status in ("ON_TRACK", "DELIVERED", "DELIVERED_LATE"):
            kpi["on_track"] += 1
        if d.status in ("STUCK", "HOLD", "EXCEPTION", "DELAYED"):
            kpi["attention"] += 1
        if d.status in ("UNCERTAIN", "DATA_STALE") or "MISSING_EVENT" in flags:
            kpi["data_issues"] += 1
        if d.promise.state in ("AT_RISK", "BREACHED", "MISSED"):
            kpi["promise_risk"] += 1
        group = ("delivered" if d.status in ("DELIVERED", "DELIVERED_LATE") else
                 "data" if d.status in ("UNCERTAIN", "DATA_STALE") or flags else
                 "attention" if d.status in ("STUCK", "HOLD", "EXCEPTION", "DELAYED") else "on_track")
        if d.status in ("STUCK", "HOLD", "EXCEPTION", "DELAYED"):
            group = "attention"
        rows.append({
            "id": sid, "product": shp.product, "scenario": shp.scenario, "status": d.status,
            "label": SELLER_LABEL[d.status], "tone": TONE[d.status], "group": group,
            "stage_label": d.stage_label.replace("the delivery carrier", shp.last_mile.carrier),
            "holder": d.holder_name, "action_owner": d.action_owner, "promise": d.promise.state,
            "flags": flags, "seller": shp.seller.name, "route": f"{shp.seller.city} → {shp.consumer.city}, {shp.consumer.state}",
        })
    return {"kpis": kpi, "shipments": rows, "as_of": fmt_local(ds.as_of, "-05:00")}


def ops_shipment(sid: str, ds: Optional[Dataset] = None) -> dict:
    ds = ds or load()
    shp = ds.shipment(sid)
    d = diagnose(sid, ds)
    sheet = build_facts(d, ds)
    diag = d.model_dump(mode="json", exclude={"timeline"})
    diag["timeline"] = [{
        "type": e.type, "text": describe(e, shp), "when": fmt_local(e.time, e.local_offset) if e.time else None,
        "source": e.source, "evidence": e.evidence, "inferred": e.inferred, "superseded": e.superseded, "note": e.note,
    } for e in d.timeline]
    return {
        "shipment": {"id": sid, "product": shp.product, "seller": shp.seller.name,
                     "customer": f"{shp.consumer.first_name} {shp.consumer.last_name}",
                     "route": f"{shp.origin} → {shp.destination}", "carrier": shp.last_mile.carrier,
                     "tracking": shp.last_mile.tracking_number, "scenario": shp.scenario},
        "label": SELLER_LABEL[d.status], "tone": TONE[d.status], "promised": fmt_date(d.promise.promised_date),
        "promise_label": PROMISE_LABEL[d.promise.state], "promise_tone": PROMISE_TONE[d.promise.state],
        "journey": journey(d), "diagnosis": diag, "facts": sheet.model_dump(mode="json"), "as_of": sheet.as_of_text,
    }
