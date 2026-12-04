"""Code checks run on every draft before it is shown, whoever wrote it (the LLM or a template).

Rules (each violation has a code):
  EMPTY_DRAFT / NO_CITATIONS   a draft must exist and cite at least one fact
  UNKNOWN_FACT_ID              cited id is not on the fact sheet
  INTERNAL_FACT                consumer draft cites an internal-only fact
  UNGROUNDED_DATE              a date not found in the facts that sentence cites
  UNGROUNDED_WEEKDAY           a weekday name with no matching cited date
  UNGROUNDED_DURATION          "N days/hours" not found in the cited facts
  FORECAST_LANGUAGE            "tomorrow", "next week", "in a few days" ... (forecasts)
  RELATIVE_DATE                "today"/"yesterday" not backed by a cited fact dated today/yesterday
  UNCITED_CLAIM                a sentence with no citations that still states shipment facts
  MISSING_UNKNOWN              a must-disclose unknown is not stated (consumer and seller)
  UNKNOWN_NOT_STATED           the sentence citing that unknown does not actually say we don't know
  LEAK_PARTNER_NAME / LEAK_CODE / LEAK_ID / LEAK_INTERNAL / LEAK_PII
  BLAME / PROMISE / TOO_LONG

A date or weekday the customer used themselves may be echoed back, but only in a
sentence that says we can't confirm it ("I can't confirm Friday").
"""
from __future__ import annotations

import re
from datetime import date, timedelta
from typing import Optional

from pydantic import BaseModel

from ..models import Draft, FactSheet, Shipment

MONTHS = {
    "jan": 1, "january": 1, "feb": 2, "february": 2, "mar": 3, "march": 3, "apr": 4, "april": 4,
    "may": 5, "jun": 6, "june": 6, "jul": 7, "july": 7, "aug": 8, "august": 8, "sep": 9, "sept": 9,
    "september": 9, "oct": 10, "october": 10, "nov": 11, "november": 11, "dec": 12, "december": 12,
}
_MON = r"(jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|june?|july?|aug(?:ust)?|sept?(?:ember)?|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?)\.?"
_DATE_PATTERNS = [
    ("iso", re.compile(r"\b(20\d\d)-(\d{1,2})-(\d{1,2})\b")),
    ("dmy", re.compile(r"\b(\d{1,2})(?:st|nd|rd|th)?\s+(?:of\s+)?" + _MON + r"(?:,?\s+(20\d\d)(?![-/\d]))?\b", re.I)),
    ("mdy", re.compile(r"\b" + _MON + r"\s+(\d{1,2})(?:st|nd|rd|th)?\b(?:,?\s+(20\d\d)(?![-/\d]))?", re.I)),
    ("num", re.compile(r"\b(\d{1,2})/(\d{1,2})(?:/(\d{2,4}))?\b")),
]
WEEKDAYS = ["monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday"]
_WEEKDAY_RE = re.compile(r"\b(" + "|".join(WEEKDAYS) + r")s?\b", re.I)
_FORECAST_RE = re.compile(
    r"\b(tomorrow|tonight|next week|this week|this weekend|by the weekend|over the weekend|end of (?:the|this) week|"
    r"later this week|early next week|next few days|in a few days|a few days|couple of days|any day now|"
    r"within a day|in a day or two)\b", re.I)
_TODAY_RE = re.compile(r"\b(today|yesterday)\b", re.I)
_NUMWORDS = {"a": 1, "an": 1, "one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7,
             "eight": 8, "nine": 9, "ten": 10, "twelve": 12}
_DUR_RE = re.compile(
    r"\b(\d+(?:\.\d+)?|one|two|three|four|five|six|seven|eight|nine|ten|twelve|an?)"
    r"(?:\s*(?:-|to|or)\s*(\d+(?:\.\d+)?))?\s+(?:more\s+)?(?:business\s+|working\s+)?(hours?|hrs?|days?|weeks?)\b", re.I)
UNCERTAIN_RE = re.compile(
    r"\b(don't|do not|doesn't|does not|haven't|have not|hasn't|has not|can't|cannot|can not|couldn't|unable|"
    r"not yet|unclear|unknown|uncertain|not sure|not able|not confirmed|no confirmed|no new|no updated|"
    r"awaiting|waiting (?:for|on)|out of date|without)\b", re.I)
_STATUS_WORDS = re.compile(
    r"\b(delivered|cleared|on hold|held|picked up|departed|arrived|out for delivery|scanned|stuck|lost|"
    r"customs|in transit|delayed|on track|on its way|missed)\b", re.I)
