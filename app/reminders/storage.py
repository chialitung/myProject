"""Reminder tables are co-located with the service DB, not with legacy project files."""

from __future__ import annotations

import json
import sqlite3
import uuid
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path

from .rules import MAIL_TIMEZONE, ReminderError, canonical, mask, policy, recipient_tag, signals

SCHEMA = """
CREATE TABLE IF NOT EXISTS notification_policies (
 project_id INTEGER PRIMARY KEY, version INTEGER NOT NULL, settings TEXT NOT NULL,
 enabled INTEGER NOT NULL DEFAULT 0, approved_at TEXT, approval TEXT, transport_id TEXT,
 paused_for TEXT, epoch INTEGER NOT NULL DEFAULT 0, last_scan TEXT
);
CREATE TABLE IF NOT EXISTS notification_recipients (
 project_id INTEGER NOT NULL, rid TEXT NOT NULL, email TEXT NOT NULL COLLATE NOCASE,
 scope TEXT NOT NULL, allow_titles INTEGER NOT NULL, active INTEGER NOT NULL, confirmed_at TEXT,
 PRIMARY KEY(project_id,rid), UNIQUE(project_id,email)
);
CREATE TABLE IF NOT EXISTS notification_cycles (
 project_id INTEGER NOT NULL, kind TEXT NOT NULL, entity TEXT NOT NULL, rule TEXT NOT NULL,
 signature TEXT, cycle INTEGER NOT NULL, anchor TEXT,
 PRIMARY KEY(project_id,kind,entity,rule)
);
CREATE TABLE IF NOT EXISTS mail_outbox (
 batch_id TEXT PRIMARY KEY, project_id INTEGER NOT NULL, rid TEXT NOT NULL, channel TEXT NOT NULL,
 business_date TEXT NOT NULL, message_id TEXT NOT NULL UNIQUE, status TEXT NOT NULL,
 attempts INTEGER NOT NULL DEFAULT 0, next_retry_at TEXT, lease_until TEXT, lease_token TEXT,
 accepted_at TEXT, shasum TEXT, reason TEXT, updated_at TEXT NOT NULL,
 UNIQUE(project_id,rid,business_date,channel),
 FOREIGN KEY(project_id,rid) REFERENCES notification_recipients(project_id,rid)
);
CREATE INDEX IF NOT EXISTS mail_ready ON mail_outbox(project_id,status,next_retry_at);
CREATE TABLE IF NOT EXISTS notification_events (
 project_id INTEGER NOT NULL, rid TEXT NOT NULL, kind TEXT NOT NULL, entity TEXT NOT NULL,
 rule TEXT NOT NULL, cycle INTEGER NOT NULL, window TEXT NOT NULL, batch_id TEXT NOT NULL,
 PRIMARY KEY(project_id,rid,kind,entity,rule,cycle,window),
 FOREIGN KEY(batch_id) REFERENCES mail_outbox(batch_id)
);
CREATE INDEX IF NOT EXISTS mail_batch_events ON notification_events(batch_id);
CREATE TABLE IF NOT EXISTS mail_attempts (
 id INTEGER PRIMARY KEY, batch_id TEXT NOT NULL REFERENCES mail_outbox(batch_id),
 happened_at TEXT NOT NULL, state TEXT NOT NULL, reason TEXT
);
"""


def stamp(now=None):
    return (now or datetime.now(UTC)).astimezone(UTC).isoformat(timespec="seconds")


@contextmanager
def connect(path, *, write=False):
    """Never create an empty board DB if its path/mount is wrong."""
    uri = Path(path).expanduser().resolve(strict=True).as_uri() + ("?mode=rw" if write else "?mode=ro")
    conn = sqlite3.connect(uri, uri=True, timeout=5, isolation_level=None)
    try:
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys=ON")
        conn.execute("BEGIN IMMEDIATE" if write else "BEGIN")
        yield conn
        conn.commit()
    finally:
        conn.close()


def installed(c):
    return bool(
        c.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='notification_policies'"
        ).fetchone()
    )


def setup(c):
    for stmt in SCHEMA.split(";"):
        if stmt.strip():
            c.execute(stmt)


