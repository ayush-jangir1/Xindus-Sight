"""Run the eval cases against the agent and score them.

    python evals/run_evals.py --mode template          # offline, free, deterministic
    python evals/run_evals.py --mode llm               # the LLM writes the replies (GEMMA_API_KEY or ANTHROPIC_API_KEY)
    python evals/run_evals.py --mode llm --case T03    # one case

Writes evals/reports/<timestamp>_<mode>.md and .json. Exit code 1 if any hard check fails.
"""
from __future__ import annotations

import argparse
import json
import sys
from dataclasses import asdict
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import yaml  # noqa: E402
from rich.console import Console  # noqa: E402
from rich.table import Table  # noqa: E402

from evals.scorers import score  # noqa: E402
from wismo.agent import llm  # noqa: E402
from wismo.agent.respond import respond  # noqa: E402
from wismo.agent.router import Session  # noqa: E402
from wismo.loader import Dataset  # noqa: E402

console = Console()


def run(mode: str, only: str | None) -> int:
    cases = yaml.safe_load((ROOT / "evals" / "cases.yaml").read_text(encoding="utf-8"))
    if only:
        cases = [c for c in cases if c["id"] in only.split(",")]
    if mode == "llm" and not llm.available():
        console.print("[red]--mode llm needs GEMMA_API_KEY or ANTHROPIC_API_KEY (in the environment or a .env file).[/red]")
        return 2
    ds = Dataset()  # Golden cases always use the original fixture clock and events.
    results = []
    for c in cases:
        session = Session(sender=c.get("sender", "consumer"))
        for h in c.get("history", []):
            respond(h, sender=session.sender, session=session, mode=mode, ds=ds)
        r = respond(c["message"], sender=session.sender, session=session, mode=mode, ds=ds)
        res = score(c, r, ds)
        res.llm_error = r.llm_error
        results.append(res)
        mark = "[green]PASS[/green]" if res.passed else "[red]FAIL[/red]"
        console.print(f"{mark} {c['id']} {c['name']}  [dim]({res.reply_source})[/dim]")

    # ---- summary table
    t = Table(title=f"Eval results ({mode} mode)")
    for col in ("Case", "Trap", "Result", "Soft", "Reply by", "Failed hard checks"):
        t.add_column(col, overflow="fold")
    for res in results:
        failed = [f"{c.name}{' (' + c.detail + ')' if c.detail else ''}" for c in res.checks if c.hard and not c.passed]
        t.add_row(res.case_id, "yes" if res.trap else "", "[green]PASS[/green]" if res.passed else "[red]FAIL[/red]",
                  f"{res.soft_score:.2f}", res.reply_source, "\n".join(failed) or "-")
    console.print(t)
    n, passed = len(results), sum(r.passed for r in results)
    traps = [r for r in results if r.trap]
    soft = sum(r.soft_score for r in results) / n if n else 0
    hard_checks = [c for r in results for c in r.checks if c.hard]
    console.print(f"[bold]Cases passed: {passed}/{n}[/bold] | traps passed: {sum(r.passed for r in traps)}/{len(traps)} | "
                  f"hard checks: {sum(c.passed for c in hard_checks)}/{len(hard_checks)} | soft score: {soft:.2f}")
    llm_errors = {r.case_id: r.llm_error for r in results if getattr(r, "llm_error", None)}
    if llm_errors:
        console.print(f"[yellow]LLM errors (template fallback used): {llm_errors}[/yellow]")

    # ---- reports
    out = ROOT / "evals" / "reports"
    out.mkdir(exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    summary = {"mode": mode, "model": f"{llm.name()} ({llm.model_name()})" if mode == "llm" else None, "cases": n, "passed": passed,
               "traps": len(traps), "traps_passed": sum(r.passed for r in traps), "soft_score": round(soft, 3),
               "hard_checks": len(hard_checks), "hard_checks_passed": sum(c.passed for c in hard_checks)}
    (out / f"{stamp}_{mode}.json").write_text(
        json.dumps({"summary": summary, "results": [asdict(r) for r in results]}, indent=2, default=str), encoding="utf-8")
    md = [f"# Eval report: {mode} mode", "",
          f"Run at {stamp}. Cases passed **{passed}/{n}**, traps passed **{summary['traps_passed']}/{len(traps)}**, "
          f"hard checks {summary['hard_checks_passed']}/{len(hard_checks)}, soft score {soft:.2f}.", "",
          "| Case | Trap | Result | Soft | Reply by |", "|---|---|---|---|---|"]
    for r in results:
        md.append(f"| {r.case_id} {r.name} | {'yes' if r.trap else ''} | {'PASS' if r.passed else 'FAIL'} | "
                  f"{r.soft_score:.2f} | {r.reply_source} |")
    md.append("")
    for r in results:
        md += [f"## {r.case_id}: {r.name}", "", f"**Reply** ({r.reply_source}):", "", f"> {r.reply}", ""]
        for c in r.checks:
            md.append(f"- {'✅' if c.passed else ('❌' if c.hard else '⚠️')} {c.name}{' (soft)' if not c.hard else ''}"
                      f"{': ' + c.detail if c.detail and not c.passed else ''}")
        md.append("")
    (out / f"{stamp}_{mode}.md").write_text("\n".join(md), encoding="utf-8")
    console.print(f"Report: evals/reports/{stamp}_{mode}.md")
    return 0 if passed == n else 1


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--mode", choices=["template", "llm"], default="template")
    p.add_argument("--case", help="comma-separated case ids")
    a = p.parse_args()
    sys.exit(run(a.mode, a.case))


if __name__ == "__main__":
    main()