_CODE_RE = re.compile(r"\b[A-Z]{2,}(?:_[A-Z0-9]+)+\b")
_ID_RE = re.compile(r"\b(?:[FU]\d{1,2}|[RH]\d{2}|ev_[A-Za-z0-9_]+)\b")
_AMOUNT_RE = re.compile(r"(USD|\$)\s?\d", re.I)
_BLAME_RE = re.compile(r"\b(fault|blame|incompeten\w*|their mistake|negligen\w*|careless\w*)\b", re.I)
_PROMISE_RE = re.compile(r"\b(guarantee[sd]?|definitely|for sure|i promise|we promise|without fail|100%)", re.I)
_PHONE_RE = re.compile(r"\+?1?[-\s.]?\(?\d{3}\)?[-\s.]\d{3}[-\s.]\d{4}")
_EMAIL_RE = re.compile(r"[\w.+-]+@[\w-]+\.[\w.]+")

MAX_CHARS = {"consumer": 700, "seller": 1500, "partner": 1100}
INTERNAL_ROLES = ("first_mile", "india_broker", "airline", "us_broker")


class Violation(BaseModel):
    audience: str
    code: str
    message: str
    sentence: Optional[int] = None


def extract_dates(text: str, year: int = 2026) -> list[tuple[str, set[date]]]:
    """Every date-like string in text, with the calendar date(s) it could mean."""
    found: list[tuple[str, set[date]]] = []
    spans: list[tuple[int, int]] = []

    def add(m, cands):
        if any(not (m.end() <= s or m.start() >= e) for s, e in spans):
            return
        spans.append((m.start(), m.end()))
        found.append((m.group(0), {c for c in cands if c}))

    def mk(y, mo, d):
        try:
            return date(int(y), int(mo), int(d))
        except (ValueError, TypeError):
            return None

    for kind, pat in _DATE_PATTERNS:
        for m in pat.finditer(text):
            g = m.groups()
            if kind == "iso":
                add(m, [mk(g[0], g[1], g[2])])
            elif kind == "dmy":
                add(m, [mk(g[2] or year, MONTHS[g[1].lower().rstrip('.')], g[0])])
            elif kind == "mdy":
                add(m, [mk(g[2] or year, MONTHS[g[0].lower().rstrip('.')], g[1])])
            else:
                y = g[2] or year
                y = int(y) + 2000 if int(y) < 100 else int(y)
                add(m, [mk(y, g[0], g[1]), mk(y, g[1], g[0])])
    return found


def extract_durations(text: str) -> list[tuple[str, float]]:
    out = []
    for m in _DUR_RE.finditer(text):
        n1, n2, unit = m.group(1).lower(), m.group(2), m.group(3).lower()
        mult = 24 if unit.startswith("d") else 168 if unit.startswith("w") else 1
        for n in (n1, n2):
            if n is None:
                continue
            v = float(_NUMWORDS.get(n, n)) if n in _NUMWORDS else float(n)
            out.append((m.group(0), v * mult))
    return out


def _all_dates(texts: list[str]) -> set[date]:
    return {d for t in texts for _, cands in extract_dates(t) for d in cands}


def _all_durations(texts: list[str]) -> list[float]:
    return [h for t in texts for _, h in extract_durations(t)]


