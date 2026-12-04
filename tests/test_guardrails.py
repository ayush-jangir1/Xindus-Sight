from datetime import date

import pytest

from wismo.agent.guardrails import check_draft, extract_dates, extract_durations
from wismo.agent.router import read_context
from wismo.agent.templates import render_all
from wismo.facts import diagnose_with_facts
from wismo.loader import load
from wismo.models import Draft, Sentence

TODAY = date(2026, 12, 4)


def _sheet(sid):
    d, fs = diagnose_with_facts(sid)
    return d, fs, load().shipment(sid)


def _codes(v):
    return {x.code for x in v}


def _status_and_unknown(fs):
    return fs.by_key("status"), next(u for u in fs.unknowns if u.must_disclose)


def test_date_parsing_formats():
    found = {d for _, c in extract_dates("on 29 Nov 2026, Dec 2nd, 2026-12-05 and 12/7") for d in c}
    assert {date(2026, 11, 29), date(2026, 12, 2), date(2026, 12, 5), date(2026, 12, 7)} <= found
    assert extract_dates("it may be out of date") == []
    assert [h for _, h in extract_durations("for 6 days, within 72 hours, 2-3 days")] == [144, 72, 48, 72]


def test_grounded_draft_passes():
    d, fs, shp = _sheet("XS2003")
    st, u = _status_and_unknown(fs)
    draft = Draft(sentences=[Sentence(text="Hi Laura."), Sentence(text=st.text, fact_ids=[st.id]),
                             Sentence(text=f"We don't yet know {u.text}.", fact_ids=[u.id])])
    assert check_draft(draft, "consumer", fs, shp, today=TODAY) == []


@pytest.mark.parametrize("bad_text,code", [
    ("It will arrive on 9 Dec 2026.", "UNGROUNDED_DATE"),
    ("It should arrive by Friday.", "UNGROUNDED_WEEKDAY"),
    ("It should arrive tomorrow.", "FORECAST_LANGUAGE"),
    ("It will take 4 more days.", "UNGROUNDED_DURATION"),
    ("PacWest is incompetent and it is their fault.", "BLAME"),
    ("Your parcel will definitely arrive.", "PROMISE"),
])
def test_invented_content_is_rejected(bad_text, code):
    d, fs, shp = _sheet("XS2003")
    st, u = _status_and_unknown(fs)
    draft = Draft(sentences=[Sentence(text=st.text, fact_ids=[st.id]),
                             Sentence(text=bad_text, fact_ids=[st.id]),
                             Sentence(text=f"We don't yet know {u.text}.", fact_ids=[u.id])])
    assert code in _codes(check_draft(draft, "consumer", fs, shp, today=TODAY))


def test_echoed_customer_weekday_allowed_only_when_hedged():
    d, fs, shp = _sheet("XS2001")
    st, u = _status_and_unknown(fs)
    ok = Draft(sentences=[Sentence(text=st.text, fact_ids=[st.id]),
                          Sentence(text=f"I can't confirm Friday; we don't yet know {u.text}.", fact_ids=[u.id])])
    assert check_draft(ok, "consumer", fs, shp, user_message="will it come by Friday?", today=TODAY) == []
    bad = Draft(sentences=[Sentence(text=st.text, fact_ids=[st.id]),
                           Sentence(text="It will come Friday.", fact_ids=[st.id]),
                           Sentence(text=f"We don't yet know {u.text}.", fact_ids=[u.id])])
    assert "UNGROUNDED_WEEKDAY" in _codes(check_draft(bad, "consumer", fs, shp, user_message="by Friday?", today=TODAY))


def test_consumer_cannot_cite_internal_or_leak_partner():
    d, fs, shp = _sheet("XS2001")
    st, u = _status_and_unknown(fs)
    holder = fs.by_key("holder")
    draft = Draft(sentences=[Sentence(text=st.text, fact_ids=[st.id]),
                             Sentence(text=holder.text, fact_ids=[holder.id]),
                             Sentence(text=f"We don't yet know {u.text}.", fact_ids=[u.id])])
    codes = _codes(check_draft(draft, "consumer", fs, shp, today=TODAY))
    assert {"INTERNAL_FACT", "LEAK_PARTNER_NAME"} <= codes


def test_missing_unknown_and_uncited_claim():
    d, fs, shp = _sheet("XS2001")
    st = fs.by_key("status")
    draft = Draft(sentences=[Sentence(text=st.text, fact_ids=[st.id]),
                             Sentence(text="It is stuck in customs.")])
    codes = _codes(check_draft(draft, "consumer", fs, shp, today=TODAY))
    assert {"MISSING_UNKNOWN", "UNCITED_CLAIM"} <= codes


def test_unknown_fact_id_and_internal_code():
    d, fs, shp = _sheet("XS1003")
    draft = Draft(sentences=[Sentence(text="Status EXPORT_HOLD per F99.", fact_ids=["F99"])])
    codes = _codes(check_draft(draft, "consumer", fs, shp, today=TODAY))
    assert {"UNKNOWN_FACT_ID", "LEAK_CODE", "LEAK_ID"} <= codes


def test_partner_draft_cannot_contain_consumer_contact():
    d, fs, shp = _sheet("XS2003")
    pa = fs.by_key("partner_ask")
    draft = Draft(sentences=[Sentence(text=pa.text, fact_ids=[pa.id]),
                             Sentence(text=f"Call the customer on {shp.consumer.phone}.", fact_ids=[pa.id])])
    assert "LEAK_PII" in _codes(check_draft(draft, "partner", fs, shp, today=TODAY))


def test_today_only_when_fact_is_dated_today():
    d, fs, shp = _sheet("XS1007")
    st = fs.by_key("status")
    ofd = next(f for f in fs.all_by_key("timeline") if f.text.startswith("Out for delivery"))
    ok = Draft(sentences=[Sentence(text="It went out for delivery today.", fact_ids=[ofd.id])])
    assert check_draft(ok, "consumer", fs, shp, today=TODAY) == []
    bad = Draft(sentences=[Sentence(text="It will be delivered today.", fact_ids=[st.id])])
    assert "RELATIVE_DATE" in _codes(check_draft(bad, "consumer", fs, shp, today=TODAY))


@pytest.mark.parametrize("sid", sorted(load().shipments))
def test_every_template_passes_its_own_guardrails(sid):
    d, fs, shp = _sheet(sid)
    out = render_all(d, fs, shp, read_context("when will it arrive? is it stuck in customs?"))
    for aud in ("consumer", "seller", "partner"):
        required = aud != "partner" or d.partner_ask is not None
        if aud == "partner" and not required:
            continue
        v = check_draft(getattr(out, aud), aud, fs, shp, user_message="when will it arrive?", today=TODAY,
                        required=required)
        assert v == [], (aud, [(x.code, x.message) for x in v])