def configure(db_path, settings, project_id=1):
    """Persist only non-secret rules and a fixed private allowlist. Always disarm."""
    p = policy(settings)
    with connect(db_path, write=True) as c:
        store_policy(c, p, project_id)


def store_policy(c, p, project_id):
    """Write a validated policy in the caller's transaction, always revoking approval."""
    from .plan_runner import plan_busy
    from .plans import pause_all

    if plan_busy(c):
        raise ReminderError("有邮件正在提交，请稍后再修改收件人。")
    pause_all(c, "recipients_changed")
    setup(c)
    recs = p["recipients"]
    rules = {k: v for k, v in p.items() if k != "recipients"}
    c.execute(
        """INSERT INTO notification_policies(project_id,version,settings)
        VALUES(?,1,?) ON CONFLICT(project_id) DO UPDATE SET version=version+1,
        settings=excluded.settings,enabled=0,approved_at=NULL,approval=NULL,transport_id=NULL,
        paused_for='config_changed',epoch=epoch+1""",
        (project_id, canonical(rules)),
    )
    c.execute(
        """UPDATE notification_recipients SET active=0,confirmed_at=NULL
                 WHERE project_id=?""",
        (project_id,),
    )
    for r in recs:
        c.execute(
            """INSERT INTO notification_recipients
            (project_id,rid,email,scope,allow_titles,active) VALUES(?,?,?,?,?,1)
            ON CONFLICT(project_id,email) DO UPDATE SET active=1,email=excluded.email,scope=excluded.scope,
            allow_titles=excluded.allow_titles""",
            (project_id, uuid.uuid4().hex, r["email"], canonical(r["kinds"]), r["allow_titles"]),
        )


def read_policy(c, project_id=1, timezone="UTC"):
    row = None
    if c is not None and installed(c):
        row = c.execute(
            "SELECT * FROM notification_policies WHERE project_id=?", (project_id,)
        ).fetchone()
    if row is None:
        return {
            "settings": policy({"timezone": timezone, "recipients": []}),
            "enabled": False,
            "version": 0,
            "epoch": 0,
            "last_scan": None,
            "paused_for": "unconfigured",
        }
    data = dict(row)
    settings = json.loads(row["settings"])
    targets = c.execute(
        """SELECT * FROM notification_recipients
        WHERE project_id=? AND active=1 ORDER BY rid""",
        (project_id,),
    ).fetchall()
    settings["recipients"] = [
        {"email": r["email"], "kinds": json.loads(r["scope"]), "allow_titles": bool(r["allow_titles"])}
        for r in targets
    ]
    data["settings"] = policy(settings)
    # Bind operator preview as well as delivery to the actual DB file. A copied
    # database must not accept a confirmation generated at a different location.
    path = Path(c.execute("PRAGMA database_list").fetchone()[2]).resolve(strict=True)
    st = path.stat()
    data["instance"] = (str(path), st.st_dev, st.st_ino)
    data["enabled"] = bool(
        row["enabled"] == 1
        and targets
        and row["approval"]
        and row["approved_at"]
        and row["transport_id"]
        and not row["paused_for"]
    )
    # Do not reinterpret an old approval in a new calendar. Reading a legacy
    # policy is side-effect free; only explicit reapproval stamps the new zone.
    if "schedule_timezone" not in settings and row["enabled"]:
        data.update(enabled=False, paused_for="mail_timezone_changed")
    for target, r in zip(data["settings"]["recipients"], targets):
        target["rid"] = r["rid"]
        if not r["confirmed_at"]:
            data["enabled"] = False
    return data


def pause(c, project_id, reason):
    c.execute(
        """UPDATE notification_policies SET enabled=0, approval=NULL, paused_for=?,
              epoch=epoch+1 WHERE project_id=?""",
        (reason, project_id),
    )


def disable(db_path, project_id=1):
    with connect(db_path, write=True) as c:
        if installed(c):
            pause(c, project_id, "manual")


def fetch_cycles(c, project_id):
    if c is None or not installed(c):
        return {}
    return {
        (r[0], r[1], r[2]): (r[3], r[4], r[5])
        for r in c.execute(
            """SELECT kind,entity,rule,signature,cycle,anchor FROM notification_cycles
           WHERE project_id=?""",
            (project_id,),
        )
    }


