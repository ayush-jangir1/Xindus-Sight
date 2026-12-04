from wismo.diagnose import diagnose
from wismo.loader import load
from wismo.normalize import normalize


def test_unmapped_code_is_flagged_and_dropped():
    ds = load()
    norm, flags = normalize(ds.raw_events("XS2014"), ds.codes)
    assert all(e.raw_code != "STATUS_77" for e in norm)
    assert any(f.code == "UNMAPPED_CODE" and f.evidence for f in flags)


def test_naive_timestamp_uses_partner_default_tz():
    ds = load()
    norm, _ = normalize(ds.raw_events("XS2014"), ds.codes)
    booked = next(e for e in norm if e.type == "BOOKED")
    assert booked.tz_assumed and booked.local_offset == "+05:30"
    assert booked.time.isoformat() == "2026-11-28T04:30:00+00:00"


def test_duplicates_merge_keep_all_evidence():
    d = diagnose("XS2014")
    pickup = [e for e in d.timeline if e.type == "PICKED_UP"]
    assert len(pickup) == 1 and len(pickup[0].evidence) == 2


def test_conflicting_mirror_is_superseded_by_authority():
    d = diagnose("XS2014")
    deps = [e for e in d.timeline if e.type == "FLIGHT_DEPARTED"]
    kept = [e for e in deps if not e.superseded]
    assert len(kept) == 1 and kept[0].source == "airline_api"
    assert any(e.superseded and e.source == "xindus_ops" for e in deps)


def test_timeline_is_chronological():
    d = diagnose("XS2014")
    times = [e.time for e in d.timeline if e.time and not e.superseded]
    assert times == sorted(times)


def test_missing_steps_are_inferred_without_dates():
    d = diagnose("XS2010")
    inferred = [e for e in d.timeline if e.inferred]
    assert {e.type for e in inferred} == {"FLIGHT_DEPARTED", "FLIGHT_ARRIVED"}
    assert all(e.time is None for e in inferred)


def test_scan_after_delivered_is_a_contradiction():
    d = diagnose("XS2009")
    c = next(f for f in d.flags if f.code == "CONTRADICTION")
    assert set(c.evidence) == {"ev_XS2009_12", "ev_XS2009_13"}


def test_multi_leg_flights_are_not_merged():
    d = diagnose("XS1002")
    deps = [e for e in d.timeline if e.type == "FLIGHT_DEPARTED" and not e.superseded]
    assert len(deps) == 2
