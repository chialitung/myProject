"""One-shot reminder worker. All external I/O happens outside SQLite transactions."""

from __future__ import annotations

import hmac
import os
import sqlite3
import uuid
from contextlib import nullcontext
from datetime import UTC, datetime, time, timedelta

from .rules import (
    MAIL_TIMEZONE,
    ReminderError,
    canonical,
    digest,
    hits,
    in_window,
    mail_clock,
    mask,
    parse_day,
    recipient_tag,
    summarize,
    zone,
)
from .smtp import Cancelled, DeliveryError, SmtpTransport
from .storage import audit, connect, fetch_cycles, pause, read_policy, refresh, stamp


def preview(board, business_date=None, *, timezone="UTC", db_path=None, project_id=1):
    """Local preview of rule hits, independent of delivery history. No claims or SMTP."""
    day = parse_day(business_date) if business_date is not None else mail_clock().date()
    with connect(db_path) if db_path else nullcontext(None) as c:
        p = read_policy(c, project_id, timezone)
        rules = p["settings"]
        candidates = list(hits(board, day, rules, fetch_cycles(c, project_id)))
        targets, summaries = [], {}
        for r in rules["recipients"]:
            scope = tuple(r["kinds"]), r["allow_titles"]
            if scope not in summaries:
                summaries[scope] = summarize(
                    (h for h in candidates if h.kind in r["kinds"]), day, r["allow_titles"]
                )
            group = summaries[scope]
            targets.append(
                {
                    "recipient": mask(r["email"]),
                    "recipient_tag": recipient_tag(r["rid"]),
                    "kinds": r["kinds"],
                    "allow_titles": r["allow_titles"],
                    "count": group["count"],
                    "body": group["body"],
                }
            )
        return {
            "business_date": day.isoformat(),
            "timezone": MAIL_TIMEZONE,
            "project_timezone": timezone,
            "schedule": {k: rules[k] for k in ("weekdays", "start", "end")},
            "enabled": p["enabled"] and timezone == rules["timezone"],
            "paused_for": p["paused_for"] if timezone == rules["timezone"] else "timezone_changed",
            "recipients": [r["recipient"] for r in targets],
            "recipient_previews": targets,
            "rule_version": p["version"],
            "preview_only": True,
            **summarize(candidates, day),
        }


def approval_digest(p, snapshot, day, transport):
    if not p["settings"]["recipients"]:
        raise ReminderError("请先配置并核对收件人名单")
    if p["settings"]["timezone"] != snapshot["timezone"]:
        raise ReminderError("项目时区已变更，请重新保存邮件规则")
    return digest(
        [
            p["instance"],
            p["version"],
            p["epoch"],
            p["settings"],
            snapshot["data"],
            snapshot["revision"],
            day.isoformat(),
            transport.identity,
        ]
    )


def _bound_transport(p, transport):
    return digest([*p["instance"], transport.identity, p["settings"]])


def _still_approved(current, approved, transport):
    return (
        current["enabled"]
        and current["epoch"] == approved["epoch"]
        and current["version"] == approved["version"]
        and current["approval"] == approved["approval"]
        and current["transport_id"] == approved["transport_id"] == _bound_transport(current, transport)
    )


