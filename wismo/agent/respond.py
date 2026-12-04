"""Answer one chat message: route -> diagnose -> draft (LLM or template) -> guardrails -> reply."""
from __future__ import annotations

import asyncio
import os
import time
from typing import Any, Literal, Optional

from google.adk import Context
from google.adk.workflow import node
from pydantic import BaseModel, Field

from ..adk_runtime import run_workflow, write_drafts
from ..diagnose import diagnose
from ..facts import build_facts
from ..loader import Dataset, load
from ..models import AgentDrafts, Diagnosis, Draft, FactSheet, Sentence
from ..timefmt import local_date
from . import llm, templates
from .guardrails import Violation, check_draft
from .router import Session, ask_for_id_text, not_found_text, route

AUDIENCES = ("consumer", "seller", "partner")
Mode = Literal["auto", "llm", "template"]


class DraftResult(BaseModel):
    audience: str
    message: str
    draft: Draft
    source: Literal["llm", "llm_retry", "template", "template_fallback", "fixed"]
    violations: list[Violation] = Field(default_factory=list)          # on the draft that was used
    rejected_violations: list[Violation] = Field(default_factory=list) # on LLM drafts that were thrown away
    addressee: Optional[str] = None


class AgentResponse(BaseModel):
    sender: str
    message: str
    route: str
    shipment_id: Optional[str] = None
    reply: str
    reply_source: str
    drafts: dict[str, DraftResult] = Field(default_factory=dict)
    diagnosis: Optional[Diagnosis] = None
    facts: Optional[FactSheet] = None
    mode_used: str
    llm_error: Optional[str] = None
    injection_suspected: bool = False


def _fixed(sender: str, text: str) -> DraftResult:
    d = Draft(sentences=[Sentence(text=text, fact_ids=[])])
    return DraftResult(audience=sender, message=text, draft=d, source="fixed")


def respond(message: str, sender: str = "consumer", session: Optional[Session] = None,
            mode: Mode = "auto", ds: Optional[Dataset] = None, client: Any = None,
            only_sender: bool = False, llm_budget: Optional[float] = None) -> AgentResponse:
    """Synchronous entry point for the CLI and HTTP worker threads."""
    return asyncio.run(respond_async(message, sender, session, mode, ds, client, only_sender, llm_budget))


async def respond_async(message, sender="consumer", session=None, mode="auto", ds=None, client=None,
                        only_sender=False, llm_budget=None):
    async def chat_root(ctx: Context, node_input: str):
        result = await _answer(ctx, node_input, sender, session, mode, ds, client, only_sender, llm_budget)
        return result.model_dump(mode="json")

    return AgentResponse.model_validate(await run_workflow("chat_root", chat_root, message))


