"""Beijing calendar scheduler for mail plans. No timer, SMTP or writes on GET or dry-run."""

from __future__ import annotations

import os
import sqlite3
import uuid
from datetime import UTC, datetime, timedelta

from . import plans
from .rules import MAIL_TIMEZONE, ReminderError, digest, mail_clock, mask, recipient_tag
from .smtp import Cancelled, DeliveryError, SmtpTransport
from .runner import _mail_day_bounds
from .storage import connect, installed as legacy_installed, read_policy, stamp

# Never duplicate an address, body or credential in a run record. Plan names are
# looked up only for display; deleted plans never release old delivery reservations.
SCHEMA = """
CREATE TABLE IF NOT EXISTS mail_plan_worker(
 id INTEGER PRIMARY KEY CHECK(id=1), last_scan TEXT NOT NULL, last_mode TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS mail_plan_jobs(
 batch_id TEXT PRIMARY KEY, plan_id TEXT NOT NULL, revision INTEGER NOT NULL,
 rid TEXT NOT NULL, mailbox TEXT NOT NULL, recipient TEXT NOT NULL, business_date TEXT NOT NULL,
 message_id TEXT NOT NULL UNIQUE, status TEXT NOT NULL, attempts INTEGER NOT NULL,
 next_retry_at TEXT, lease_token TEXT, lease_until TEXT,
 accepted_at TEXT, reason TEXT, updated_at TEXT NOT NULL,
 UNIQUE(plan_id,mailbox,business_date)
);
CREATE INDEX IF NOT EXISTS mail_plan_jobs_recent ON mail_plan_jobs(updated_at DESC);
CREATE INDEX IF NOT EXISTS mail_plan_jobs_status ON mail_plan_jobs(status,lease_until)
"""
REASONS = frozenset({
    "disabled", "credentials", "review_required", "envelope", "data_reply",
    "data_refused", "data_connection", "auth_or_tls", "certificate", "tls",
    "smtp_refused", "connection", "recheck", "writeback_failed", "unclassified",
})
DELAYS = (5, 15, 60)


def ensure(c):
    # executescript commits the enclosing transaction. Keep setup transactional.
    for stmt in SCHEMA.split(";"):
        if stmt.strip():
            c.execute(stmt)


def _exists(c):
    return bool(c.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name='mail_plan_jobs'"
    ).fetchone())


def plan_busy(c, plan_id=None):
    """A claimed job is still safely cancellable. A live DATA lease is not."""
    if not _exists(c):
        return False
    return bool(c.execute(
        """SELECT 1 FROM mail_plan_jobs WHERE status='sending' AND lease_until>?
           AND (? IS NULL OR plan_id=?) LIMIT 1""", (stamp(), plan_id, plan_id)
    ).fetchone())


def worker_status(c):
    """A recent scan is evidence of activity, not a promise of future uptime."""
    row = _exists(c) and c.execute(
        "SELECT last_scan,last_mode FROM mail_plan_worker WHERE id=1"
    ).fetchone()
    last, mode = row if row else (None, None)
    now = datetime.now(UTC)
    armed = mode == "send" and stamp(now - timedelta(minutes=10)) <= last <= stamp(now)
    return {"worker_armed": armed, "last_scan": last, "last_mode": mode}


def plan_runs(db_path):
    with connect(db_path) as c:
        result = dict(worker_status(c), timezone=MAIL_TIMEZONE, count=0, unknown=0, runs=[])
        if not _exists(c):
            return result
        names = {}
        for row in c.execute(
            """SELECT batch_id,plan_id,rid,business_date,recipient,status,attempts,
                      accepted_at,next_retry_at,updated_at,reason,message_id
               FROM mail_plan_jobs ORDER BY updated_at DESC,batch_id DESC LIMIT 100"""
        ):
            item = dict(row)
            pid = item["plan_id"]
            if pid not in names:
                plan = plans.get_plan(c, pid) if plans.installed(c) else None
                names[pid] = plan["name"] if plan else "已删除计划"
            item["plan_name"] = names[pid]
            item["recipient_tag"] = recipient_tag(item.pop("rid"))
            result["runs"].append(item)
        result["count"] = len(result["runs"])
        result["unknown"] = c.execute(
            "SELECT COUNT(*) FROM mail_plan_jobs WHERE status='unknown'"
        ).fetchone()[0]
        return result


