"""Messaging agent: a sub-agent that writes ONE message for ONE audience, from the fact sheet.

The root (ops) agent decides who must hear about a problem and why; it then hands the
Messaging agent an assignment like "partner follow-up to PacWest Courier for XS2003".

The Messaging agent:
  - writes the draft with Gemma (or Claude) when asked to, otherwise uses the verified template
  - cites the fact ids behind every sentence
  - is checked by the guardrails; an LLM draft that fails is retried once, then the template is used
  - can NOT choose recipients, change facts or send anything
"""
from __future__ import annotations

import asyncio
import time

from google.adk import Context

from ..adk_runtime import run_workflow, write_drafts
from typing import Literal, Optional

from pydantic import BaseModel, Field

from ..models import Diagnosis, Draft, FactSheet, Shipment
from ..timefmt import local_date
from . import llm
from .guardrails import Violation, check_draft
from .router import MessageContext
from .templates import _Builder, consumer_draft, partner_draft, seller_draft

Purpose = Literal["partner_followup", "seller_action", "seller_update", "customer_update", "escalation", "data_request"]
AUDIENCE = {"partner_followup": "partner", "seller_action": "seller", "seller_update": "seller",
            "customer_update": "consumer", "escalation": "seller", "data_request": "partner"}
LLM_PURPOSES = {"partner_followup", "seller_action", "seller_update", "customer_update"}
WHO = {"consumer": "customer", "seller": "seller", "partner": "partner holding the parcel"}


class Written(BaseModel):
    draft: Draft
    source: Literal["template", "llm", "llm_retry"]
    violations: list[Violation] = Field(default_factory=list)
    notes: list[str] = Field(default_factory=list)


# ---------------------------------------------------------------- templates the chat agent doesn't have
def escalation_template(d: Diagnosis, sheet: FactSheet, shp: Shipment, raised: list[str]) -> Draft:
    b, f = _Builder(), sheet.by_key
    b.say(f"Escalation for shipment {shp.shipment_id} ({shp.product}) from {shp.seller.name}.", f("shipment"))
    b.say(f("status").text, f("status"))
    if f("bottleneck"):
        b.say(f("bottleneck").text, f("bottleneck"))
    if raised:
        b.say(f"The ops agent has drafted: {', '.join(raised)}.")
    for u in sheet.unknowns:
        if u.must_disclose:
            b.say(f"We don't yet know {u.text}.", u)
    b.say(f("promise_state").text, f("promise_state"), f("promise"))
    b.say("Please assign an owner for this case.")
    return b.draft()


def data_request_template(sheet: FactSheet, shp: Shipment, partner: str) -> Draft:
    b, f = _Builder(), sheet.by_key
    b.say(f"Hello {partner} team, this is Xindus operations about shipment {shp.shipment_id}.", f("shipment"))
    b.say(f("data_note").text, f("data_note"))
    b.say("Please send the missing flight records for this shipment so our tracking is complete.")
    b.say("Thank you, Xindus Operations.")
    return b.draft()


class MessagingAgent:
    name = "Messaging agent"

    def template(self, purpose: Purpose, d: Diagnosis, sheet: FactSheet, shp: Shipment,
                 raised: Optional[list[str]] = None) -> Draft:
        if purpose == "partner_followup":
            return partner_draft(d, sheet, shp)
        if purpose in ("seller_action", "seller_update"):
            return seller_draft(d, sheet, shp, MessageContext())
        if purpose == "customer_update":
            return consumer_draft(d, sheet, shp, MessageContext(proactive=True))
        if purpose == "escalation":
            return escalation_template(d, sheet, shp, raised or [])
        return data_request_template(sheet, shp, shp.partners.get("airline", "the airline"))

    def write(self, purpose: Purpose, d: Diagnosis, sheet: FactSheet, shp: Shipment, *, use_llm: bool = False,
              raised: Optional[list[str]] = None, budget: float = 25) -> Written:
        async def write_one(ctx: Context, node_input: str):
            result = await self.write_async(ctx, purpose, d, sheet, shp, use_llm=use_llm, raised=raised, budget=budget)
            return result.model_dump(mode="json")
        return Written.model_validate(asyncio.run(run_workflow("write_notice", write_one, purpose)))

    async def write_async(self, ctx, purpose, d, sheet, shp, *, use_llm=False, raised=None, budget=25):
        deadline = time.monotonic() + budget
        aud = AUDIENCE[purpose]
        today = local_date(d.as_of, shp.destination_tz)
        def check(dr):
            violations = check_draft(dr, aud, sheet, shp, today=today)
            key = {"seller_action": "seller_action", "partner_followup": "partner_ask"}.get(purpose)
            required = sheet.by_key(key) if key else None
            if required and not any(required.id in sentence.fact_ids for sentence in dr.sentences):
                violations.append(Violation(audience=aud, code="MISSING_ACTION", message="Include the requested action and cite its fact."))
            if purpose == "seller_action" and d.active_issue and d.active_issue.reason == "DUTY_PENDING":
                amount = d.active_issue.details.get("amount_usd")
                if amount is not None and f"{amount:.2f}" not in dr.message:
                    violations.append(Violation(audience=aud, code="MISSING_DUTY_AMOUNT",
                                                message="Include the exact duty amount from the seller action."))
            return violations
        notes: list[str] = []
        if use_llm and purpose in LLM_PURPOSES and llm.available():
            brief = (f"(No incoming message. Xindus is writing first: a proactive {purpose.replace('_', ' ')} to the "
                     f"{WHO[aud]}. Write only the {aud} draft; do not thank them for asking.)")
            try:
                out, raw = await write_drafts(ctx, d, sheet, shp, brief, aud, only=(aud,), background=True, budget=budget)
                draft, v = getattr(out, aud), check(getattr(out, aud))
                if not v:
                    return Written(draft=draft, source="llm", notes=[f"Written by {llm.name()}; passed all checks"])
                notes.append(f"{llm.name()} draft failed {len(v)} check(s): " + ", ".join(sorted({x.code for x in v})))
                from .prompts import build_feedback
                out2, _ = await write_drafts(ctx, d, sheet, shp, brief, aud, only=(aud,), previous=raw,
                                       feedback=build_feedback(v), background=True, budget=deadline - time.monotonic())
                draft2, v2 = getattr(out2, aud), check(getattr(out2, aud))
                if not v2:
                    return Written(draft=draft2, source="llm_retry", notes=notes + ["Fixed on retry; passed all checks"])
                notes.append("Retry also failed; using the verified template")
            except llm.LLMError as e:
                notes.append(f"{llm.name()} unavailable ({str(e)[:80]}); using the verified template")
        draft = self.template(purpose, d, sheet, shp, raised)
        return Written(draft=draft, source="template", violations=check(draft), notes=notes or ["Verified template"])


MESSAGING = MessagingAgent()