async def _answer(ctx, message, sender, session, mode, ds, client, only_sender, llm_budget):
    ds = ds or load()
    session = session or Session(sender=sender)
    r = route(message, session, ds)
    offline = os.getenv("WISMO_OFFLINE") == "1"   # tests set this so real keys in .env are never used
    use_llm = mode == "llm" or (mode == "auto" and (client is not None or (llm.available() and not offline)))

    def finish(resp: AgentResponse) -> AgentResponse:
        session.history.append(("user", message))
        session.history.append(("assistant", resp.reply))
        return resp

    if r.kind == "ask_for_id":
        text = ask_for_id_text()
        return finish(AgentResponse(sender=sender, message=message, route=r.kind, reply=text, reply_source="fixed",
                                    drafts={sender: _fixed(sender, text)}, mode_used="fixed",
                                    injection_suspected=r.context.injection_suspected))
    if r.kind == "not_found":
        text = not_found_text(r.shipment_id)
        return finish(AgentResponse(sender=sender, message=message, route=r.kind, shipment_id=r.shipment_id,
                                    reply=text, reply_source="fixed", drafts={sender: _fixed(sender, text)},
                                    mode_used="fixed", injection_suspected=r.context.injection_suspected))

    session.last_shipment_id = r.shipment_id
    r.context.first_turn = r.shipment_id not in session.greeted
    session.greeted.add(r.shipment_id)
    shp = ds.shipment(r.shipment_id)
    @node
    def diagnose_order(node_input: str):
        return diagnose(node_input, ds).model_dump(mode="json")

    d = Diagnosis.model_validate(await ctx.run_node(diagnose_order, r.shipment_id))
    sheet = build_facts(d, ds)
    today = local_date(d.as_of, shp.destination_tz)
    partner_needed = d.partner_ask is not None
    tmpl = templates.render_all(d, sheet, shp, r.context)

    def check(drafts: AgentDrafts, aud: str) -> list[Violation]:
        if aud == "partner" and not partner_needed:
            return []
        return check_draft(getattr(drafts, aud), aud, sheet, shp, user_message=message, today=today,
                           required=True)

    results: dict[str, DraftResult] = {}
    llm_error = None
    attempts: list[tuple[AgentDrafts, dict[str, list[Violation]]]] = []
    llm_auds = (sender,) if only_sender else AUDIENCES
    deadline = time.monotonic() + llm_budget if llm_budget else None
    left = lambda: None if deadline is None else deadline - time.monotonic()  # noqa: E731
    if use_llm:
        try:
            out, raw = await write_drafts(ctx, d, sheet, shp, message, sender, history=session.history, client=client,
                                    only=llm_auds if only_sender else None, budget=left())
            v1 = {a: check(out, a) if a in llm_auds else [] for a in AUDIENCES}
            attempts.append((out, v1))
            if any(v1.values()) and (left() is None or left() > 6):
                from .prompts import build_feedback
                fb = build_feedback([x for a in AUDIENCES for x in v1[a]])
                out2, _ = await write_drafts(ctx, d, sheet, shp, message, sender, history=session.history, previous=raw,
                                       feedback=fb, client=client, only=llm_auds if only_sender else None,
                                       budget=left())
                attempts.append((out2, {a: check(out2, a) if a in llm_auds else [] for a in AUDIENCES}))
        except llm.LLMError as e:
            llm_error = str(e)

    for aud in AUDIENCES:
        if aud == "partner" and not partner_needed:
            continue
        rejected: list[Violation] = []
        chosen: Optional[DraftResult] = None
        if aud not in llm_auds:
            dr = getattr(tmpl, aud)
            results[aud] = DraftResult(audience=aud, message=dr.message, draft=dr, source="template",
                                       violations=check(tmpl, aud),
                                       addressee=d.partner_ask.partner_name if aud == "partner" else None)
            continue
        for n, (out, vs) in enumerate(attempts):
            if not vs[aud]:
                dr = getattr(out, aud)
                chosen = DraftResult(audience=aud, message=dr.message, draft=dr,
                                     source="llm" if n == 0 else "llm_retry", rejected_violations=rejected)
                break
            rejected.extend(vs[aud])
        if chosen is None:
            dr = getattr(tmpl, aud)
            chosen = DraftResult(audience=aud, message=dr.message, draft=dr,
                                 source="template_fallback" if use_llm else "template",
                                 violations=check(tmpl, aud), rejected_violations=rejected)
        if aud == "partner":
            chosen.addressee = d.partner_ask.partner_name
        results[aud] = chosen

    # A future fixture or rule can also invalidate a template. Fail closed per audience.
    for aud, result in results.items():
        if result.violations:
            safe = _fixed(aud, "I can't provide a verified shipment update right now.")
            safe.rejected_violations = result.rejected_violations + result.violations
            safe.addressee = result.addressee
            results[aud] = safe

    reply = results[sender]
    return finish(AgentResponse(
        sender=sender, message=message, route=r.kind, shipment_id=r.shipment_id, reply=reply.message,
        reply_source=reply.source, drafts=results, diagnosis=d, facts=sheet,
        mode_used="llm" if use_llm else "template", llm_error=llm_error,
        injection_suspected=r.context.injection_suspected))
