"""Root agent (Ops agent): watches every shipment, decides who must hear about each problem,
delegates the writing to the Messaging agent, checks the drafts, and queues them for approval.

    ROOT: Ops agent
      1. WATCH     tools: list_shipments, diagnose, fact_sheet
      2. DECIDE    the playbook below (code: auditable, identical every run)
      3. DELEGATE  sub-agent: Messaging agent writes each draft (LLM or verified template)
      4. VERIFY    tool: check_draft (guardrails), with retry and template fallback inside the sub-agent
      5. QUEUE     tool: queue_action -> Control Tower inbox; approval records a local outbox decision

Every step is recorded in a trace, so the Control Tower can show what the agent did and why.

Playbook (who must hear about a problem)
  Partner follow-up   whoever holds a stuck / held / unconfirmed parcel (customs broker, airline,
                      carrier, pickup partner, or the Xindus team that has it)
  Seller action       the seller must do something (pay duty, send documents, have the parcel ready)
  Seller update       no action needed, but the promised date has passed or the case is escalated
  Customer update     the delay is confirmed and the promised date is at risk or passed, or the
                      customer must act (fix the address). HELD when our data is stale or
                      contradictory: telling the customer before the partner confirms could be wrong.
  Escalation          promised date passed, contradictory data, or at least twice the normal limit
  Data request        on track, but a partner never sent some records
"""
from __future__ import annotations

import asyncio
import threading
from datetime import datetime, timezone
from typing import Literal, Optional

from pydantic import BaseModel, Field

from .agent import llm
from .agent.guardrails import Violation
from .diagnose import diagnose
from .facts import build_facts
from .loader import Dataset, load
from .models import Diagnosis, Draft, FactSheet, Shipment
from .timefmt import fmt_duration, fmt_limit, fmt_local

Priority = Literal["critical", "high", "medium", "low"]
PRIORITY_RANK = {"critical": 0, "high": 1, "medium": 2, "low": 3}
TYPE_LABEL = {
    "partner_followup": "Partner follow-up", "seller_action": "Seller action needed", "seller_update": "Seller update",
    "customer_update": "Customer update", "escalation": "Escalation", "data_request": "Data request",
}
PROBLEM_STATUSES = {"STUCK", "HOLD", "EXCEPTION", "DELAYED", "UNCERTAIN", "DATA_STALE"}


class Recipient(BaseModel):
    kind: Literal["partner", "seller", "customer", "internal"]
    name: str
    role: str
    channel: str
    address: str


class Action(BaseModel):
    id: str
    shipment_id: str
    type: str
    type_label: str
    priority: Priority
    title: str
    why: str
    evidence: list[str] = Field(default_factory=list)
    rule_id: Optional[str] = None
    recipient: Recipient
    draft: Draft
    message: str
    source: Literal["template", "llm", "llm_retry", "edited"] = "template"
    writer_notes: list[str] = Field(default_factory=list)
    violations: list[Violation] = Field(default_factory=list)
    status: Literal["pending", "held", "approved", "resolved", "dismissed"] = "pending"
    held_reason: Optional[str] = None
    created_at: str
    updated_at: str
    history: list[str] = Field(default_factory=list)


class TraceStep(BaseModel):
    kind: Literal["start", "tool", "decision", "subagent", "check", "queue", "skip", "done"]
    shipment_id: Optional[str] = None
    text: str


class RunReport(BaseModel):
    run_at: str
    data_as_of: str
    writer: str
    scanned: int = 0
    problems: int = 0
    new_actions: int = 0
    already_raised: int = 0
    held: int = 0
    checked: int = 0
    passed_checks: int = 0
    by_type: dict[str, int] = Field(default_factory=dict)
    summary: list[str] = Field(default_factory=list)


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _cap(s: str) -> str:
    return s[:1].upper() + s[1:] if s else s


# ---------------------------------------------------------------- tools (plain code the root agent calls)
def tool_list_shipments(ds: Dataset) -> list[str]:
    return list(ds.shipments)


def tool_diagnose(sid: str, ds: Dataset) -> Diagnosis:
    return diagnose(sid, ds)


def tool_fact_sheet(d: Diagnosis, ds: Dataset) -> FactSheet:
    return build_facts(d, ds)


def tool_contact(name: str, ds: Dataset) -> Recipient:
    c = (ds.contacts or {}).get("partners", {}).get(name, {})
    return Recipient(kind="internal" if c.get("type") == "Xindus team" else "partner", name=name,
                     role=c.get("type", "Partner"), channel=c.get("channel", "Email"),
                     address=c.get("address", "ops@partner.example"))