def install(app, prefix, db_path):
    from fastapi import HTTPException

    @app.get(prefix + "/plan-runs")
    def read_runs(project_id: int):
        if project_id != 1:
            raise HTTPException(404, "项目不存在")
        return plan_runs(db_path)


def _sweep(c, now, day):
    # DATA may already have been accepted. Expiry is never proof of non-delivery.
    c.execute(
        """UPDATE mail_plan_jobs SET status='unknown',reason='lease_expired',
                  lease_until=NULL,lease_token=NULL,updated_at=?
           WHERE status='sending' AND lease_until<=?""",
        (stamp(now), stamp(now)),
    )
    c.execute(
        """UPDATE mail_plan_jobs SET status='expired',reason='day_closed',next_retry_at=NULL,
                  lease_until=NULL,lease_token=NULL,updated_at=?
           WHERE status IN ('claimed','retry_wait') AND business_date<?""",
        (stamp(now), day.isoformat()),
    )
    c.execute(
        """UPDATE mail_plan_jobs SET status='exhausted',reason='attempt_limit',
                  lease_until=NULL,lease_token=NULL,updated_at=?
           WHERE status='claimed' AND lease_until<=? AND attempts>=4""",
        (stamp(now), stamp(now)),
    )


def _due(plan, local):
    return (plan["enabled"] and local.isoweekday() in plan["weekdays"]
            and local.strftime("%H:%M") >= plan["time"])


def _mailbox(address):
    # A legacy subscription and an address book contact may have different local
    # IDs for the same mailbox. Never expose this join key outside SQLite.
    return digest(["plan-mailbox-v1", address.lower()])


def legacy_conflict(c, addresses, day):
    """Use inside legacy enable's transaction when switching back to the old mode."""
    if not _exists(c):
        return False
    wanted = {_mailbox(address) for address in addresses}
    return any(row[0] in wanted for row in c.execute(
        """SELECT mailbox FROM mail_plan_jobs WHERE status IN ('unknown','sending')
           OR (status='accepted' AND (business_date=? OR (accepted_at>=? AND accepted_at<?)))""",
        (day.isoformat(), *_mail_day_bounds(day)),
    ))


def _reserved(c, pid, target, day, now, revision):
    if legacy_installed(c) and c.execute(
        """SELECT 1 FROM mail_outbox o JOIN notification_recipients r
           ON o.project_id=r.project_id AND o.rid=r.rid
           WHERE o.project_id=1 AND r.email=? COLLATE NOCASE AND (
               o.status IN ('unknown','sending') OR
               (o.status='accepted' AND (o.business_date=? OR (o.accepted_at>=? AND o.accepted_at<?)))
           ) LIMIT 1""",
        (target["email"], day.isoformat(), *_mail_day_bounds(day)),
    ).fetchone():
        return True
    if not _exists(c):
        return False
    # One accepted delivery per plan, stable mailbox and Beijing day. An unknown
    # outcome blocks the plan/mailbox even on later days until manual review.
    return c.execute(
        """SELECT 1 FROM mail_plan_jobs WHERE plan_id=? AND mailbox=? AND (
               status IN ('unknown','sending') OR
               (status='accepted' AND accepted_at>=? AND accepted_at<?) OR
               (business_date=? AND (
                  status IN ('accepted','expired','exhausted') OR
                  (status='claimed' AND lease_until>?) OR
                  (status='paused' AND revision=?) OR
                  (status='retry_wait' AND next_retry_at>?)
               ))) LIMIT 1""",
        (pid, _mailbox(target["email"]), *_mail_day_bounds(day), day.isoformat(), stamp(now), revision, stamp(now)),
    ).fetchone() is not None


