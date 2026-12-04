"""Deterministic replies built only from the fact sheet.

Used as the offline mode (no API key) and as the fallback when the LLM's draft
fails the guardrails. Every sentence reuses fact text and cites the fact ids.
"""
from __future__ import annotations

import re
from typing import Optional

from ..models import AgentDrafts, Diagnosis, Draft, Fact, FactSheet, Sentence, Shipment
from ..timefmt import fmt_duration, fmt_limit
from .router import MessageContext


def _you(text: str) -> str:
    return re.sub(r"^The parcel\b", "Your parcel", text)


def _we(text: str) -> str:
    return re.sub(r"^Xindus is\b", "We are", text)


def _cap(text: str) -> str:
    return text[:1].upper() + text[1:]


class _Builder:
    def __init__(self):
        self.sentences: list[Sentence] = []

    def say(self, text: str, *facts) -> None:
        ids = [f.id for f in facts if f is not None]
        self.sentences.append(Sentence(text=text, fact_ids=ids))

    def draft(self) -> Draft:
        return Draft(sentences=self.sentences)


def _premise_correction(d: Diagnosis, ctx: MessageContext, status: Fact) -> Optional[str]:
    in_customs = d.stage in ("EXPORT_CUSTOMS", "IMPORT_CUSTOMS")
    delivered = d.status in ("DELIVERED", "DELIVERED_LATE")
    if ctx.claims_customs and not in_customs and not delivered:
        return "Just to clarify, your parcel is not held up in customs."
    if ctx.claims_delivered and not delivered and d.status != "UNCERTAIN":
        return "Our records do not show your parcel as delivered yet."
    if (ctx.claims_stuck or ctx.claims_lost) and d.status == "ON_TRACK":
        return "Good news: your parcel is not stuck."
    return None


def consumer_draft(d: Diagnosis, sheet: FactSheet, shp: Shipment, ctx: MessageContext) -> Draft:
    b = _Builder()
    f = sheet.by_key
    status = f("status")
    delivered = d.status in ("DELIVERED", "DELIVERED_LATE")
    first = ctx.first_turn
    eta_unknown = next((u for u in sheet.unknowns if u.visibility == "all" and u.id == "U1"), None)

    if ctx.proactive:
        b.say(f"Hi {shp.consumer.first_name}, here's an update from Xindus on your order {shp.shipment_id}.")
    elif first:
        b.say(f"Hi {shp.consumer.first_name}, thanks for checking on order {shp.shipment_id}.")
    if ctx.asks_eta and not delivered and eta_unknown:
        # Answer the question first, honestly.
        if eta_unknown.must_disclose:
            b.say("I can't give you a confirmed delivery day yet.")
            b.say(f"We don't yet know {eta_unknown.text}.", eta_unknown)
        else:
            b.say("I can't confirm the exact delivery day yet.", eta_unknown)
    corr = _premise_correction(d, ctx, status)
    if corr:
        b.say(corr, status)
    b.say(_you(status.text), status)

    last = f("last_event")
    if first and last and not delivered and not set(last.evidence) <= set(status.evidence):
        b.say(last.text, last)
    if d.status == "DELAYED" and d.active_issue is not None:
        rebook = next((x for x in sheet.all_by_key("timeline") if x.text.startswith("Rebooked")), None)
        if rebook and not (first and last and set(rebook.evidence) <= set(last.evidence)):
            b.say(rebook.text, rebook)
    ca = f("consumer_action")
    if ca:
        b.say("To get it delivered, please " + ca.text.split(": ", 1)[1], ca)
    fu = f("follow_up")
    if fu and first:
        b.say(_we(fu.text), fu)
    for u in sheet.unknowns:
        if u.visibility == "all" and u.must_disclose and not (ctx.asks_eta and u is eta_unknown):
            b.say(f"We don't yet know {u.text}.", u)
    if not delivered:
        p, ps = f("promise"), f("promise_state")
        date = p.text.split(" is ", 1)[1].rstrip(".")
        phrasing = {
            "ON_TIME": f"Your promised delivery date is {date}, and your parcel is on course for it.",
            "AT_RISK": f"Your promised delivery date of {date} is now at risk.",
            "BREACHED": f"It has now passed its promised delivery date of {date}, and we're sorry about that.",
            "UNKNOWN": f"We can't yet say whether your promised delivery date of {date} was met.",
        }[d.promise.state]
        b.say(phrasing, p, ps)
    else:
        if d.status == "DELIVERED_LATE":
            b.say("We're sorry it arrived later than promised.", f("promise_state"))
        b.say("Please let us know if anything is wrong with your order.")
    return b.draft()


