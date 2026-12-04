"""Formatting helpers for dates, times and durations.

Facts use one fixed style ("29 Nov 2026", "5 days", "72 hours") so the
guardrails can parse every date and duration back out of them.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Optional

OFFSET_LABELS = {
    "+05:30": "IST",
    "+04:00": "GST",
    "+01:00": "CET",
    "+00:00": "UTC",
    "-05:00": "ET",
    "-06:00": "CT",
    "-07:00": "MT",
    "-08:00": "PT",
}


def parse_offset(off: str) -> timezone:
    sign = -1 if off.startswith("-") else 1
    h, m = off[1:].split(":")
    return timezone(sign * timedelta(hours=int(h), minutes=int(m)))


def offset_of(dt: datetime) -> str:
    total = int(dt.utcoffset().total_seconds() // 60)
    sign = "-" if total < 0 else "+"
    total = abs(total)
    return f"{sign}{total // 60:02d}:{total % 60:02d}"


def to_local(dt: datetime, offset: Optional[str]) -> datetime:
    return dt.astimezone(parse_offset(offset or "+00:00"))


def fmt_date(d) -> str:
    """29 Nov 2026"""
    return f"{d.day} {d.strftime('%b')} {d.year}"


def fmt_local(dt: datetime, offset: Optional[str]) -> str:
    """29 Nov 2026 at 12:00 IST"""
    loc = to_local(dt, offset)
    label = OFFSET_LABELS.get(offset or "+00:00", f"UTC{offset}")
    return f"{fmt_date(loc)} at {loc.strftime('%H:%M')} {label}"


def local_date(dt: datetime, offset: Optional[str]):
    return to_local(dt, offset).date()


def fmt_duration(hours: float) -> str:
    """Under 48 hours -> 'N hours'; otherwise whole days, rounded to the nearest day."""
    hours = max(0.0, hours)
    if hours < 48:
        h = int(round(hours))
        return f"{h} hour" if h == 1 else f"{h} hours"
    d = int(round(hours / 24))
    return f"{d} days"


def fmt_limit(hours: float) -> str:
    """Rule limits: 24 -> '24 hours', 48 -> '2 days', 72 -> '3 days'."""
    if hours >= 48 and hours % 24 == 0:
        return f"{int(hours // 24)} days"
    return f"{int(hours)} hours"