def enable(db_path, snapshot, confirm, transport, project_id=1, now=None):
    from .plan_runner import legacy_conflict
    from .plans import has_active

    day = mail_clock(now).date()
    with connect(db_path, write=True) as c:
        if project_id == 1 and has_active(c):
            raise ReminderError("已有启用的发送计划，请先暂停全部计划再核准旧规则")
        p = read_policy(c, project_id)
        if project_id == 1 and legacy_conflict(c, [r["email"] for r in p["settings"]["recipients"]], day):
            raise ReminderError("同一收件人今天已有计划邮件，或仍有投递结果待核对，暂不能核准旧规则")
        proof = approval_digest(p, snapshot, day, transport)
        if (
            not isinstance(confirm, str)
            or not confirm.isascii()
            or not hmac.compare_digest(proof, confirm)
        ):
            raise ReminderError("审批校验失败，请重新核对今天的预览")
        approved = stamp(now)
        # Persist the policy marker only at an explicit, fresh approval. The marker
        # is part of both approval_digest and _bound_transport, unlike old policies.
        saved = canonical({k: v for k, v in p["settings"].items() if k != "recipients"})
        c.execute(
            """UPDATE notification_policies SET settings=?,enabled=1,approved_at=?,approval=?,
                  transport_id=?,paused_for=NULL,epoch=epoch+1 WHERE project_id=?""",
            (saved, approved, proof, _bound_transport(p, transport), project_id),
        )
        c.execute(
            """UPDATE notification_recipients SET confirmed_at=?
                  WHERE project_id=? AND active=1""",
            (approved, project_id),
        )
        # Operator re-approval after a definitive refusal can release that mailbox, not an unknown.
        c.execute(
            """UPDATE mail_outbox SET status='cancelled',reason='reapproved',attempts=0
                  WHERE project_id=? AND status='paused'""",
            (project_id,),
        )
        refresh(c, project_id, snapshot["data"])


def _pending(c, project_id, target, candidates):
    sent = {
        tuple(row)
        for row in c.execute(
            """SELECT kind,entity,rule,cycle,window
                    FROM notification_events WHERE project_id=? AND rid=?""",
            (project_id, target["rid"]),
        )
    }
    return [h for h in candidates if h.kind in target["kinds"] and h.key not in sent]


def _sweep(c, project_id, day, now):
    # Sending may have succeeded remotely. Retain reservations and quarantine that mailbox.
    stale = c.execute(
        """SELECT batch_id FROM mail_outbox WHERE project_id=? AND status='sending'
              AND lease_until<=?""",
        (project_id, stamp(now)),
    ).fetchall()
    for row in stale:
        c.execute(
            """UPDATE mail_outbox SET status='unknown',reason='lease_expired',updated_at=?,
                  lease_until=NULL,lease_token=NULL WHERE batch_id=?""",
            (stamp(now), row[0]),
        )
        audit(c, row[0], now, "unknown", "lease_expired")
    c.execute(
        """UPDATE mail_outbox SET status='expired',reason='day_closed',
              lease_until=NULL,lease_token=NULL,next_retry_at=NULL,updated_at=?
              WHERE project_id=? AND business_date<? AND status IN ('pending','retry_wait','claimed')""",
        (stamp(now), project_id, day.isoformat()),
    )

    c.execute(
        """UPDATE mail_outbox SET status='exhausted',reason='attempt_limit',
              lease_until=NULL,lease_token=NULL,updated_at=?
              WHERE project_id=? AND attempts>=4 AND
              ((status='claimed' AND lease_until<=?) OR status IN ('retry_wait','cancelled'))""",
        (stamp(now), project_id, stamp(now)),
    )


def _mail_day_bounds(day):
    # An older ledger can label the same instant with a different business date.
    # Preserve that label and also guard the actual accepted instant in Beijing.
    midnight = datetime.combine(day, time.min, zone(MAIL_TIMEZONE))
    return stamp(midnight), stamp(midnight + timedelta(days=1))


def _eligible(c, project_id, day, now, targets):
    # Fast path for repeated ticks. This is only a filter: _claim still arbitrates
    # races transactionally and _prepare rechecks current policy and records.
    blocked = {
        row[0]
        for row in c.execute(
            """SELECT rid FROM mail_outbox WHERE project_id=? AND (
                 status IN ('unknown','sending','paused') OR
                 (status='accepted' AND accepted_at>=? AND accepted_at<?) OR
                 (business_date=? AND (status IN ('accepted','exhausted','expired') OR
                     (status='retry_wait' AND next_retry_at>?) OR
                     (status='claimed' AND lease_until>?))))""",
            (project_id, *_mail_day_bounds(day), day.isoformat(), stamp(now), stamp(now)),
        )
    }
    return [r for r in targets if r["rid"] not in blocked]


