"""One place that answers a chat message from any of the web pages.

Applies the privacy rules (people only get answers about their own shipments),
keeps a session per conversation, and runs the agent.
"""
from __future__ import annotations

import json
import threading
from dataclasses import asdict
from typing import Optional

from .. import storage, views
from ..agent.respond import AgentResponse, respond
from ..agent.router import ID_RE, Session
from ..loader import load

# Serialize turns of one web conversation without holding a database transaction during a model call.
_LOCKS = [threading.RLock() for _ in range(64)]


def reset(prefix: str) -> None:
    with _LOCKS[hash(prefix) % len(_LOCKS)], storage.database(write=True) as db:
        db.execute("DELETE FROM conversations WHERE scope=?", (prefix,))


def answer(*, key: str, message: str, view: str, sender: str = "consumer", order_id: Optional[str] = None,
           seller: Optional[str] = None, mode: str = "auto", greeted: bool = False,
           client=None, only_sender: bool = False,
           llm_budget: Optional[float] = None) -> tuple[dict, Optional[AgentResponse]]:
    """Return (reply payload, full agent response or None for fixed replies).

    view:    consumer | seller | ops
    greeted: the channel already opened with a greeting (skip "Hi Laura" in the first reply)
    """
    ds = load()
    sender = {"consumer": "consumer", "seller": "seller"}.get(view, sender)
    scope = json.dumps([key, view, sender, order_id or seller or ""])
    if view == "consumer" and (not order_id or not ds.shipment(order_id)):
        return _fixed("Select the order linked to your demo account first."), None
    if view == "seller" and (not seller or seller not in {views._slug(s.seller.name) for s in ds.shipments.values()}):
        return _fixed("Select a seller account first."), None
    with _LOCKS[hash(key) % len(_LOCKS)]:
        with storage.database() as db:
            saved = db.execute("SELECT payload FROM conversations WHERE session=?", (scope,)).fetchone()
        session = Session(sender=sender)
        if saved:
            fields = json.loads(saved[0])
            session = Session(**(fields | {"greeted": set(fields["greeted"])}))
        result = _answer_scoped(session, ds, message, view, sender, order_id.upper() if order_id else None,
                                seller, mode, greeted, client, only_sender, llm_budget)
        fields = asdict(session) | {"greeted": sorted(session.greeted), "history": session.history[-12:]}
        with storage.database(write=True) as db:
            db.execute("INSERT OR REPLACE INTO conversations VALUES (?,?,?)", (scope, key, json.dumps(fields)))
        return result


def _answer_scoped(session, ds, message, view, sender, order_id, seller, mode, greeted, client, only_sender, llm_budget):
    mentioned = [f"XS{m}" for m in ID_RE.findall(message)]

    if view == "consumer" and order_id:
        if session.last_shipment_id is None:
            session.last_shipment_id = order_id
            if greeted:
                session.greeted.add(order_id)
        other = [m for m in mentioned if m != order_id and ds.shipment(m)]
        if other:
            return _fixed(f"For your privacy, I can only share updates on orders linked to your number. "
                          f"Your order is {order_id}. Ask me anything about it!", order_id), None
    if view == "seller" and seller:
        other = [m for m in mentioned if ds.shipment(m) and views.seller_of(m, ds) != seller]
        if other:
            return _fixed(f"I can't find {other[0]} in your account. I can only share updates on orders you "
                          f"shipped with Xindus."), None
        if not mentioned and session.last_shipment_id is None:
            account = views.seller_orders(seller, ds)
            orders = account["orders"] if account else []
            if len(orders) == 1:
                session.last_shipment_id = orders[0]["id"]      # only one order: no need to ask which
            elif orders:
                return _seller_summary(orders), None

    r = respond(message, sender=sender, session=session, mode=mode, ds=ds, client=client,
                only_sender=only_sender, llm_budget=llm_budget)
    return {"reply": r.reply, "reply_source": r.reply_source, "route": r.route, "shipment_id": r.shipment_id,
            "injection_suspected": r.injection_suspected, "llm_error": r.llm_error}, r


def _fixed(text: str, shipment_id: Optional[str] = None, route: str = "privacy") -> dict:
    return {"reply": text, "reply_source": "fixed", "route": route, "shipment_id": shipment_id,
            "injection_suspected": False, "llm_error": None}


def _seller_summary(orders: list[dict]) -> dict:
    """A seller asked about 'my order' without a number: list their orders (from the diagnosis) and ask which one."""
    lines = []
    for o in orders:
        note = ", action needed from you" if o["needs_action"] else ""
        lines.append(f"• {o['id']}, {o['product']}: {o['label']}{note}")
    text = (f"You have {len(orders)} orders with Xindus:\n" + "\n".join(lines)
            + "\n\nWhich one would you like an update on? Reply with the order number.")
    return _fixed(text, route="seller_summary")
