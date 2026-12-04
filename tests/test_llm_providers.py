"""LLM provider switching and the Gemma path, with simulated model replies (no network)."""
import json

import pytest

from wismo.agent import llm
from wismo.agent.respond import respond
from wismo.facts import diagnose_with_facts


@pytest.fixture
def gemma_env(monkeypatch):
    monkeypatch.setenv("LLM_PROVIDER", "gemma")
    monkeypatch.setenv("GEMMA_API_KEY", "AIza-test")
    monkeypatch.delenv("GEMMA_BASE_URL", raising=False)
    monkeypatch.delenv("GEMMA_MODEL", raising=False)


def _good_json(sid="XS2003"):
    d, fs = diagnose_with_facts(sid)
    st, u, pa = fs.by_key("status"), next(u for u in fs.unknowns if u.must_disclose), fs.by_key("partner_ask")
    return json.dumps({
        "consumer": {"sentences": [{"text": "Hi Laura.", "fact_ids": []},
                                   {"text": st.text.replace("The parcel", "Your parcel"), "fact_ids": [st.id]},
                                   {"text": f"We don't yet know {u.text}.", "fact_ids": u.id}]},   # string ids tolerated
        "seller": {"sentences": [{"text": st.text, "fact_ids": [st.id]},
                                 {"text": f"We don't yet know {u.text}.", "fact_ids": [u.id]}]},
        "partner": {"sentences": [{"text": pa.text.split(": ", 1)[1], "fact_ids": [pa.id]}]},
    })


def test_route_detection(monkeypatch, gemma_env):
    assert llm.provider() == "gemma" and llm.name() == "Gemma"
    assert llm._gemma_route() == "google" and llm.model_name() == "gemma-4-26b-a4b-it"
    monkeypatch.setenv("GEMMA_API_KEY", "hf_test")
    assert llm._gemma_route() == "hf" and llm.model_name() == "google/gemma-3-27b-it"
    monkeypatch.setenv("GEMMA_BASE_URL", "http://localhost:11434/v1")
    assert llm._gemma_route() == "openai"
    monkeypatch.setenv("LLM_PROVIDER", "claude")
    assert llm.name() == "Claude"


def test_parse_tolerates_fences_and_missing_partner():
    raw = "```json\n" + json.dumps({"consumer": {"sentences": [{"text": "Hi", "fact_ids": []}]},
                                    "seller": {"sentences": []}}) + "\n```"
    out = llm.parse_drafts(raw)
    assert out.consumer.sentences[0].text == "Hi" and out.partner.sentences == []
    with pytest.raises(ValueError):
        llm.parse_drafts("Sorry, I can't do that.")


def test_gemma_reply_used_when_it_passes_guardrails(monkeypatch, gemma_env):
    calls = []
    monkeypatch.setattr(llm, "_gemma_call", lambda turns, budget=None: calls.append(turns) or _good_json())
    r = respond("Where is XS2003?", mode="llm")
    assert r.reply_source == "llm" and len(calls) == 1
    assert calls[0][0][1].startswith("You write WhatsApp replies")       # instructions lead the first user turn


def test_gemma_bad_json_then_good_is_retried(monkeypatch, gemma_env):
    replies = iter(["not json at all", _good_json()])
    monkeypatch.setattr(llm, "_gemma_call", lambda turns, budget=None: next(replies))
    assert respond("Where is XS2003?", mode="llm").reply_source == "llm"


def test_gemma_invented_date_falls_back_to_template(monkeypatch, gemma_env):
    bad = json.loads(_good_json())
    bad["consumer"]["sentences"].append({"text": "It will arrive on 9 Dec 2026.", "fact_ids": ["F3"]})
    monkeypatch.setattr(llm, "_gemma_call", lambda turns, budget=None: json.dumps(bad))
    r = respond("Where is XS2003?", mode="llm")
    assert r.drafts["consumer"].source == "template_fallback"
    assert any(v.code == "UNGROUNDED_DATE" for v in r.drafts["consumer"].rejected_violations)
    assert r.drafts["seller"].source == "llm"


def test_gemma_api_error_falls_back_cleanly(monkeypatch, gemma_env):
    def boom(turns, budget=None):
        raise llm.LLMError("authentication failed (401)")
    monkeypatch.setattr(llm, "_gemma_call", boom)
    r = respond("Where is XS2003?", mode="llm")
    assert r.llm_error and r.reply_source == "template_fallback"


def test_busy_model_is_retried_quickly(monkeypatch, gemma_env):
    monkeypatch.setattr("time.sleep", lambda s: None)
    calls = []

    def once(turns, model, timeout=25.0):
        calls.append(model)
        if len(calls) < 3:
            raise llm._Busy("model busy (503)")
        return _good_json()
    monkeypatch.setattr(llm, "_gemma_once", once)
    r = respond("Where is XS2003?", mode="llm")
    assert r.reply_source == "llm"
    assert calls == ["gemma-4-26b-a4b-it"] * 3


def test_only_sender_is_written_by_llm_others_by_template(monkeypatch, gemma_env):
    seen = []
    def reply(turns, budget=None):
        seen.append((turns[-1][1], budget))
        full = json.loads(_good_json())
        return json.dumps({"consumer": full["consumer"], "seller": {"sentences": []}, "partner": {"sentences": []}})
    monkeypatch.setattr(llm, "_gemma_call", reply)
    r = respond("Where is XS2003?", mode="llm", only_sender=True, llm_budget=11)
    assert r.drafts["consumer"].source == "llm"
    assert r.drafts["seller"].source == "template" and r.drafts["partner"].source == "template"
    assert "Write ONLY the consumer draft" in seen[0][0]
    assert seen[0][1] is not None and seen[0][1] <= 11


def test_out_of_time_uses_template_immediately(monkeypatch, gemma_env):
    monkeypatch.setattr(llm, "_gemma_call", lambda turns, budget=None: (_ for _ in ()).throw(AssertionError("called")))
    r = respond("Where is XS2003?", mode="llm", only_sender=True, llm_budget=1)
    assert r.reply_source == "template_fallback" and "no time left" in r.llm_error