# ---------------------------------------------------------------- DECIDE: the playbook
def plan(d: Diagnosis, sheet: FactSheet, shp: Shipment, ds: Dataset) -> list[dict]:
    """Which actions does this shipment need? Returns specs without drafts (the Messaging agent writes those)."""
    flags = d.flag_codes()
    if d.status in ("DELIVERED", "DELIVERED_LATE"):
        return []
    missing_only = d.status == "ON_TRACK" and "MISSING_EVENT" in flags
    if d.status not in PROBLEM_STATUSES and not missing_only and d.promise.state not in ("AT_RISK", "BREACHED"):
        return []

    contacts = ds.contacts or {}
    b = d.bottleneck
    sid = shp.shipment_id
    overdue_2x = bool(b and b.overdue_hours and b.max_hours and b.overdue_hours >= b.max_hours)
    breached = d.promise.state == "BREACHED"
    escalate = breached or d.status == "UNCERTAIN" or overdue_2x
    base = ("critical" if escalate else "high" if d.status in ("STUCK", "HOLD", "EXCEPTION", "DATA_STALE")
            else "medium" if d.status in ("DELAYED", "UNCERTAIN") or d.promise.state == "AT_RISK" else "low")
    reason = _cap(b.reason) if b else d.status_label
    waiting = (f" for {fmt_duration(b.hours_waiting)}" + (f" (limit {fmt_limit(b.max_hours)})" if b.max_hours else "")
               if b and b.hours_waiting is not None else "")
    ev = list(b.evidence) if b else (list(d.anchor.evidence) if d.anchor else [])
    rule = b.rule_id if b else d.rule_id

    from .views import _slug
    seller_c = contacts.get("seller", {})
    seller_rcpt = Recipient(kind="seller", name=shp.seller.name, role=f"Seller · {shp.seller.contact}",
                            channel=seller_c.get("channel", "Email"),
                            address=seller_c.get("address", "{slug}@sellers.example").format(slug=_slug(shp.seller.name)))
    phone = shp.consumer.phone
    cust_rcpt = Recipient(kind="customer", name=f"{shp.consumer.first_name} {shp.consumer.last_name}",
                          role=f"Shopper · {shp.consumer.city}, {shp.consumer.state}",
                          channel=contacts.get("customer", {}).get("channel", "WhatsApp"),
                          address=f"{phone[:3]} ••• •••{phone[-4:]}")
    specs: list[dict] = []

    if d.partner_ask:
        name = d.partner_ask.partner_name
        specs.append(dict(type="partner_followup", priority=base, recipient=tool_contact(name, ds),
                          title=f"{sid} · {reason}",
                          why=f"{d.status_label}: {d.stage_label.replace('the delivery carrier', shp.last_mile.carrier)}"
                              f"{waiting}. {name} has the parcel, so they are asked to act."))
    if d.seller_action:
        specs.append(dict(type="seller_action", priority="critical" if base == "critical" else "high",
                          recipient=seller_rcpt, title=f"{sid} · Action needed: {_cap(d.seller_action)}",
                          why="The parcel cannot move until the seller acts."))
    elif breached or escalate:
        specs.append(dict(type="seller_update", priority="medium", recipient=seller_rcpt,
                          title=f"{sid} · Delivery update for your customer",
                          why=("The promised date has passed" if breached else "The case is escalated")
                              + ", so the seller should hear it from us before their customer complains."))
    confirmed = d.status in ("STUCK", "HOLD", "DELAYED", "EXCEPTION")
    if confirmed and (d.promise.state in ("AT_RISK", "BREACHED") or d.status == "EXCEPTION"):
        specs.append(dict(
            type="customer_update", priority="high" if d.status == "EXCEPTION" or breached else "medium",
            recipient=cust_rcpt,
            title=(f"{sid} · Ask the customer to fix the delivery address" if d.status == "EXCEPTION"
                   else f"{sid} · Tell the customer about the delay"),
            why=("Delivery failed and only the customer can fix it." if d.status == "EXCEPTION"
                 else "The promised date is affected; telling the customer first prevents a 'where is my order?' message.")))
    elif d.status in ("DATA_STALE", "UNCERTAIN") and d.promise.state != "ON_TIME":
        who = d.partner_ask.partner_name if d.partner_ask else "the partner"
        specs.append(dict(type="customer_update", priority="medium", recipient=cust_rcpt,
                          title=f"{sid} · Customer update (held)", why="Our data for this parcel is uncertain.",
                          held_reason=f"Held until {who} confirms. Telling the customer now could be wrong."))
    if escalate:
        e = contacts.get("escalation", {})
        why = ("The promised date has passed" if breached else "The tracking data contradicts itself"
               if d.status == "UNCERTAIN" else f"It is {fmt_duration(b.overdue_hours)} past the "
               f"{fmt_limit(b.max_hours)} limit, at least twice the normal time")
        specs.append(dict(type="escalation", priority="critical",
                          recipient=Recipient(kind="internal", name=e.get("name", "Xindus ops lead"),
                                              role=e.get("type", "Xindus team"), channel=e.get("channel", "Ops ticket"),
                                              address=e.get("address", "#ops-escalations")),
                          title=f"{sid} · Escalate: {reason}", why=why + "."))
    if missing_only and sheet.by_key("data_note"):
        specs.append(dict(type="data_request", priority="low",
                          recipient=tool_contact(shp.partners.get("airline", "the airline"), ds),
                          title=f"{sid} · Missing flight records",
                          why="The parcel is on track, but the airline never sent its flight records."))
    for s in specs:
        s.setdefault("evidence", ev)
        s.setdefault("rule_id", rule)
    return specs