def _claim(c, plan, recipient, day, now):
    pid, rid = plan["id"], recipient["rid"]
    if _reserved(c, pid, recipient, day, now, plan["revision"]):
        return None
    batch, token = uuid.uuid4().hex, uuid.uuid4().hex
    job = c.execute(
        """INSERT INTO mail_plan_jobs(batch_id,plan_id,revision,rid,mailbox,recipient,business_date,
                     message_id,status,attempts,lease_token,lease_until,updated_at)
           VALUES(?,?,?,?,?,?,?,?,'claimed',1,?,?,?)
           ON CONFLICT(plan_id,mailbox,business_date) DO UPDATE SET
               rid=excluded.rid,recipient=excluded.recipient,
               revision=excluded.revision,status='claimed',
               attempts=CASE WHEN revision=excluded.revision THEN attempts+1 ELSE 1 END,
               lease_token=excluded.lease_token,lease_until=excluded.lease_until,
               updated_at=excluded.updated_at,next_retry_at=NULL,reason=NULL
           WHERE (attempts<4 OR revision<>excluded.revision)
             AND status IN ('claimed','cancelled','retry_wait','paused')
           RETURNING batch_id,message_id,attempts""",
        (batch, pid, plan["revision"], rid, _mailbox(recipient["email"]), mask(recipient["email"]), day.isoformat(),
         f"<{batch}@plan.tm-board.invalid>", token, stamp(now + timedelta(minutes=3)), stamp(now)),
    ).fetchone()
    return dict(job, token=token) if job else None


def _valid(c, plan, target, transport, day, now):
    current = plans.get_plan(c, plan["id"])
    local = mail_clock(now)
    return (
        current and current["revision"] == plan["revision"]
        and _due(current, local) and local.date() == day
        and os.getenv("TM_BOARD_MAIL_SEND") == "1"
        and not read_policy(c)["enabled"]
        and plans.approved(c, current, transport)
        and target in plans.destinations(c, current)
    )


def _message(plan, board, day, target):
    return plans.render(plan, board, day, target["allow_titles"], target.get("kinds"))


def _prepare(path, load, plan, target, transport, day, job, fixed_now):
    # After RCPT, before DATA, lock changes during the final snapshot + lease.
    # No SMTP operation runs within a SQLite writer transaction.
    with connect(path, write=True) as c:
        now = fixed_now or datetime.now(UTC)
        if not _valid(c, plan, target, transport, day, now):
            raise Cancelled()
        msg = _message(plan, load(1)["data"], day, target)
        now = fixed_now or datetime.now(UTC)
        if not msg["count"] or mail_clock(now).date() != day:
            raise Cancelled()
        changed = c.execute(
            """UPDATE mail_plan_jobs SET status='sending',updated_at=?,lease_until=?
               WHERE batch_id=? AND lease_token=? AND status='claimed' AND lease_until>?""",
            (stamp(now), stamp(now + timedelta(minutes=5)), job["batch_id"], job["token"], stamp(now)),
        )
        if changed.rowcount != 1:
            raise Cancelled()
        return {"subject": msg["subject"], "body": msg["body"]}


def _finish(path, job, verdict, reason, now):
    with connect(path, write=True) as c:
        key = (job["batch_id"], job["token"])
        row = c.execute(
            "SELECT * FROM mail_plan_jobs WHERE batch_id=? AND lease_token=?", key
        ).fetchone()
        if not row:
            return "lease_lost"
        accepted, retry = None, None
        if verdict == "accepted" and row["status"] == "sending":
            state, accepted = "accepted", stamp(now)
        elif verdict == "cancelled" and row["status"] == "claimed":
            state = "cancelled"
        elif verdict in ("fatal", "permanent"):
            state = "paused"
            saved = plans.get_plan(c, row["plan_id"])
            if saved and saved["enabled"] and saved["revision"] == row["revision"]:
                plans.pause_plan(c, row["plan_id"], reason)
        elif verdict == "retry":
            if row["attempts"] > len(DELAYS):
                state = "exhausted"
            else:
                later = now + timedelta(minutes=DELAYS[row["attempts"] - 1])
                if mail_clock(later).date().isoformat() != row["business_date"]:
                    state, reason = "expired", "day_closed"
                else:
                    state, retry = "retry_wait", stamp(later)
        else:
            state = "unknown"
        c.execute(
            """UPDATE mail_plan_jobs SET status=?,reason=?,updated_at=?,accepted_at=?,
                      next_retry_at=?,lease_token=NULL,lease_until=NULL
               WHERE batch_id=? AND lease_token=?""",
            (state, reason, stamp(now), accepted, retry, *key),
        )
        return state