def _claim(c, project_id, target, day, now):
    rid = target["rid"]
    if c.execute(
        """SELECT 1 FROM mail_outbox WHERE project_id=? AND rid=?
                 AND (status IN ('unknown','sending','paused')
                      OR (status='accepted' AND accepted_at>=? AND accepted_at<?))""",
        (project_id, rid, *_mail_day_bounds(day)),
    ).fetchone():
        return None
    batch_id = uuid.uuid4().hex
    c.execute(
        """INSERT INTO mail_outbox
                 (batch_id,project_id,rid,channel,business_date,message_id,status,updated_at)
                 VALUES(?,?,?,'smtp',?,?,'pending',?)
                 ON CONFLICT(project_id,rid,business_date,channel) DO NOTHING""",
        (batch_id, project_id, rid, day.isoformat(), f"<{batch_id}@tm-board.invalid>", stamp(now)),
    )
    token = uuid.uuid4().hex
    out = c.execute(
        """UPDATE mail_outbox SET status='claimed',lease_until=?,lease_token=?,
                   attempts=attempts+1,updated_at=?,next_retry_at=NULL,reason=NULL
                   WHERE project_id=? AND rid=? AND business_date=? AND channel='smtp'
                   AND attempts<4 AND (status IN ('pending','cancelled') OR
                   (status='retry_wait' AND next_retry_at<=?) OR (status='claimed' AND lease_until<=?))
                   RETURNING batch_id,message_id,attempts""",
        (
            stamp(now + timedelta(minutes=3)),
            token,
            stamp(now),
            project_id,
            rid,
            day.isoformat(),
            stamp(now),
            stamp(now),
        ),
    ).fetchone()
    if out is not None:
        audit(c, out[0], now, "claimed")
        return dict(out, token=token)


def _prepare(db_path, project_id, target, p, snapshot, claim, now, day, transport):
    local = mail_clock(now)
    with connect(db_path, write=True) as c:
        current = read_policy(c, project_id)
        if (
            not _still_approved(current, p, transport)
            or local.date() != day
            or not in_window(current["settings"], local)
        ):
            raise Cancelled()
        candidates = hits(snapshot["data"], day, current["settings"], fetch_cycles(c, project_id))
        pending = _pending(c, project_id, target, candidates)
        if not pending:
            raise Cancelled()
        message = summarize(pending, day, target["allow_titles"])
        batch = claim["batch_id"]
        lease = c.execute(
            """UPDATE mail_outbox SET status='sending',lease_until=?,shasum=?,updated_at=?
                  WHERE batch_id=? AND lease_token=? AND status='claimed' AND lease_until>?""",
            (
                stamp(now + timedelta(minutes=5)),
                digest(message["body"]),
                stamp(now),
                batch,
                claim["token"],
                stamp(now),
            ),
        )
        if lease.rowcount != 1:
            raise Cancelled()
        c.executemany(
            "INSERT INTO notification_events VALUES(?,?,?,?,?,?,?,?)",
            [(project_id, target["rid"], *h.key, batch) for h in pending],
        )
        audit(c, batch, now, "sending")
    return {"subject": message["subject"], "body": message["body"]}


def _finish(db_path, project_id, claim, verdict, reason, now):
    with connect(db_path, write=True) as c:
        batch, token = claim["batch_id"], claim["token"]
        owner = c.execute(
            """SELECT status FROM mail_outbox WHERE batch_id=? AND lease_token=?
                    AND status IN ('sending','claimed')""",
            (batch, token),
        ).fetchone()
        if owner is None:
            return "lease_lost"
        accepted, retry = None, None
        if verdict == "accepted" and owner[0] == "sending":
            state, accepted = "accepted", stamp(now)
        elif verdict in ("fatal", "permanent"):
            state = "paused"
            if verdict == "fatal":
                pause(c, project_id, reason)
        elif verdict == "retry":
            i = claim["attempts"] - 1
            if i >= 3:
                state = "exhausted"
            else:
                state = "retry_wait"
                retry = stamp(now + timedelta(minutes=[5, 15, 60][i]))
        elif verdict == "cancelled" and owner[0] == "claimed":
            state = "cancelled"
        else:
            state = "unknown"
        if state not in ("unknown", "accepted"):
            c.execute("DELETE FROM notification_events WHERE batch_id=?", (batch,))
        c.execute(
            """UPDATE mail_outbox SET status=?,reason=?,lease_token=NULL,lease_until=NULL,
                  next_retry_at=?,accepted_at=?,updated_at=? WHERE batch_id=?""",
            (state, reason, retry, accepted, stamp(now), batch),
        )
        audit(c, batch, now, state, reason)
        return state


