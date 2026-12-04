"""Data models shared by the diagnosis engine, the agent and the evals."""
from __future__ import annotations

from datetime import date, datetime
from typing import Any, Literal, Optional

from pydantic import BaseModel, Field

# Canonical milestones in journey order. CARRIER_SCAN may repeat.
MILESTONES = [
    "BOOKED",
    "PICKED_UP",
    "EXPORT_FILED",
    "EXPORT_CLEARED",
    "FLIGHT_DEPARTED",
    "FLIGHT_ARRIVED",
    "IMPORT_CLEARED",
    "HANDED_TO_CARRIER",
    "CARRIER_SCAN",
    "OUT_FOR_DELIVERY",
    "DELIVERED",
]
MILESTONE_INDEX = {m: i for i, m in enumerate(MILESTONES)}

EXCEPTIONS = {"EXPORT_HOLD", "CONNECTION_MISSED", "FLIGHT_REBOOKED", "IMPORT_HOLD", "DELIVERY_EXCEPTION"}
INFO_EVENTS = {"RECEIVED_AT_HUB", "TRANSIT_ARRIVED", "IMPORT_ENTRY_FILED"}

Status = Literal[
    "ON_TRACK", "DELAYED", "STUCK", "HOLD", "EXCEPTION",
    "DELIVERED", "DELIVERED_LATE", "UNCERTAIN", "DATA_STALE",
]
Audience = Literal["consumer", "seller", "partner"]
Visibility = Literal["all", "internal"]


class Seller(BaseModel):
    name: str
    contact: str
    city: str


class Consumer(BaseModel):
    first_name: str
    last_name: str
    city: str
    state: str
    phone: str
    email: str


class LastMile(BaseModel):
    carrier: str
    source: str
    tracking_number: str


class Shipment(BaseModel):
    shipment_id: str
    scenario: str
    seller: Seller
    consumer: Consumer
    product: str
    declared_value_usd: float
    incoterm: str
    booked_at: str
    promised_delivery_date: date
    destination_tz: str
    origin: str
    destination: str
    export_gateway: str
    last_mile: LastMile
    partners: dict[str, str]


class RawEvent(BaseModel):
    event_id: str
    shipment_id: str
    source: str
    raw_code: str
    event_time: str
    received_at: str
    location: Optional[str] = None
    details: dict[str, Any] = Field(default_factory=dict)


class NormEvent(BaseModel):
    """A raw event mapped to the canonical vocabulary, with times in UTC."""
    event_id: str
    shipment_id: str
    source: str
    role: str
    raw_code: str
    type: str
    reason: Optional[str] = None
    time: datetime            # timezone-aware, UTC
    local_offset: str         # e.g. "+05:30", the offset the partner reported in
    received_at: datetime
    location: Optional[str] = None
    details: dict[str, Any] = Field(default_factory=dict)
    tz_assumed: bool = False


class TimelineEntry(BaseModel):
    type: str
    raw_code: Optional[str] = None
    reason: Optional[str] = None
    time: Optional[datetime] = None     # UTC; None when inferred
    local_offset: Optional[str] = None
    location: Optional[str] = None
    source: Optional[str] = None
    role: Optional[str] = None
    details: dict[str, Any] = Field(default_factory=dict)
    evidence: list[str] = Field(default_factory=list)   # raw event ids
    inferred: bool = False
    superseded: bool = False
    note: Optional[str] = None


class DataFlag(BaseModel):
    code: str
    severity: Literal["info", "warning", "critical"]
    message: str
    evidence: list[str] = Field(default_factory=list)


class Bottleneck(BaseModel):
    stage: str
    stage_label: str
    holder_role: str
    holder_name: str
    since: Optional[datetime] = None
    hours_waiting: Optional[float] = None
    max_hours: Optional[float] = None
    overdue_hours: Optional[float] = None
    reason: str
    action_owner: str
    evidence: list[str] = Field(default_factory=list)
    rule_id: Optional[str] = None


class Promise(BaseModel):
    promised_date: date
    state: Literal["ON_TIME", "AT_RISK", "BREACHED", "MET", "MISSED", "UNKNOWN"]
    delivered_date: Optional[date] = None


class Unknown(BaseModel):
    id: str
    text: str                 # phrased to follow "We don't yet know ..."
    must_disclose: bool
    visibility: Visibility = "all"


class PartnerAsk(BaseModel):
    partner_role: str
    partner_name: str
    ask: str
    evidence: list[str] = Field(default_factory=list)


class Diagnosis(BaseModel):
    shipment_id: str
    as_of: datetime
    status: Status
    status_label: str
    stage: str
    stage_label: str
    holder_role: str
    holder_name: str
    anchor: Optional[TimelineEntry] = None       # entry that started the stage clock
    last_event: Optional[TimelineEntry] = None   # latest real event on the timeline
    hours_at_stage: Optional[float] = None
    rule_id: Optional[str] = None
    expected_hours: Optional[float] = None
    max_hours: Optional[float] = None
    next_step: Optional[str] = None
    next_due_by: Optional[datetime] = None
    active_issue: Optional[TimelineEntry] = None  # active hold / exception event
    hold_rule_id: Optional[str] = None
    bottleneck: Optional[Bottleneck] = None
    action_owner: str = "none"
    seller_action: Optional[str] = None
    consumer_action: Optional[str] = None
    partner_ask: Optional[PartnerAsk] = None
    promise: Promise
    holder_feed_source: Optional[str] = None
    holder_feed_synced_at: Optional[datetime] = None
    flags: list[DataFlag] = Field(default_factory=list)
    unknowns: list[Unknown] = Field(default_factory=list)
    timeline: list[TimelineEntry] = Field(default_factory=list)

    def flag_codes(self) -> set[str]:
        return {f.code for f in self.flags}


class Fact(BaseModel):
    id: str                   # F1, F2 ...
    key: str                  # what kind of fact (status, promise, timeline, ...)
    text: str
    visibility: Visibility = "all"
    evidence: list[str] = Field(default_factory=list)  # event ids or "shipment:<id>"
    rule_id: Optional[str] = None


class FactSheet(BaseModel):
    shipment_id: str
    as_of_text: str
    facts: list[Fact]
    unknowns: list[Unknown]

    def by_key(self, key: str) -> Optional[Fact]:
        return next((f for f in self.facts if f.key == key), None)

    def all_by_key(self, key: str) -> list[Fact]:
        return [f for f in self.facts if f.key == key]

    def get(self, fid: str):
        for f in self.facts:
            if f.id == fid:
                return f
        for u in self.unknowns:
            if u.id == fid:
                return u
        return None


# ---------------------------------------------------------------- agent output
class Sentence(BaseModel):
    text: str
    fact_ids: list[str] = Field(default_factory=list,
                                description="IDs of facts (F#) and unknowns (U#) this sentence relies on. Empty only for greetings/closings.")


class Draft(BaseModel):
    sentences: list[Sentence] = Field(default_factory=list)

    @property
    def message(self) -> str:
        return " ".join(s.text.strip() for s in self.sentences if s.text.strip())


class AgentDrafts(BaseModel):
    consumer: Draft
    seller: Draft
    partner: Draft
