"""Command line: `python -m wismo diagnose XS2003`, `diagnose --all`, `chat --as consumer`."""
from __future__ import annotations

import argparse
import sys

from rich.console import Console
from rich.panel import Panel
from rich.table import Table

from .facts import describe
from .loader import load
from .timefmt import fmt_local

console = Console()

STATUS_STYLE = {
    "ON_TRACK": "green", "DELIVERED": "green", "DELAYED": "yellow", "DELIVERED_LATE": "yellow",
    "STUCK": "red", "HOLD": "red", "EXCEPTION": "red", "UNCERTAIN": "magenta", "DATA_STALE": "magenta",
}


def cmd_diagnose(args) -> int:
    from .diagnose import diagnose
    from .facts import build_facts
    ds = load()
    if args.all:
        t = Table(title=f"All shipments (as of {fmt_local(ds.as_of, '-05:00')})")
        for col in ("Shipment", "Status", "Stage", "Action owner", "Promise", "Flags", "Scenario"):
            t.add_column(col)
        for sid, shp in ds.shipments.items():
            d = diagnose(sid, ds)
            flags = ", ".join(sorted({f.code for f in d.flags if f.severity != "info"})) or "-"
            st = STATUS_STYLE.get(d.status, "white")
            t.add_row(sid, f"[{st}]{d.status}[/{st}]", d.stage, d.action_owner, d.promise.state, flags, shp.scenario)
        console.print(t)
        return 0
    sid = (args.shipment or "").upper()
    shp = ds.shipment(sid)
    if not shp:
        console.print(f"[red]No shipment {sid}[/red]")
        return 1
    d = diagnose(sid, ds)
    tl = Table(title=f"Timeline for {sid}: {shp.product} ({shp.origin} -> {shp.destination})")
    for col in ("When", "Event", "Source", "Evidence", "Note"):
        tl.add_column(col)
    for e in d.timeline:
        when = fmt_local(e.time, e.local_offset) if e.time else "[dim](inferred)[/dim]"
        style = "dim strike" if e.superseded else ("italic" if e.inferred else "")
        tl.add_row(when, describe(e, shp), e.source or "-", ", ".join(e.evidence) or "-", e.note or "", style=style)
    console.print(tl)
    st = STATUS_STYLE.get(d.status, "white")
    lines = [f"Status: [{st}]{d.status}[/{st}] ({d.status_label})", f"Stage: {d.stage_label} (holder: {d.holder_name})"]
    if d.bottleneck:
        b = d.bottleneck
        lines.append(f"Bottleneck: {b.reason} | waiting {b.hours_waiting}h"
                     + (f", limit {b.max_hours}h, overdue {b.overdue_hours}h" if b.max_hours else "")
                     + f" | action owner: {b.action_owner} | rule {b.rule_id}")
    lines.append(f"Promise: {d.promise.promised_date} -> {d.promise.state}")
    if d.seller_action:
        lines.append(f"Seller action: {d.seller_action}")
    if d.consumer_action:
        lines.append(f"Consumer action: {d.consumer_action}")
    if d.partner_ask:
        lines.append(f"Ask {d.partner_ask.partner_name}: {d.partner_ask.ask}")
    for f in d.flags:
        lines.append(f"Flag [{f.severity}] {f.code}: {f.message}")
    for u in d.unknowns:
        lines.append(f"Unknown {u.id}{' (must disclose)' if u.must_disclose else ''}: {u.text}")
    console.print(Panel("\n".join(lines), title="Diagnosis"))
    if args.facts:
        sheet = build_facts(d, ds)
        ft = Table(title="Fact sheet (what the agent sees)")
        for col in ("Id", "Vis", "Fact", "Evidence"):
            ft.add_column(col)
        for f in sheet.facts:
            ft.add_row(f.id, f.visibility, f.text, ", ".join(f.evidence) + (f" | {f.rule_id}" if f.rule_id else ""))
        console.print(ft)
    return 0


def cmd_chat(args) -> int:
    from .agent.respond import respond
    from .agent.router import Session
    from .agent import llm
    session = Session(sender=args.sender)
    mode = args.mode
    using = llm.name() if (mode == "llm" or (mode == "auto" and llm.available())) else "templates (offline)"
    console.print(Panel(f"Chatting as [bold]{args.sender}[/bold]. Replies written by: {using}.\n"
                        "Try: 'where is my order XS2003?'. Type 'drafts' to see all three drafts for the last answer, "
                        "'quit' to exit.", title="Xindus shipment assistant"))
    last = None
    while True:
        try:
            msg = console.input("[bold cyan]you> [/bold cyan]").strip()
        except (EOFError, KeyboardInterrupt):
            break
        if not msg:
            continue
        if msg.lower() in ("quit", "exit"):
            break
        if msg.lower() == "drafts" and last:
            for aud, dr in last.drafts.items():
                title = f"{aud} draft ({dr.source})" + (f" -> {dr.addressee}" if dr.addressee else "")
                console.print(Panel(dr.message, title=title))
            continue
        last = respond(msg, sender=args.sender, session=session, mode=mode)
        badge = {"llm": f"{llm.name()}, verified", "llm_retry": f"{llm.name()}, verified after retry",
                 "template": "template", "template_fallback": "template fallback", "fixed": "fixed reply"}[last.reply_source]
        console.print(Panel(last.reply, title=f"Xindus ({badge})", border_style="green"))
        if last.llm_error:
            console.print(f"[yellow]LLM unavailable: {last.llm_error}[/yellow]")
    return 0


def main(argv=None) -> int:
    p = argparse.ArgumentParser(prog="wismo", description="Xindus 'Where's my shipment?' prototype")
    sub = p.add_subparsers(dest="cmd", required=True)
    d = sub.add_parser("diagnose", help="Rebuild the timeline and diagnose a shipment")
    d.add_argument("shipment", nargs="?")
    d.add_argument("--all", action="store_true", help="Summary table of every shipment")
    d.add_argument("--facts", action="store_true", help="Also print the fact sheet the agent sees")
    d.set_defaults(func=cmd_diagnose)
    c = sub.add_parser("chat", help="Chat in the terminal")
    c.add_argument("--as", dest="sender", choices=["consumer", "seller"], default="consumer")
    c.add_argument("--mode", choices=["auto", "llm", "template"], default="auto")
    c.set_defaults(func=cmd_chat)
    args = p.parse_args(argv)
    if args.cmd == "diagnose" and not args.all and not args.shipment:
        p.error("give a shipment id or --all")
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
