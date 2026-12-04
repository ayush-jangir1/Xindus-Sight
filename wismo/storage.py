"""Local demo state. Scoped transactions keep scan, approval and replay consistent."""
import hashlib
import json
import os
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path


def path():
    return Path(os.getenv("WISMO_DB") or Path(__file__).resolve().parents[1] / ".wismo" / "demo.sqlite3")


def now():
    return datetime.now(timezone.utc).isoformat()


@contextmanager
def database(*, write=False):
    file = path()
    file.parent.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(file, timeout=15)
    db.row_factory = sqlite3.Row
    try:
        db.executescript("""
            CREATE TABLE IF NOT EXISTS partner_events (
                seq INTEGER PRIMARY KEY, id TEXT UNIQUE, sid TEXT, payload TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS notices (
                id TEXT PRIMARY KEY, sid TEXT, revision INTEGER, status TEXT, priority INTEGER,
                payload TEXT NOT NULL, updated TEXT NOT NULL);
            CREATE INDEX IF NOT EXISTS notices_by_order ON notices(sid);
            CREATE TABLE IF NOT EXISTS conversations (
                session TEXT PRIMARY KEY, scope TEXT, payload TEXT NOT NULL);
        """)
        db.execute("BEGIN IMMEDIATE" if write else "BEGIN")
        yield db
        db.commit()
    finally:
        db.close()


def event_rows():
    if not path().exists():
        return []
    with database() as db:
        return list(db.execute("SELECT seq, payload FROM partner_events ORDER BY seq"))


def save_event(event):
    payload = event.model_dump_json()
    with database(write=True) as db:
        old = db.execute("SELECT payload FROM partner_events WHERE id=?", (event.event_id,)).fetchone()
        if old:
            if json.loads(old[0]) != json.loads(payload):
                raise ValueError("That event ID already belongs to a different report.")
            return False
        db.execute("INSERT INTO partner_events(id,sid,payload) VALUES (?,?,?)",
                   (event.event_id, event.shipment_id, payload))
    return True


def notice_id(sid, spec, diagnosis):
    # One case per issue, recipient and action. Replays keep the operator decision.
    ident = [sid, spec["type"], spec["recipient"].model_dump(), spec["evidence"], spec["rule_id"],
             diagnosis.status, diagnosis.promise.state, diagnosis.seller_action, spec.get("held_reason"),
             diagnosis.holder_feed_synced_at.isoformat() if diagnosis.status == "DATA_STALE"
             and diagnosis.holder_feed_synced_at else None]
    digest = hashlib.sha256(json.dumps(ident, sort_keys=True).encode()).hexdigest()[:20]
    return f"{sid}-{spec['type']}-{digest}"


def current_ids(sid):
    with database() as db:
        return {r[0] for r in db.execute("SELECT id FROM notices WHERE sid=? AND status != 'resolved'", (sid,))}


def reconcile(sid, revision, active, prepared):
    """Commit all new/obsolete actions for a shipment together; decline a stale scan."""
    from .ops_agent import PRIORITY_RANK
    with database(write=True) as db:
        current = db.execute("SELECT COALESCE(MAX(seq),0) FROM partner_events WHERE sid=?", (sid,)).fetchone()[0]
        if current != revision:
            raise ValueError("New evidence arrived during this scan. Run the scan again.")
        stamp = now()
        for r in db.execute("SELECT id,status FROM notices WHERE sid=?", (sid,)).fetchall():
            if r["id"] in active:
                db.execute("UPDATE notices SET revision=? WHERE id=?", (revision, r["id"]))
            elif r["status"] in ("held", "pending"):
                db.execute("UPDATE notices SET status='resolved',updated=? WHERE id=?", (stamp, r["id"]))
        created = 0
        for item in prepared:
            cur = db.execute("""INSERT INTO notices VALUES(?,?,?,?,?,?,?)
                ON CONFLICT(id) DO UPDATE SET revision=excluded.revision,status=excluded.status,
                payload=excluded.payload,updated=excluded.updated WHERE notices.status='resolved'""",
                (item.id, sid, revision, item.status, PRIORITY_RANK[item.priority], item.model_dump_json(), stamp))
            created += cur.rowcount
    return created


def inbox():
    with database() as db:
        rows = db.execute("""SELECT * FROM notices ORDER BY CASE status
            WHEN 'pending' THEN 0 WHEN 'held' THEN 1 ELSE 2 END, priority,sid,id""")
        return [json.loads(r["payload"]) | {"status": r["status"], "updated_at": r["updated"]} for r in rows]


def decide(aid, decision):
    target = {"approve": "approved", "dismiss": "dismissed"}[decision]
    with database(write=True) as db:
        row = db.execute("SELECT * FROM notices WHERE id=?", (aid,)).fetchone()
        if not row:
            raise KeyError(aid)
        latest = db.execute("SELECT COALESCE(MAX(seq),0) FROM partner_events WHERE sid=?", (row["sid"],)).fetchone()[0]
        if row["revision"] != latest:
            raise ValueError("New shipment evidence requires a rescan.")
        if row["status"] == target:
            return target
        allowed = ("pending",) if decision == "approve" else ("pending", "held")
        if row["status"] not in allowed:
            raise ValueError(f"A {row['status']} notice cannot be {target}.")
        item = json.loads(row["payload"])
        if decision == "approve" and item["violations"]:
            raise ValueError("Draft has unresolved verification errors.")
        item["history"].append("Approved for the demo outbox" if decision == "approve" else "Dismissed by operator")
        db.execute("UPDATE notices SET status=?,payload=?,updated=? WHERE id=?",
                   (target, json.dumps(item), now(), aid))
        return target
