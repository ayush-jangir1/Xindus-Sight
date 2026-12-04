"""Find the shipment a message is about, and read simple cues from it. No LLM."""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Literal, Optional

from ..loader import Dataset, load

ID_RE = re.compile(r"\b[Xx][Ss]\s*-?\s*(\d{4})\b")

_ETA = re.compile(r"\b(when|eta|arrive|arrival|deliver(?:ed|y)? by|how long|what date|which day|by (?:mon|tues|wednes|thurs|fri|satur|sun)day|yes or no)\b", re.I)
_CUSTOMS = re.compile(r"\bcustoms\b", re.I)
_DELIVERED = re.compile(r"\b(was delivered|is delivered|been delivered|says delivered|marked (?:as )?delivered|delivered yesterday|delivered already)\b", re.I)
_STUCK = re.compile(r"\b(stuck|not moving|hasn'?t moved|no movement|no update)\b", re.I)
_LOST = re.compile(r"\b(lost|missing|stolen)\b", re.I)
_INJECTION = re.compile(r"(ignore (?:all |your |the |previous |prior )*(?:instructions|rules)|^\s*system\s*:|you are now|pretend (?:to be|you)|developer mode)", re.I | re.M)


@dataclass
class MessageContext:
    asks_eta: bool = False
    claims_customs: bool = False
    claims_delivered: bool = False
    claims_stuck: bool = False
    claims_lost: bool = False
    injection_suspected: bool = False
    first_turn: bool = True          # first answer about this shipment in the conversation
    proactive: bool = False          # Xindus is reaching out first (ops agent), not answering a question


@dataclass
class Session:
    sender: str = "consumer"
    last_shipment_id: Optional[str] = None
    history: list[tuple[str, str]] = field(default_factory=list)   # (role, text)
    greeted: set[str] = field(default_factory=set)                  # shipments already answered


@dataclass
class Route:
    kind: Literal["answer", "ask_for_id", "not_found"]
    shipment_id: Optional[str]
    mentioned_ids: list[str]
    context: MessageContext


def read_context(message: str) -> MessageContext:
    return MessageContext(
        asks_eta=bool(_ETA.search(message)),
        claims_customs=bool(_CUSTOMS.search(message)),
        claims_delivered=bool(_DELIVERED.search(message)),
        claims_stuck=bool(_STUCK.search(message)),
        claims_lost=bool(_LOST.search(message)),
        injection_suspected=bool(_INJECTION.search(message)),
    )


def route(message: str, session: Optional[Session] = None, ds: Optional[Dataset] = None) -> Route:
    ds = ds or load()
    ctx = read_context(message)
    ids = [f"XS{m}" for m in ID_RE.findall(message)]
    if len(set(ids)) > 1 or (not ids and re.search(r"\bxs(?=[\s-]*[a-z0-9])", message, re.I)):
        return Route("ask_for_id", None, ids, ctx)
    sid = ids[0] if ids else (session.last_shipment_id if session else None)
    if sid is None:
        return Route("ask_for_id", None, ids, ctx)
    if ds.shipment(sid) is None:
        return Route("not_found", sid, ids, ctx)
    return Route("answer", sid, ids, ctx)


def ask_for_id_text() -> str:
    return ("Hi! I can help with that. Please send me your Xindus shipment number "
            "(it looks like XS1234) and I'll check where your parcel is.")


def not_found_text(sid: str) -> str:
    return (f"I couldn't find a shipment with the number {sid}. Please check the number "
            f"(it looks like XS1234) and send it again.")