def tick(db_path, load_board, *, project_id=1, dry_run=True, now=None, transport=None):
    """Scan one project. A supplied transport is for isolated in-process tests only."""
    instant = now or datetime.now(UTC)
    local = mail_clock(instant)
    if dry_run:
        s = load_board(project_id)
        return preview(
            s["data"],
            local.date().isoformat(),
            timezone=s["timezone"],
            db_path=db_path,
            project_id=project_id,
        )
    with connect(db_path) as c:
        p = read_policy(c, project_id)
    if not p["enabled"] or not p["settings"]["recipients"]:
        return {"status": "disabled", "results": []}
    with connect(db_path, write=True) as c:
        _sweep(c, project_id, local.date(), instant)
        c.execute(
            "UPDATE notification_policies SET last_scan=? WHERE project_id=?",
            (stamp(instant), project_id),
        )
        targets = _eligible(c, project_id, local.date(), instant, p["settings"]["recipients"])
    if not in_window(p["settings"], local):
        return {"status": "outside_window", "results": []}
    if transport is None:
        if os.getenv("TM_BOARD_MAIL_SEND") != "1":
            return {"status": "disarmed", "results": []}
        transport = SmtpTransport()
    if _bound_transport(p, transport) != p["transport_id"]:
        with connect(db_path, write=True) as c:
            if read_policy(c, project_id)["epoch"] == p["epoch"]:
                pause(c, project_id, "review_required")
        return {"status": "review_required", "results": []}
    scanned = {"status": "scanned", "results": []}
    if not targets:
        return scanned
    snapshot = load_board(project_id)
    with connect(db_path, write=True) as c:
        current = read_policy(c, project_id)
        if not _still_approved(current, p, transport):
            return scanned
        if snapshot["timezone"] != p["settings"]["timezone"]:
            pause(c, project_id, "timezone_changed")
            return scanned
        cycles = refresh(c, project_id, snapshot["data"], local.date())
    candidates = list(hits(snapshot["data"], local.date(), p["settings"], cycles))
    if not candidates:
        return scanned
    for target in targets:
        clock = now or datetime.now(UTC)
        wall = mail_clock(clock)
        if wall.date() != local.date() or not in_window(p["settings"], wall):
            break
        with connect(db_path, write=True) as c:
            current = read_policy(c, project_id)
            if not _still_approved(current, p, transport):
                break
            if not _pending(c, project_id, target, candidates):
                continue
            claim = _claim(c, project_id, target, local.date(), clock)
        if not claim:
            continue

        def prepare(target=target, claim=claim):
            current_snapshot = load_board(project_id)
            if current_snapshot["timezone"] != p["settings"]["timezone"]:
                raise Cancelled()
            return _prepare(
                db_path,
                project_id,
                target,
                p,
                current_snapshot,
                claim,
                now or datetime.now(UTC),
                local.date(),
                transport,
            )

        try:
            transport.deliver(target["email"], claim["message_id"], prepare)
            verdict, reason = "accepted", None
        except Cancelled:
            verdict, reason = "cancelled", "recheck"
        except DeliveryError as exc:
            verdict, reason = exc.category, exc.reason
        except Exception:  # noqa: BLE001 - lost SMTP outcome must stay quarantined
            # No exception text or private payload is written. A human must check the relay.
            verdict, reason = "unknown", "unclassified"
        try:
            result = _finish(db_path, project_id, claim, verdict, reason, now or datetime.now(UTC))
        except (sqlite3.Error, OSError):
            # A local write can fail *after* SMTP accepted DATA. Never release
            # the reserved events even when the failure was only transient.
            # If this write also fails, the sending lease is swept to unknown.
            reason = "writeback_failed"
            result = _finish(db_path, project_id, claim, "unknown", reason, now or datetime.now(UTC))
        scanned["results"].append({"batch_id": claim["batch_id"], "status": result, "reason": reason})
    return scanned