# ---------------------------------------------------------------- the root agent
class OpsAgent:
    name = "Ops agent"

    def __init__(self):
        self.actions: dict[str, Action] = {}
        self.trace: list[TraceStep] = []
        self.report: Optional[RunReport] = None
        self.running = False
        self._lock = threading.RLock()

    # -- run control
    def start(self, ds: Optional[Dataset] = None, use_llm: bool = False, llm_limit: int = 4) -> bool:
        with self._lock:
            if self.running:
                return False
            self.running, self.trace = True, []
        threading.Thread(target=self.run, kwargs=dict(ds=ds, use_llm=use_llm, llm_limit=llm_limit), daemon=True).start()
        return True

    def _t(self, kind: str, text: str, sid: Optional[str] = None) -> None:
        with self._lock:
            self.trace.append(TraceStep(kind=kind, text=text, shipment_id=sid))

    def run(self, ds: Optional[Dataset] = None, use_llm: bool = False, llm_limit: int = 4) -> RunReport:
        """WATCH -> DECIDE -> DELEGATE -> VERIFY -> QUEUE for every shipment."""
        from .workflows import scan
        from .storage import inbox
        ds = ds or load()
        with self._lock:
            self.running, self.trace = True, []
        try:
            self._t("start", "Starting the ADK Ops workflow.")
            outcome = asyncio.run(scan(ds=ds, use_llm=use_llm, llm_limit=llm_limit))
            actions = [Action.model_validate(r) for r in inbox()]
            rep = RunReport(run_at=_now(), data_as_of=fmt_local(ds.as_of, "-05:00"),
                            writer=llm.name() if use_llm and llm.available() else "verified templates",
                            scanned=outcome["scanned"], problems=outcome["need_attention"],
                            new_actions=outcome["created"], already_raised=outcome["existing"],
                            by_type=outcome["by_type"], held=sum(a.status == "held" for a in actions),
                            checked=outcome["created"], passed_checks=outcome["passed_checks"])
            rep.summary = [f"Scanned {rep.scanned} shipments and queued {rep.new_actions} new notices."]
            self._t("done", rep.summary[0])
            with self._lock:
                self.actions = {a.id: a for a in actions}
                self.report = rep
            return rep
        finally:
            with self._lock:
                self.running = False

    # -- inbox
    def status(self, since: int = 0) -> dict:
        with self._lock:
            return {"running": self.running, "trace": [t.model_dump() for t in self.trace[since:]],
                    "trace_len": len(self.trace), "report": self.report.model_dump() if self.report else None}

    def inbox(self) -> dict:
        from . import storage
        actions = storage.inbox()
        counts = {state: sum(a["status"] == state for a in actions)
                  for state in ("pending", "held", "approved", "dismissed", "resolved")}
        return {"report": self.report.model_dump() if self.report else None, "running": self.running,
                "counts": counts, "actions": actions, "llm_available": llm.available(), "llm_name": llm.name()}

    def decide(self, aid: str, decision: str) -> Action:
        from . import storage
        storage.decide(aid, decision)
        item = next(a for a in storage.inbox() if a["id"] == aid)
        return Action.model_validate(item)

    def reset(self) -> None:
        with self._lock:
            if not self.running:
                self.actions, self.trace, self.report = {}, [], None


AGENT = OpsAgent()
