"""Agent flow with a fake Claude client: no API key or network needed."""
from types import SimpleNamespace

from wismo.agent.respond import respond
from wismo.agent.router import Session
from wismo.facts import diagnose_with_facts
from wismo.models import AgentDrafts, Draft, Sentence


class FakeClient:
    """Returns queued AgentDrafts from beta.messages.parse, recording each call."""

    def __init__(self, outputs):
        self.outputs = list(outputs)
        self.calls = []
        self.beta = SimpleNamespace(messages=SimpleNamespace(parse=self._parse))

    def _parse(self, **kw):
        self.calls.append(kw)
        out = self.outputs.pop(0)
        return SimpleNamespace(stop_reason="end_turn", parsed_output=out, content=[{"type": "text", "text": "{}"}])


def _good(sid):
    d, fs = diagnose_with_facts(sid)
    st = fs.by_key("status")
    u = next(u for u in fs.unknowns if u.must_disclose)
    consumer = Draft(sentences=[Sentence(text="Hi there."),
                                Sentence(text=st.text.replace("The parcel", "Your parcel"), fact_ids=[st.id]),
                                Sentence(text=f"We don't yet know {u.text}.", fact_ids=[u.id])])
    seller = Draft(sentences=[Sentence(text=st.text, fact_ids=[st.id]),
                              Sentence(text=f"We don't yet know {u.text}.", fact_ids=[u.id])])
    pa = fs.by_key("partner_ask")
    partner = Draft(sentences=[Sentence(text=pa.text.split(": ", 1)[1], fact_ids=[pa.id])])
    return AgentDrafts(consumer=consumer, seller=seller, partner=partner)


def _bad(sid):
    good = _good(sid)
    good.consumer.sentences.append(Sentence(text="It will arrive on 9 Dec 2026.", fact_ids=["F3"]))
    return good


def test_valid_llm_draft_is_used():
    fake = FakeClient([_good("XS2003")])
    r = respond("where is XS2003?", client=fake, mode="llm")
    assert r.reply_source == "llm" and len(fake.calls) == 1
    assert fake.calls[0]["model"] == "claude-opus-5-5"


def test_invalid_draft_triggers_one_retry_then_passes():
    fake = FakeClient([_bad("XS2003"), _good("XS2003")])
    r = respond("where is XS2003?", client=fake, mode="llm")
    assert len(fake.calls) == 2
    assert r.reply_source == "llm_retry"
    assert any(v.code == "UNGROUNDED_DATE" for v in r.drafts["consumer"].rejected_violations)
    assert "failed these checks" in fake.calls[1]["messages"][-1]["content"]


def test_invalid_twice_falls_back_to_template():
    fake = FakeClient([_bad("XS2003"), _bad("XS2003")])
    r = respond("where is XS2003?", client=fake, mode="llm")
    assert r.drafts["consumer"].source == "template_fallback"
    assert r.drafts["consumer"].violations == []
    assert r.drafts["seller"].source == "llm"      # seller draft was fine, kept


def test_llm_not_called_for_unknown_or_missing_id():
    fake = FakeClient([])
    assert respond("where is XS9999?", client=fake, mode="llm").route == "not_found"
    assert respond("where is my parcel?", client=fake, mode="llm").route == "ask_for_id"
    assert fake.calls == []


def test_session_remembers_shipment():
    s = Session()
    respond("where is XS2007?", session=s, mode="template")
    r = respond("and when will it arrive?", session=s, mode="template")
    assert r.shipment_id == "XS2007"


def test_seller_gets_seller_reply_and_partner_draft():
    r = respond("XS2007 status please", sender="seller", mode="template")
    assert r.reply == r.drafts["seller"].message
    assert "38.40" in r.reply
    assert r.drafts["partner"].addressee == "Liberty Entry Services"