def reconcile_plan(path, batch_id, message_id, decision):
    """Operator only. Check both identifiers, never send mail here."""
    if decision not in ("accepted", "not-delivered"):
        raise ReminderError("只接受 accepted 或 not-delivered")
    accepted = decision == "accepted"
    state = "accepted" if accepted else "cancelled"
    with connect(path, write=True) as c:
        row = _exists(c) and c.execute(
            """UPDATE mail_plan_jobs SET status=?,reason='manual_review',updated_at=?,accepted_at=?
               WHERE batch_id=? AND message_id=? AND status='unknown' RETURNING plan_id""",
            (state, stamp(), stamp() if accepted else None, batch_id, message_id),
        ).fetchone()
        if not row:
            raise ReminderError("批次、邮件标识或状态不符")
        if not accepted and plans.installed(c) and plans.get_plan(c, row[0]):
            plans.pause_plan(c, row[0], "reconciled_not_delivered")
    return {"status": state}


def _deliver(path, load, plan, target, relay, day, job, fixed_now):
    def prepare():
        return _prepare(path, load, plan, target, relay, day, job, fixed_now)

    try:
        relay.deliver(target["email"], job["message_id"], prepare)
        verdict, reason = "accepted", None
    except Cancelled:
        verdict, reason = "cancelled", "recheck"
    except DeliveryError as exc:
        verdict = exc.category
        reason = exc.reason if exc.reason in REASONS else "unclassified"
    except Exception:
        # Never persist untrusted exception text, addresses, bodies or passwords.
        verdict, reason = "unknown", "unclassified"
    now = fixed_now or datetime.now(UTC)
    try:
        state = _finish(path, job, verdict, reason, now)
    except (sqlite3.Error, OSError):
        # If this second write fails too, the sending lease expires to unknown.
        reason = "writeback_failed"
        state = _finish(path, job, "unknown", reason, now)
    return {"batch_id": job["batch_id"], "status": state, "reason": reason}


def tick_plans(db_path, load_board, *, dry_run=True, now=None, transport=None):
    """Single pass. Actual delivery requires both --send and TM_BOARD_MAIL_SEND=1."""
    instant = now or datetime.now(UTC)
    local = mail_clock(instant)
    day = local.date()
    instant = instant.astimezone(UTC)
    frozen = instant if now is not None else None
    result = {"status": "dry_run" if dry_run else "scanned", "timezone": MAIL_TIMEZONE,
              "business_date": day.isoformat(), "active": 0, "due": 0, "count": 0, "results": []}
    if not dry_run and os.getenv("TM_BOARD_MAIL_SEND") != "1":
        return dict(result, status="disarmed")
    with connect(db_path, write=not dry_run) as c:
        if read_policy(c)["enabled"]:
            return dict(result, status="legacy_active")
        if not dry_run:
            ensure(c)
            _sweep(c, instant, day)
            c.execute("INSERT OR REPLACE INTO mail_plan_worker VALUES(1,?,'send')", (stamp(instant),))
        active = plans.active_plans(c) if plans.installed(c) else []
        result["active"] = len(active)
        due = [p for p in active if _due(p, local)]
        result["due"] = len(due)
        if not due:
            return result
        if not dry_run and transport is None:
            try:
                transport = SmtpTransport()
            except ReminderError:
                plans.pause_all(c, "review_required")
                return dict(result, status="review_required")
        queue = []
        for plan in due:
            if not dry_run and not plans.approved(c, plan, transport):
                plans.pause_plan(c, plan["id"], "review_required")
                result["status"] = "review_required"
                continue
            for target in plans.destinations(c, plan):
                if _reserved(c, plan["id"], target, day, instant, plan["revision"]):
                    continue
                queue.append((plan, target))
    if not queue:
        return result
    board = load_board(1)["data"]
    # Scope determines the candidate set. Re-render the latest board inside
    # _prepare; do not cache a body for transport or log any candidate text.
    counts = {}
    for plan, target in queue:
        scope = plan["id"], target["allow_titles"], tuple(target.get("kinds") or ())
        if scope not in counts:
            counts[scope] = _message(plan, board, day, target)["count"]
        if not counts[scope]:
            continue
        result["count"] += 1
        if dry_run:
            continue
        with connect(db_path, write=True) as c:
            clock = frozen or datetime.now(UTC)
            if not _valid(c, plan, target, transport, day, clock):
                continue
            job = _claim(c, plan, target, day, clock)
        if job:
            result["results"].append(_deliver(
                db_path, load_board, plan, target, transport, day, job, frozen
            ))
    return result

