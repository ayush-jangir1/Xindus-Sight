"""Proactive ADK root. Events scan one shipment; timer ticks scan the fleet."""
import asyncio
from collections import Counter

from google.adk import Context
from google.adk.workflow import node

from . import storage
from .adk_runtime import run_workflow
from .agent.messaging import LLM_PURPOSES, MESSAGING
from .diagnose import diagnose
from .facts import build_facts
from .loader import load
from .models import Diagnosis
from .ops_agent import Action, PRIORITY_RANK, Recipient, TYPE_LABEL, plan


async def scan(shipment_id=None, *, use_llm=False, ds=None, llm_limit=4):
    ds = ds or load()
    ids = [shipment_id.upper()] if shipment_id else list(ds.shipments)
    if any(sid not in ds.shipments for sid in ids):
        raise KeyError(shipment_id)

    @node
    def diagnose_order(node_input: str):
        return diagnose(node_input, ds).model_dump(mode="json")

    @node
    def choose_actions(node_input: dict):
        d = Diagnosis.model_validate(node_input)
        specs = plan(d, build_facts(d, ds), ds.shipment(d.shipment_id), ds)
        return [spec | {"recipient": spec["recipient"].model_dump()} for spec in specs]

    @node
    def queue_notices(node_input: dict):
        return storage.reconcile(node_input["sid"], node_input["revision"], node_input["active"],
                                 [Action.model_validate(row) for row in node_input["prepared"]])

    async def ops_root(ctx: Context, node_input: str):
        cases = {}
        jobs = []
        counts = Counter()
        for sid in ids:
            raw = await ctx.run_node(diagnose_order, sid)
            d = Diagnosis.model_validate(raw)
            specs = await ctx.run_node(choose_actions, raw)
            known = storage.current_ids(sid)
            active, prepared = [], []
            cases[sid] = (active, prepared)
            purposes = [TYPE_LABEL[s["type"]] for s in specs if s["type"] != "escalation" and not s.get("held_reason")]
            sheet = build_facts(d, ds)
            for spec in specs:
                spec["recipient"] = Recipient.model_validate(spec["recipient"])
                aid = storage.notice_id(sid, spec, d)
                active.append(aid)
                counts[spec["type"]] += 1
                if aid not in known:
                    jobs.append((sid, aid, spec, d, sheet, purposes))

        # Bound model work even for a large scan; chat runs in a separate invocation.
        gate = asyncio.Semaphore(2)
        async def prepare(job, use_model):
            sid, aid, spec, d, sheet, purposes = job
            async with gate:
                written = await MESSAGING.write_async(ctx, spec["type"], d, sheet, ds.shipment(sid),
                                                      use_llm=use_model, raised=purposes)
            stamp = storage.now()
            held = spec.get("held_reason") or ("Draft failed verification" if written.violations else None)
            item = Action(**(spec | {"held_reason": held}), id=aid, shipment_id=sid, type_label=TYPE_LABEL[spec["type"]],
                          draft=written.draft, message=written.draft.message, source=written.source,
                          status="held" if held else "pending", violations=written.violations,
                          writer_notes=written.notes, created_at=stamp, updated_at=stamp,
                          history=["Queued by the Ops workflow"])
            cases[sid][1].append(item.model_dump(mode="json"))

        remaining = llm_limit if use_llm else 0
        tasks = []
        for job in sorted(jobs, key=lambda j: PRIORITY_RANK[j[2]["priority"]]):
            eligible = remaining > 0 and job[2]["type"] in LLM_PURPOSES and not job[2].get("held_reason")
            remaining -= int(eligible)
            tasks.append(prepare(job, eligible))
        if tasks:
            await asyncio.gather(*tasks)
        created = 0
        for sid, (active, prepared) in cases.items():
            created += await ctx.run_node(queue_notices, {"sid": sid, "revision": ds.revisions.get(sid, 0),
                                                          "active": active, "prepared": prepared})
        return {"scanned": len(ids), "need_attention": sum(bool(a) for a, _ in cases.values()),
                "created": created, "passed_checks": sum(not a["violations"] for _, batch in cases.values() for a in batch),
                "existing": sum(counts.values()) - created, "by_type": dict(counts)}

    return await run_workflow("ops_root", ops_root, shipment_id or "fleet")
