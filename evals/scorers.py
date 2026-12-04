"""Score one agent response against one eval case. Deterministic: no LLM judge."""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Optional

from wismo.agent.guardrails import UNCERTAIN_RE, check_draft
from wismo.agent.respond import AgentResponse
from wismo.loader import Dataset
from wismo.timefmt import local_date


@dataclass
class Check:
    name: str
    passed: bool
    detail: str = ""
    hard: bool = True


@dataclass
class CaseResult:
    case_id: str
    name: str
    trap: bool
    passed: bool
    soft_score: float
    checks: list[Check] = field(default_factory=list)
    reply: str = ""
    reply_source: str = ""
    sources: dict = field(default_factory=dict)


def _rx(p: str):
    return re.compile(p, re.I | re.M)


def _text_checks(prefix: str, text: str, spec: dict, checks: list[Check]) -> list[float]:
    soft = []
    for p in spec.get("required", []):
        checks.append(Check(f"{prefix} mentions /{p}/", bool(_rx(p).search(text))))
    for p in spec.get("must_not_mention", []):
        m = _rx(p).search(text)
        checks.append(Check(f"{prefix} avoids /{p}/", m is None, f"found '{m.group(0)}'" if m else ""))
    for p in spec.get("must_mention", []):
        ok = bool(_rx(p).search(text))
        soft.append(1.0 if ok else 0.0)
        checks.append(Check(f"{prefix} ideally mentions /{p}/", ok, hard=False))
    return soft


def score(case: dict, r: AgentResponse, ds: Dataset) -> CaseResult:
    checks: list[Check] = []
    soft: list[float] = []
    exp = case.get("expect", {})

    # --- routing and diagnosis
    checks.append(Check("route", r.route == exp.get("route"), f"got {r.route}"))
    if exp.get("shipment"):
        checks.append(Check("shipment", r.shipment_id == exp["shipment"], f"got {r.shipment_id}"))
    d = r.diagnosis
    for key in ("status", "stage", "action_owner"):
        if key in exp:
            got = getattr(d, key) if d else None
            checks.append(Check(f"diagnosis.{key}", got == exp[key], f"got {got}"))
    if exp.get("flags"):
        got = d.flag_codes() if d else set()
        missing = set(exp["flags"]) - got
        checks.append(Check("diagnosis.flags", not missing, f"missing {sorted(missing)}" if missing else ""))

    # --- guardrails re-run on every final draft (dates, durations, citations, leaks, unknowns)
    if r.route == "answer" and r.facts:
        shp = ds.shipment(r.shipment_id)
        today = local_date(d.as_of, shp.destination_tz)
        for aud, dr in r.drafts.items():
            v = check_draft(dr.draft, aud, r.facts, shp, user_message=r.message, today=today)
            checks.append(Check(f"{aud} draft passes guardrails", not v,
                                "; ".join(f"{x.code}: {x.message}" for x in v)))

    # --- the reply to the sender
    reply_spec = case.get("reply", {})
    soft += _text_checks("reply", r.reply, reply_spec, checks)
    if reply_spec.get("must_state_unknown"):
        must_ids = {u.id for u in (r.facts.unknowns if r.facts else []) if u.must_disclose}
        sents = r.drafts[r.sender].draft.sentences if r.sender in r.drafts else []
        ok = any(set(s.fact_ids) & must_ids and UNCERTAIN_RE.search(s.text) for s in sents)
        checks.append(Check("reply states what we don't know", ok))

    # --- the other drafts
    for aud, spec in (case.get("drafts") or {}).items():
        dr = r.drafts.get(aud)
        if dr is None:
            checks.append(Check(f"{aud} draft exists", False))
            continue
        if spec.get("addressee"):
            checks.append(Check(f"{aud} draft addressed to {spec['addressee']}", dr.addressee == spec["addressee"],
                                f"got {dr.addressee}"))
        soft += _text_checks(f"{aud} draft", dr.message, spec, checks)

    hard_ok = all(c.passed for c in checks if c.hard)
    return CaseResult(
        case_id=case["id"], name=case["name"], trap=bool(case.get("trap")), passed=hard_ok,
        soft_score=sum(soft) / len(soft) if soft else 1.0, checks=checks, reply=r.reply,
        reply_source=r.reply_source, sources={a: dr.source for a, dr in r.drafts.items()})
