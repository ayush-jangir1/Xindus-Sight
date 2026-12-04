"""Web layer: pages load, each view sees only its own data, privacy rules hold."""
import json

import pytest
from fastapi.testclient import TestClient

from wismo.web.app import app

client = TestClient(app)
INTERNAL = ["IndoClear", "WestPort", "Coromandel", "Deccan Customs", "Meridian", "Liberty Entry", "QuickCollect", "38.40"]


@pytest.mark.parametrize("path", ["/", "/track", "/seller", "/ops", "/static/brand/xindus-logo.png", "/static/css/xindus.css"])
def test_pages_load(path):
    assert client.get(path).status_code == 200


@pytest.mark.parametrize("sid", ["XS2001", "XS2002", "XS2006", "XS2007", "XS2008", "XS2013"])
def test_shopper_view_has_no_internal_details(sid):
    body = json.dumps(client.get(f"/api/consumer/order/{sid}").json())
    assert not [w for w in INTERNAL if w in body]


def test_shopper_chat_returns_reply_only_and_stays_on_their_order():
    r = client.post("/api/chat", json={"session_id": "t", "view": "consumer", "order_id": "XS2007",
                                       "message": "Why is it held at customs?"}).json()
    assert set(r) == {"reply", "reply_source", "route", "shipment_id", "injection_suspected", "llm_error"}
    assert not [w for w in INTERNAL if w in r["reply"]]
    other = client.post("/api/chat", json={"session_id": "t", "view": "consumer", "order_id": "XS2007",
                                           "message": "Where is XS1001?"}).json()
    assert other["route"] == "privacy" and "XS2007" in other["reply"]


def test_seller_sees_only_their_orders():
    assert client.get("/api/seller/moradabad-brass-works/order/XS2003").status_code == 404
    data = client.get("/api/seller/moradabad-brass-works").json()
    assert {o["id"] for o in data["orders"]} == {"XS1003", "XS2005", "XS2007"}
    assert data["actions"][0]["id"] == "XS2007"
    r = client.post("/api/chat", json={"session_id": "s", "view": "seller", "seller": "moradabad-brass-works",
                                       "message": "Where is XS2003?"}).json()
    assert r["route"] == "privacy"


def test_ops_view_has_everything():
    r = client.post("/api/chat", json={"session_id": "o", "view": "ops", "sender": "consumer",
                                       "message": "Where is XS2007?"}).json()
    assert {"consumer", "seller", "partner"} <= set(r["drafts"])
    assert r["drafts"]["partner"]["addressee"] == "Liberty Entry Services"
    ov = client.get("/api/ops/overview").json()
    assert ov["kpis"]["total"] == 22


def test_seller_without_order_number_gets_their_order_list():
    r = client.post("/api/chat", json={"session_id": "sum", "view": "seller", "seller": "moradabad-brass-works",
                                       "message": "where is my order", "mode": "template"}).json()
    assert r["route"] == "seller_summary"
    assert all(i in r["reply"] for i in ("XS2007", "XS2005", "XS1003")) and "action needed from you" in r["reply"]
    follow = client.post("/api/chat", json={"session_id": "sum", "view": "seller", "seller": "moradabad-brass-works",
                                            "message": "XS2005", "mode": "template"}).json()
    assert follow["route"] == "answer" and follow["shipment_id"] == "XS2005"


def test_seller_with_one_order_gets_it_directly():
    r = client.post("/api/chat", json={"session_id": "one", "view": "seller", "seller": "ayurveda-roots",
                                       "message": "where is my order", "mode": "template"}).json()
    assert r["route"] == "answer" and r["shipment_id"] == "XS2008"