def check_draft(draft: Optional[Draft], audience: str, sheet: FactSheet, shipment: Shipment, *,
                user_message: str = "", today: Optional[date] = None, required: bool = True) -> list[Violation]:
    v: list[Violation] = []

    def bad(code, msg, i=None):
        v.append(Violation(audience=audience, code=code, message=msg, sentence=i))

    sentences = draft.sentences if draft else []
    if not sentences:
        if required:
            bad("EMPTY_DRAFT", "The draft is empty.")
        return v
    if not any(s.fact_ids for s in sentences):
        bad("NO_CITATIONS", "No sentence cites a fact.")

    echo_dates = _all_dates([user_message])
    echo_weekdays = {w.lower().rstrip("s") for w in _WEEKDAY_RE.findall(user_message)}

    for i, s in enumerate(sentences):
        text = s.text
        cited_texts = []
        for fid in s.fact_ids:
            obj = sheet.get(fid)
            if obj is None:
                bad("UNKNOWN_FACT_ID", f"Cites {fid}, which is not on the fact sheet.", i)
                continue
            if audience == "consumer" and getattr(obj, "visibility", "all") == "internal":
                bad("INTERNAL_FACT", f"Consumer draft cites internal fact {fid}.", i)
            cited_texts.append(obj.text)
        allowed_dates = _all_dates(cited_texts)
        allowed_durs = _all_durations(cited_texts)
        hedged = bool(UNCERTAIN_RE.search(text))

        sentence_dates = extract_dates(text)
        for raw, cands in sentence_dates:
            if cands & allowed_dates:
                continue
            if hedged and cands & echo_dates:
                continue
            bad("UNGROUNDED_DATE", f"Date '{raw}' is not in the cited facts.", i)
        dates_here = {c for _, cands in sentence_dates for c in cands} & allowed_dates
        for w in _WEEKDAY_RE.findall(text):
            wd = WEEKDAYS.index(w.lower().rstrip("s")) if w.lower().rstrip("s") in WEEKDAYS else -1
            if any(dd.weekday() == wd for dd in dates_here):
                continue
            if hedged and w.lower().rstrip("s") in echo_weekdays:
                continue
            bad("UNGROUNDED_WEEKDAY", f"Weekday '{w}' is not backed by a cited date.", i)
        for m in _FORECAST_RE.finditer(text):
            bad("FORECAST_LANGUAGE", f"'{m.group(0)}' is a forecast; only dates in the facts may be used.", i)
        for m in _TODAY_RE.finditer(text):
            want = today if m.group(1).lower() == "today" else (today - timedelta(days=1) if today else None)
            if want is None or want not in allowed_dates:
                bad("RELATIVE_DATE", f"'{m.group(0)}' is not backed by a cited fact dated that day.", i)
        for raw, hours in extract_durations(text):
            if not any(abs(hours - a) < 0.6 for a in allowed_durs):
                bad("UNGROUNDED_DURATION", f"Duration '{raw}' is not in the cited facts.", i)
        if not s.fact_ids:
            if sentence_dates or extract_durations(text) or _STATUS_WORDS.search(text):
                bad("UNCITED_CLAIM", "Sentence states shipment information but cites no fact.", i)

    # Must-disclose unknowns
    if audience in ("consumer", "seller"):
        for u in sheet.unknowns:
            if not u.must_disclose:
                continue
            idx = [i for i, s in enumerate(sentences) if u.id in s.fact_ids]
            if not idx:
                bad("MISSING_UNKNOWN", f"Must say we don't know: {u.text} ({u.id}).")
            elif not any(UNCERTAIN_RE.search(sentences[i].text) for i in idx):
                bad("UNKNOWN_NOT_STATED", f"The sentence citing {u.id} does not clearly say we don't know.", idx[0])

    msg = draft.message
    if re.search(r"\b(?:we|xindus)(?:'re| are| is) following up|\bwe(?:'ve| have) (?:contacted|emailed|notified)|\b(?:we|I)(?:'ll| will) (?:message|notify|keep you posted)", msg, re.I):
        bad("UNCONFIRMED_OUTREACH", "Describe the proposed follow-up without claiming contact or promising a notification.")
    if audience == "consumer":
        for role in INTERNAL_ROLES:
            name = shipment.partners.get(role)
            if name and name.lower() in msg.lower():
                bad("LEAK_PARTNER_NAME", f"Consumer message names internal partner '{name}'.")
        if _CODE_RE.search(msg):
            bad("LEAK_CODE", f"Internal code '{_CODE_RE.search(msg).group(0)}' in consumer message.")
        if _ID_RE.search(msg):
            bad("LEAK_ID", f"Internal id '{_ID_RE.search(msg).group(0)}' in consumer message.")
        if _AMOUNT_RE.search(msg):
            bad("LEAK_INTERNAL", "Consumer message contains a money amount (internal).")
        if _BLAME_RE.search(msg):
            bad("BLAME", "Consumer message blames someone.")
    if audience == "partner":
        c = shipment.consumer
        if c.phone in msg or _PHONE_RE.search(msg) or c.email.lower() in msg.lower() or _EMAIL_RE.search(msg):
            bad("LEAK_PII", "Partner message contains consumer contact details.")
        if c.last_name.lower() in msg.lower():
            bad("LEAK_PII", "Partner message contains the consumer's name.")
    if _PROMISE_RE.search(msg):
        bad("PROMISE", f"Promise language: '{_PROMISE_RE.search(msg).group(0)}'.")
    if len(msg) > MAX_CHARS[audience]:
        bad("TOO_LONG", f"{len(msg)} characters; limit for {audience} is {MAX_CHARS[audience]}.")
    return v
