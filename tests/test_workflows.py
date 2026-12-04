"""Exercise the shipped ADK and HTTP entry points with isolated SQLite state."""
import asyncio

from fastapi.testclient import TestClient

from wismo import storage
from wismo.agent import llm
from wismo.agent.respond import respond
from wismo.agent.router import Session
from wismo.agent.guardrails import check_draft
from wismo.facts import diagnose_with_facts
from wismo.loader import load
from wismo.models import Draft, Sentence
from wismo.web.app import app

client = TestClient(app)


def test_fleet_scan_and_durable_approval():
    first = client.post("/api/ops/scan", json={}).json()
    assert (first["scanned"], first["need_attention"], first["created"]) == (22, 13, 38)
    rows = storage.inbox()
    assert all(not a["violations"] for a in rows)
    assert sum(a["status"] == "held" for a in rows) == 2
    held = next(a for a in rows if a["status"] == "held")
    assert client.post(f"/api/ops/notices/{held['id']}/approve").status_code == 409
    a = next(a for a in rows if a["type"] == "seller_action" and a["shipment_id"] == "XS2007")
    for _ in range(2):
        assert client.post(f"/api/ops/notices/{a['id']}/approve").json()["status"] == "approved"
    assert client.post("/api/ops/scan", json={}).json()["existing"] == 38
    with TestClient(app) as reopened:
        rows = reopened.get("/api/ops/inbox").json()["actions"]
        assert next(n for n in rows if n["id"] == a["id"])["status"] == "approved"


def test_duty_lifecycle_reassesses_chat_and_notices():
    client.post("/api/ops/scan", json={"shipment_id": "xs2007"}).raise_for_status()
    seller = next(a for a in storage.inbox() if a["type"] == "seller_action")
    assert "38.40" in seller["message"]
    assert client.post("/api/ops/demo/duty/release").status_code == 409
    r = client.post("/api/ops/demo/duty/payment")
    assert r.status_code == 200, r.text
    assert r.json()["accepted"]
    assert not client.post("/api/ops/demo/duty/payment").json()["accepted"]
    assert client.post(f"/api/ops/notices/{seller['id']}/approve").status_code == 409
    active = [a for a in storage.inbox() if a["status"] == "pending"]
    assert all(a["type"] != "seller_action" for a in active)
    broker = next(a for a in active if a["type"] == "partner_followup")
    assert broker["recipient"]["name"] == "Liberty Entry Services"
    assert "payment is confirmed" in broker["message"]
    r = client.post("/api/chat", json={"session_id": "paid", "view": "consumer", "order_id": "XS2007",
                                      "message": "what changed?", "mode": "template"}).json()
    assert "payment is confirmed" in r["reply"] and "38.40" not in r["reply"]
    client.post("/api/ops/demo/duty/release").raise_for_status()
    assert not [a for a in storage.inbox() if a["status"] in ("pending", "held")]
    assert load().raw_events("XS2007")[-1].raw_code == "CBP_RELEASED"


def test_event_replay_concurrency_and_conflicting_id():
    from wismo.partner_events import receive, duty_demo
    event = duty_demo("payment")
    async def replay():
        return await asyncio.gather(receive(event), receive(event))
    results = asyncio.run(replay())
    assert sum(r["accepted"] for r in results) == 1
    assert len(storage.inbox()) == len({n["id"] for n in storage.inbox()})
    bad = event.model_copy(update={"raw_code": "CBP_RELEASED"}).model_dump()
    assert client.post("/api/ops/events", json=bad).status_code == 422


def test_proactive_writer_uses_adk_and_fallback(monkeypatch):
    monkeypatch.setenv("GEMMA_API_KEY", "mock")
    monkeypatch.setenv("LLM_PROVIDER", "gemma")
    calls = []
    def busy(*args, **kwargs):
        calls.append(args)
        raise llm.LLMError("busy for this test")
    monkeypatch.setattr(llm, "_gemma_call", busy)
    r = client.post("/api/ops/scan", json={"shipment_id": "XS2007", "use_llm": True})
    assert r.status_code == 200 and len(calls) == 3
    assert all(a["source"] == "template" and not a["violations"] for a in storage.inbox())


def test_grounding_and_ambiguous_followup():
    _, fs = diagnose_with_facts("XS2007")
    draft = Draft(sentences=[Sentence(text="We are following up with the broker.", fact_ids=[fs.by_key("status").id])])
    assert any(v.code == "UNCONFIRMED_OUTREACH" for v in check_draft(draft, "consumer", fs, load().shipment("XS2007")))
    s = Session()
    assert respond("check xs - 2007", session=s, mode="template").shipment_id == "XS2007"
    assert respond("what about xs2o04?", session=s, mode="template").route == "ask_for_id"
    assert respond("and when?", session=s, mode="template").shipment_id == "XS2007"


def test_startup_timer_runs_without_chat_or_scan_button(monkeypatch):
    import time
    monkeypatch.setenv("WISMO_SCAN_SECONDS", "0.2")
    with TestClient(app) as browser:
        deadline = time.monotonic() + 10
        while time.monotonic() < deadline:
            actions = browser.get("/api/ops/inbox").json()["actions"]
            if len(actions) == 38:
                break
            time.sleep(0.05)
        assert len(actions) == 38


def test_invalid_partner_event_leaves_snapshot_untouched():
    from wismo.partner_events import duty_demo
    event = duty_demo("payment").model_copy(update={"received_at": "invalid"}).model_dump()
    assert client.post("/api/ops/events", json=event).status_code == 422
    assert len(load().raw_events("XS2007")) == 9
    assert storage.inbox() == []


def test_saved_chat_after_reopen_and_reset():
    msg = {"session_id": "seller-history", "view": "seller", "seller": "moradabad-brass-works",
           "mode": "template", "message": "XS2007"}
    assert client.post("/api/chat", json=msg).json()["shipment_id"] == "XS2007"
    with TestClient(app) as reopened:
        msg["message"] = "any updates?"
        assert reopened.post("/api/chat", json=msg).json()["shipment_id"] == "XS2007"
        reopened.post("/api/reset/seller-history").raise_for_status()
        assert reopened.post("/api/chat", json=msg).json()["route"] == "seller_summary"


def test_slow_model_returns_template_while_transport_is_still_busy(monkeypatch):
    import threading
    from time import monotonic
    entered, release = threading.Event(), threading.Event()
    monkeypatch.setenv("LLM_PROVIDER", "gemma")
    monkeypatch.setenv("GEMMA_API_KEY", "mock")
    def slow(*args, **kwargs):
        entered.set()
        release.wait(12)
        raise llm.LLMError("test transport stopped")
    monkeypatch.setattr(llm, "_gemma_call", slow)
    started = monotonic()
    try:
        r = respond("where is xs2007?", mode="llm", only_sender=True, llm_budget=3.5)
        assert entered.is_set() and r.reply_source == "template_fallback"
        assert monotonic() - started < 8
    finally:
        release.set()