def refresh(c, project_id, board, business_day=None, reset=False):
    """Retain tombstones: a re-opened or re-created record starts a new cycle."""
    old = fetch_cycles(c, project_id)
    new = {key: sig for key, sig, record in signals(board)}
    changes = []
    for key in new.keys() | old.keys():
        sig = new.get(key)
        prior, count, anchor = old.get(key, (None, 0, None))
        if prior != sig or (reset and sig is not None):
            count += int(sig is not None)
            anchor = None
        if sig is not None and not anchor and business_day and key[2] == "missing":
            anchor = business_day.isoformat()
        if (sig, count, anchor) != old.get(key):
            old[key] = (sig, count, anchor)
            changes.append((project_id, *key, sig, count, anchor))
    c.executemany(
        """INSERT INTO notification_cycles VALUES(?,?,?,?,?,?,?)
           ON CONFLICT(project_id,kind,entity,rule) DO UPDATE SET
           signature=excluded.signature,cycle=excluded.cycle,anchor=excluded.anchor""",
        changes,
    )
    return old


def observe_change(conn, before, after, *, project_id=1, imported=False):
    """Core calls this within its write transaction; no side effects outside SQLite."""
    if (
        not installed(conn)
        or not conn.execute(
            "SELECT 1 FROM notification_policies WHERE project_id=?", (project_id,)
        ).fetchone()
    ):
        return
    if imported:
        pause(conn, project_id, "imported")
    else:
        conn.execute("UPDATE notification_policies SET epoch=epoch+1 WHERE project_id=?", (project_id,))
    refresh(conn, project_id, after, reset=imported)


def runs(db_path, project_id=1):
    with connect(db_path) as c:
        p = read_policy(c, project_id)
        result = {
            "enabled": p["enabled"],
            "last_scan": p["last_scan"],
            "timezone": MAIL_TIMEZONE,
            "paused_for": p["paused_for"],
            "runs": [],
            "count": 0,
            "unknown": 0,
        }
        if p["version"]:
            rows = c.execute(
                """SELECT o.batch_id,o.business_date,r.email,r.rid,o.status,o.attempts,
                         o.next_retry_at,o.accepted_at,o.message_id,o.reason
                  FROM mail_outbox o JOIN notification_recipients r
                  ON o.project_id=r.project_id AND o.rid=r.rid
                  WHERE o.project_id=? ORDER BY o.updated_at DESC,o.batch_id DESC LIMIT 100""",
                (project_id,),
            )
            for row in rows:
                item = dict(row)
                item["recipient"] = mask(item.pop("email"))
                item["recipient_tag"] = recipient_tag(item.pop("rid"))
                result["runs"].append(item)
            result["count"] = len(result["runs"])
            result["unknown"] = c.execute(
                """SELECT COUNT(*) FROM mail_outbox
                            WHERE project_id=? AND status='unknown'""",
                (project_id,),
            ).fetchone()[0]
        return result


def audit(c, batch, now, state, reason=None):
    c.execute(
        "INSERT INTO mail_attempts(batch_id,happened_at,state,reason) VALUES(?,?,?,?)",
        (batch, stamp(now), state, reason),
    )


def reconcile(db_path, batch_id, message_id, decision, project_id=1):
    """A human must check the relay logs. Never transmit anything from this operation."""
    if decision not in ("accepted", "not-delivered"):
        raise ReminderError("只接受 accepted 或 not-delivered")
    state = "accepted" if decision == "accepted" else "cancelled"
    now = datetime.now(UTC)
    with connect(db_path, write=True) as c:
        row = c.execute(
            """UPDATE mail_outbox SET status=?,reason='manual_review',updated_at=?,
                   accepted_at=? WHERE project_id=? AND batch_id=? AND message_id=? AND status='unknown'""",
            (
                state,
                stamp(now),
                stamp(now) if state == "accepted" else None,
                project_id,
                batch_id,
                message_id,
            ),
        )
        if row.rowcount != 1:
            raise ReminderError("批次、邮件标识或状态不符")
        if state == "cancelled":
            c.execute("DELETE FROM notification_events WHERE batch_id=?", (batch_id,))
            pause(c, project_id, "reconciled_not_delivered")
        audit(c, batch_id, now, state, "manual_review")
    return {"status": state}
