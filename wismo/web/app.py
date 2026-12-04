"""Local web app.

    uvicorn wismo.web.app:app        ->  http://localhost:8000

Pages
    /        landing page
    /track   shopper: chat + order tracker
    /seller  seller hub: orders, actions, chat with Xindus
    /ops     Xindus control tower: every shipment, diagnosis, evidence, outgoing messages

Each page calls its own API, which returns only what that person should see.
"""
from __future__ import annotations

import asyncio
import logging
import os
from contextlib import asynccontextmanager, suppress
from pathlib import Path
from typing import Literal, Optional

from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from .. import storage, views
from ..models import RawEvent
from ..partner_events import duty_demo, receive
from ..workflows import scan
from ..agent import llm
from ..loader import load
from . import conversation

STATIC = Path(__file__).parent / "static"
@asynccontextmanager
async def lifespan(app):
    interval = float(os.getenv("WISMO_SCAN_SECONDS", "60"))
    async def watch():
        while True:
            try:
                await scan()
            except Exception:
                logging.getLogger(__name__).exception("Scheduled shipment scan failed")
            await asyncio.sleep(interval)
    task = asyncio.create_task(watch()) if interval > 0 else None
    try:
        yield
    finally:
        if task:
            task.cancel()
            with suppress(asyncio.CancelledError):
                await task


app = FastAPI(title="Xindus shipment assistant", lifespan=lifespan)
app.mount("/static", StaticFiles(directory=STATIC), name="static")


def _page(name: str):
    return FileResponse(STATIC / name, headers={"Cache-Control": "no-cache"})


@app.get("/")
def landing():
    return _page("index.html")


@app.get("/track")
def track_page():
    return _page("track.html")


@app.get("/seller")
def seller_page():
    return _page("seller.html")


@app.get("/ops")
def ops_page():
    return _page("ops.html")


# ---------------------------------------------------------------- shared
@app.get("/api/config")
def config():
    ds = load()
    return {"llm_available": llm.available(), "llm_name": llm.name(), "model": llm.model_name(), "as_of": views.fmt_local(ds.as_of, "-05:00"),
            "stats": {"shipments": len(ds.shipments), "events": sum(len(v) for v in ds.events.values()),
                      "partner_feeds": len(ds.codes["sources"])}}


class ChatIn(BaseModel):
    session_id: str
    message: str
    view: Literal["consumer", "seller", "ops"] = "consumer"
    sender: Literal["consumer", "seller"] = "consumer"
    order_id: Optional[str] = None      # shopper: the order linked to their number
    seller: Optional[str] = None        # seller: their account slug
    mode: Literal["auto", "llm", "template"] = "auto"


@app.post("/api/chat")
def chat(body: ChatIn):
    chat_page = body.view in ("consumer", "seller")   # these pages show only the reply, so the AI writes only that
    base, r = conversation.answer(key=body.session_id, message=body.message, view=body.view, sender=body.sender,
                                  order_id=body.order_id, seller=body.seller, mode=body.mode,
                                  greeted=True,   # the web chats open with a greeting bubble
                                  only_sender=chat_page, llm_budget=15 if chat_page else None)
    if r is None or body.view == "consumer":
        return base
    if body.view == "seller":
        base["consumer_message"] = r.drafts["consumer"].message if "consumer" in r.drafts else None
        return base
    return r.model_dump(mode="json", exclude={"diagnosis"})


@app.post("/api/reset/{session_id}")
def reset(session_id: str):
    conversation.reset(session_id)
    return {"ok": True}


# ---------------------------------------------------------------- shopper
@app.get("/api/consumer/orders")
def consumer_orders():
    return views.consumer_list()


@app.get("/api/consumer/order/{sid}")
def consumer_order(sid: str):
    if not load().shipment(sid):
        raise HTTPException(404, "unknown order")
    return views.consumer_order(sid.upper())


# ---------------------------------------------------------------- seller
@app.get("/api/sellers")
def sellers():
    return views.seller_list()


@app.get("/api/seller/{slug}")
def seller(slug: str):
    data = views.seller_orders(slug)
    if data is None:
        raise HTTPException(404, "unknown seller")
    return data


@app.get("/api/seller/{slug}/order/{sid}")
def seller_order(slug: str, sid: str):
    if views.seller_of(sid) != slug:
        raise HTTPException(404, "order not in this account")
    return views.seller_order(sid.upper())


# ---------------------------------------------------------------- Xindus team
@app.get("/api/ops/overview")
def ops_overview():
    return views.ops_overview()


@app.get("/api/ops/shipment/{sid}")
def ops_shipment(sid: str):
    if not load().shipment(sid):
        raise HTTPException(404, "unknown shipment")
    return views.ops_shipment(sid.upper())


@app.get("/api/ops/inbox")
def inbox():
    return {"actions": storage.inbox()}


class ScanIn(BaseModel):
    shipment_id: Optional[str] = None
    use_llm: bool = False


@app.post("/api/ops/scan")
async def ops_scan(body: ScanIn):
    try:
        return await scan(body.shipment_id, use_llm=body.use_llm)
    except KeyError:
        raise HTTPException(404, "Unknown shipment")
    except ValueError as err:
        raise HTTPException(409, str(err)) from err


@app.post("/api/ops/notices/{aid}/{decision}")
def notice_decision(aid: str, decision: Literal["approve", "dismiss"]):
    try:
        return {"status": storage.decide(aid, decision)}
    except KeyError:
        raise HTTPException(404, "Unknown notice")
    except ValueError as err:
        raise HTTPException(409, str(err)) from err


@app.post("/api/ops/events")
async def partner_update(event: RawEvent):
    try:
        return await receive(event)
    except KeyError:
        raise HTTPException(404, "Unknown shipment")
    except (TypeError, ValueError) as err:
        raise HTTPException(422, str(err)) from err


@app.post("/api/ops/demo/duty/{step}")
async def replay_duty(step: Literal["payment", "release"]):
    try:
        return await receive(duty_demo(step))
    except ValueError as err:
        raise HTTPException(409, str(err)) from err