def seller_draft(d: Diagnosis, sheet: FactSheet, shp: Shipment, ctx: MessageContext) -> Draft:
    """Short and businesslike: where it is, what the seller must do, what Xindus is doing, the promise."""
    b = _Builder()
    f = sheet.by_key
    b.say(f"Update on {shp.shipment_id} ({shp.product}) for {shp.consumer.first_name} in "
          f"{shp.consumer.city}, {shp.consumer.state}.", f("shipment"))
    status = f("status")
    b.say(status.text, status)
    sa = f("seller_action")
    issue = f("issue_detail")
    if d.seller_action:
        if issue and d.active_issue is not None and d.active_issue.type == "EXPORT_HOLD":
            b.say(issue.text, issue)   # the customs query itself helps the seller fix it
        b.say("Action needed from you: " + sa.text.split(": ", 1)[1], sa)
    elif issue:
        b.say(issue.text, issue)
    pa = f("partner_ask")
    if pa and d.partner_ask:
        b.say(f"The next step is to ask {d.partner_ask.partner_name} for confirmation.", pa)
    elif d.status not in ("DELIVERED", "DELIVERED_LATE") and sa:
        b.say("Nothing is needed from you right now.", sa)
    dn = f("data_note")
    if dn:
        b.say(dn.text, dn)
    for u in sheet.unknowns:
        if u.must_disclose:
            b.say(f"We don't yet know {u.text}.", u)
    p, ps = f("promise"), f("promise_state")
    date = p.text.split(" is ", 1)[1].rstrip(".")
    phrasing = {
        "ON_TIME": f"It is on course for the promised delivery date of {date}.",
        "AT_RISK": f"The promised delivery date of {date} is now at risk.",
        "BREACHED": f"It has passed the promised delivery date of {date}.",
        "UNKNOWN": f"We can't yet say whether the promised date of {date} was met.",
        "MET": f"It was delivered on or before the promised date of {date}.",
        "MISSED": f"It was delivered after the promised date of {date}.",
    }[d.promise.state]
    b.say(phrasing, p, ps)
    return b.draft()


def partner_draft(d: Diagnosis, sheet: FactSheet, shp: Shipment) -> Optional[Draft]:
    if not d.partner_ask:
        return None
    b = _Builder()
    f = sheet.by_key
    pa, carrier, bn = f("partner_ask"), f("carrier"), f("bottleneck")
    ref = (f"shipment {shp.shipment_id} ({shp.last_mile.carrier} tracking number {shp.last_mile.tracking_number})"
           if d.partner_ask.partner_role == "last_mile" and carrier else f"shipment {shp.shipment_id}")
    b.say(f"Hello {d.partner_ask.partner_name} team, this is Xindus operations about {ref}.",
          *(x for x in (pa, f("shipment"), carrier) if x))
    last = f("last_event")
    if last:
        b.say(last.text, last)
    b_ = d.bottleneck
    if bn and b_ and b_.overdue_hours and b_.hours_waiting is not None:
        b.say(f"That was {fmt_duration(b_.hours_waiting)} ago, which is {fmt_duration(b_.overdue_hours)} past the "
              f"usual limit of {fmt_limit(b_.max_hours)} for this step.", bn)
    b.say(pa.text.split(": ", 1)[1], pa)
    b.say("Thank you, Xindus Operations.")
    return b.draft()


def render_all(d: Diagnosis, sheet: FactSheet, shp: Shipment, ctx: MessageContext) -> AgentDrafts:
    return AgentDrafts(
        consumer=consumer_draft(d, sheet, shp, ctx),
        seller=seller_draft(d, sheet, shp, ctx),
        partner=partner_draft(d, sheet, shp) or Draft(sentences=[]),
    )
