"""Report run, slot, artifact, proof, EML export and one-shot send services."""

from __future__ import annotations

import hashlib
import json
import threading
import uuid
from datetime import UTC, datetime
from email.policy import SMTP as SMTP_POLICY
from pathlib import Path

from app.domain_common import field_error, valid_date
from app.errors import AppError
from app.modules.reports.application.facts import build_facts
from app.modules.reports.application.narrative import PROMPT_VERSION, generate_narratives
from app.modules.reports.application.proof import issue_proof, verify_proof
from app.modules.reports.application.render import render_report_html
from app.modules.reports.domain.facts import (
    SLOT_DEFINITIONS,
    build_slot_facts,
    canonical_json,
    compute_scope_hash,
)
from app.platform.config import paths_for_db
from app.platform.db import engine
from app.platform.fs.atomic import atomic_write
from app.platform.mail.mailer import (
    build_email_message,
    call_mailer,
    classify_smtp_error,
    load_smtp_config,
    normalize_recipients,
    recipients_hash,
    resolve_mailer,
    smtp_policy_hash,
)
from app.platform.sandbox import ensure_writable, resolve_checked
from app.platform.security.concurrency import parse_if_match, verify_if_match
from app.platform.security.idempotency import hash_request_body, lookup, store

RUN_STATUSES = ("draft", "generating", "ready", "failed", "finalized")


def _now_iso() -> str:
    return datetime.now(UTC).isoformat()


def _sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _run_public(row) -> dict:
    return {
        "id": row["id"],
        "report_date": row["report_date"],
        "scope_hash": row["scope_hash"],
        "status": row["status"],
        "quality_review": row["quality_review"],
        "model": row["model"],
        "prompt_version": row["prompt_version"],
        "revision": int(row["revision"]),
        "created_at": row["created_at"],
        "updated_at": row["updated_at"],
    }


def _slot_public(row) -> dict:
    out = dict(row)
    out["edited_by_user"] = int(out["edited_by_user"])
    out["version"] = int(out["version"])
    try:
        out["facts"] = json.loads(out.get("facts_json") or "{}")
    except ValueError:
        out["facts"] = {}
    return out


def _artifact_public(row) -> dict:
    return {
        "id": row["id"],
        "run_id": row["run_id"],
        "artifact_sha": row["artifact_sha"],
        "file_path": row["file_path"],
        "recipient_snapshot": json.loads(row["recipient_snapshot_json"] or "[]"),
        "smtp_policy_hash": row["smtp_policy_hash"],
        "send_status": row["send_status"],
        "created_at": row["created_at"],
        "sent_at": row["sent_at"],
    }


def _fetch_run(conn, run_id: str):
    row = conn.execute("SELECT * FROM report_runs WHERE id = ?", (run_id,)).fetchone()
    if row is None:
        raise AppError("not_found", "周报记录不存在", 404)
    return row


def _fetch_artifact(conn, artifact_id: str):
    row = conn.execute("SELECT * FROM report_artifacts WHERE id = ?", (artifact_id,)).fetchone()
    if row is None:
        raise AppError("not_found", "报告产物不存在", 404)
    return row


def get_run_detail(conn, run_id: str) -> dict:
    run = _fetch_run(conn, run_id)
    slots = [
        _slot_public(r)
        for r in conn.execute("SELECT * FROM report_slots WHERE run_id = ? ORDER BY rowid ASC", (run_id,)).fetchall()
    ]
    artifacts = [
        _artifact_public(r)
        for r in conn.execute(
            "SELECT * FROM report_artifacts WHERE run_id = ? ORDER BY created_at DESC, id DESC", (run_id,)
        ).fetchall()
    ]
    detail = _run_public(run)
    detail["facts"] = json.loads(run["facts_json"])
    detail["slots"] = slots
    detail["artifacts"] = artifacts
    return detail


def list_runs(ctx, *, limit: int = 50, offset: int = 0) -> tuple[list[dict], int]:
    limit = max(1, min(int(limit), 200))
    offset = max(0, int(offset))
    with engine.connection(ctx.db_path, readonly=True) as conn:
        rev = engine.current_revision(conn)
        rows = conn.execute(
            "SELECT * FROM report_runs ORDER BY report_date DESC, created_at DESC LIMIT ? OFFSET ?",
            (limit, offset),
        ).fetchall()
        items = []
        for r in rows:
            item = _run_public(r)
            item["slot_count"] = int(conn.execute("SELECT COUNT(*) FROM report_slots WHERE run_id = ?", (r["id"],)).fetchone()[0])
            item["artifact_count"] = int(conn.execute("SELECT COUNT(*) FROM report_artifacts WHERE run_id = ?", (r["id"],)).fetchone()[0])
            items.append(item)
    return items, rev


def create_run(ctx, body: dict, idem_key: str) -> tuple[dict, int, bool]:
    if not isinstance(body, dict):
        raise field_error("body", "请求体须为 JSON 对象")
    report_date = body.get("report_date")
    if not valid_date(report_date, allow_empty=False):
        raise field_error("report_date", "report_date 须为真实 YYYY-MM-DD 日期")
    business_date = body.get("business_date")
    if business_date is not None and not valid_date(business_date, allow_empty=False):
        raise field_error("business_date", "business_date 须为真实 YYYY-MM-DD 日期")
    req_hash = hash_request_body(body)
    run_id = uuid.uuid4().hex
    out: dict = {}
    with ctx.uow() as uow:
        cached = lookup(uow.conn, idem_key, req_hash)
        if cached is not None:
            stored, rev = cached
            uow.rollback()
            return stored, rev, True
        facts = build_facts(uow.conn, report_date, business_date)
        now = _now_iso()
        uow.execute(
            "INSERT INTO report_runs "
            "(id, report_date, scope_hash, status, quality_review, model, prompt_version, revision, "
            "facts_json, created_at, updated_at) "
            "VALUES (?, ?, ?, 'draft', 'passed', '', ?, 1, ?, ?, ?)",
            (run_id, report_date, compute_scope_hash(facts), PROMPT_VERSION, canonical_json(facts), now, now),
        )
        for slot_key, title in SLOT_DEFINITIONS:
            sf = build_slot_facts(slot_key, facts)
            text = sf["skeleton"]
            uow.execute(
                "INSERT INTO report_slots "
                "(run_id, slot_key, title, facts_json, narrative_md, edited_by_user, source_hash, version) "
                "VALUES (?, ?, ?, ?, ?, 0, ?, 1)",
                (run_id, slot_key, title, canonical_json(sf), text, _sha256(text.encode("utf-8"))),
            )
        detail = get_run_detail(uow.conn, run_id)
        out = {"data": detail, "revision": 1}
        store(uow.conn, idem_key, req_hash, out, uow.revision)
        uow.add_outbox("report.changed", {"run_id": run_id, "status": "draft"})
    return out, 1, False


def get_run(ctx, run_id: str) -> tuple[dict, int]:
    with engine.connection(ctx.db_path, readonly=True) as conn:
        detail = get_run_detail(conn, run_id)
    return detail, int(detail["revision"])


def delete_run(ctx, run_id: str) -> tuple[dict, int]:
    with ctx.uow() as uow:
        run = _fetch_run(uow.conn, run_id)
        artifacts = uow.conn.execute(
            "SELECT id, file_path FROM report_artifacts WHERE run_id = ?", (run_id,)
        ).fetchall()
        uow.execute("DELETE FROM report_slots WHERE run_id = ?", (run_id,))
        uow.execute("DELETE FROM report_artifacts WHERE run_id = ?", (run_id,))
        uow.execute("DELETE FROM report_runs WHERE id = ?", (run_id,))
        uow.add_audit("report.delete", "report_run", run_id, _run_public(run), None)
        uow.add_outbox("report.changed", {"run_id": run_id, "status": run["status"], "deleted": True})

    paths = paths_for_db(ctx.db_path)
    report_dir = paths.reports_dir.resolve()
    candidates: set[Path] = set()
    for artifact in artifacts:
        file_path = Path(str(artifact["file_path"]))
        candidates.add(file_path)
        if file_path.suffix.lower() == ".html":
            candidates.add(file_path.with_suffix(".md"))
            candidates.add(file_path.with_suffix(".json"))
        candidates.add(paths.reports_dir / f"report-{artifact['id']}.eml")

    for candidate in candidates:
        try:
            if candidate.suffix.lower() not in (".html", ".md", ".json", ".eml") or not candidate.name.startswith("report-"):
                continue
            resolved = ensure_writable(candidate, report_dir)
            if resolved.parent == report_dir and not resolved.is_symlink():
                resolved.unlink(missing_ok=True)
        except (OSError, AppError):
            continue
    return {"id": run_id, "deleted": True}, uow.revision


def patch_slot(ctx, run_id: str, slot_key: str, body: dict, if_match: str | None) -> tuple[dict, int]:
    parsed_if_match = parse_if_match(if_match)
    payload = body.get("changes") if isinstance(body, dict) and isinstance(body.get("changes"), dict) else body
    if not isinstance(payload, dict) or not isinstance(payload.get("narrative_md"), str):
        raise field_error("narrative_md", "narrative_md 须为字符串")
    text = payload["narrative_md"]
    if len(text) > 200_000:
        raise field_error("narrative_md", "槽位内容过长", code="payload_too_large", http_status=413)

    with ctx.uow() as uow:
        run = _fetch_run(uow.conn, run_id)
        if run["status"] == "finalized":
            raise AppError("report_finalized", "报告已定稿，槽位不可修改", 409, {"current_revision": int(run["revision"])})
        verify_if_match(parsed_if_match, int(run["revision"]))
        slot = uow.conn.execute(
            "SELECT * FROM report_slots WHERE run_id = ? AND slot_key = ?", (run_id, slot_key)
        ).fetchone()
        if slot is None:
            raise AppError("not_found", "周报槽位不存在", 404)
        new_rev = int(run["revision"]) + 1
        now = _now_iso()
        uow.execute(
            "UPDATE report_slots SET narrative_md = ?, edited_by_user = 1, version = version + 1 "
            "WHERE run_id = ? AND slot_key = ?",
            (text, run_id, slot_key),
        )
        uow.execute("UPDATE report_runs SET revision = ?, updated_at = ? WHERE id = ?", (new_rev, now, run_id))
        uow.add_audit("report.slot.patch", "report_run", run_id, {"slot_key": slot_key, "version": slot["version"]}, {"version": int(slot["version"]) + 1})
        uow.add_outbox("report.changed", {"run_id": run_id, "status": "draft"})
        detail = get_run_detail(uow.conn, run_id)
    return {"slot": next(s for s in detail["slots"] if s["slot_key"] == slot_key), "run": _run_public_from_detail(detail)}, new_rev


def _run_public_from_detail(detail: dict) -> dict:
    return {k: detail[k] for k in ("id", "report_date", "scope_hash", "status", "quality_review", "model", "prompt_version", "revision", "created_at", "updated_at")}


def build_llm_call(ctx, *, allow_external: bool):
    from app.modules.ai.gateway import LlmRequest, get_ai_gateway

    gateway = get_ai_gateway(ctx)

    def llm_call(system_prompt: str, user_payload: dict, response_schema: dict) -> dict:
        req = LlmRequest(
            purpose="narrative",
            prompt_version=PROMPT_VERSION,
            system_prompt=system_prompt,
            user_payload=user_payload,
            response_schema=response_schema,
            allow_external=allow_external,
        )
        result = gateway.complete_structured(req)
        return result.data if hasattr(result, "data") else result

    return llm_call


def generate_run(ctx, run_id: str, body: dict, if_match: str | None) -> tuple[dict, int]:
    parsed_if_match = parse_if_match(if_match)
    body = body if isinstance(body, dict) else {}
    use_ai = body.get("use_ai", False)
    if not isinstance(use_ai, bool):
        raise field_error("use_ai", "use_ai 须为布尔值")
    approve_external = body.get("approve_external") is True
    if use_ai and not approve_external:
        raise AppError("external_consent_required", "AI 生成涉及外发，须显式传 approve_external=true", 409)

    with engine.connection(ctx.db_path, readonly=True) as conn:
        run = _fetch_run(conn, run_id)
        if run["status"] == "finalized":
            raise AppError("report_finalized", "报告已定稿，不可重新生成", 409, {"current_revision": int(run["revision"])})
        verify_if_match(parsed_if_match, int(run["revision"]))
        report_date = str(run["report_date"])
        prev_facts = json.loads(run["facts_json"])
        slot_rows = conn.execute("SELECT * FROM report_slots WHERE run_id = ? ORDER BY rowid ASC", (run_id,)).fetchall()

    facts = build_facts_from_report_date(ctx, report_date, prev_facts.get("business_date"))
    slot_inputs = []
    for r in slot_rows:
        sf = build_slot_facts(r["slot_key"], facts)
        slot_inputs.append(
            {
                "slot_key": r["slot_key"],
                "title": r["title"],
                "facts": sf["facts"],
                "fact_ids": sf["fact_ids"],
                "skeleton": sf["skeleton"],
                "edited_by_user": int(r["edited_by_user"]),
                "narrative_md": r["narrative_md"],
            }
        )
    if use_ai:
        llm_call = body.get("_llm_call") if callable(body.get("_llm_call")) else build_llm_call(ctx, allow_external=True)
        model = str(body.get("model") or "ai-gateway")
    else:
        llm_call = None
        model = ""

    narrative = generate_narratives(facts, slot_inputs, llm_call, model=model)
    narr_by_key = {s["slot_key"]: s for s in narrative["slots"]}
    new_scope = compute_scope_hash(facts)

    with ctx.uow() as uow:
        run_row = _fetch_run(uow.conn, run_id)
        if run_row["status"] == "finalized":
            raise AppError("report_finalized", "报告已定稿，不可重新生成", 409)
        verify_if_match(parsed_if_match, int(run_row["revision"]))
        new_rev = int(run_row["revision"]) + 1
        now = _now_iso()
        uow.execute(
            "UPDATE report_runs SET scope_hash = ?, status = 'ready', quality_review = ?, model = ?, "
            "prompt_version = ?, revision = ?, facts_json = ?, updated_at = ? WHERE id = ?",
            (
                new_scope,
                narrative["quality_review"],
                model if use_ai else "",
                PROMPT_VERSION,
                new_rev,
                canonical_json(facts),
                now,
                run_id,
            ),
        )
        for slot_key, item in narr_by_key.items():
            sf = build_slot_facts(slot_key, facts)
            uow.execute(
                "UPDATE report_slots SET narrative_md = ?, facts_json = ?, source_hash = ?, version = version + 1 "
                "WHERE run_id = ? AND slot_key = ? AND edited_by_user = 0",
                (item["narrative_md"], canonical_json(sf), _sha256(item["narrative_md"].encode("utf-8")), run_id, slot_key),
            )
        uow.add_audit("report.generate", "report_run", run_id, None, {"use_ai": use_ai, "quality_review": narrative["quality_review"]})
        uow.add_outbox("report.changed", {"run_id": run_id, "status": "ready"})
        detail = get_run_detail(uow.conn, run_id)
    detail["ungrounded_numbers"] = narrative["ungrounded_numbers"]
    return detail, new_rev


def build_facts_from_report_date(ctx, report_date: str, business_date: str | None) -> dict:
    with engine.connection(ctx.db_path, readonly=True) as conn:
        return build_facts(conn, report_date, business_date)


def finalize_run(ctx, run_id: str, body: dict | None, if_match: str | None) -> tuple[dict, int]:
    parsed_if_match = parse_if_match(if_match)
    body = body if isinstance(body, dict) else {}
    paths = paths_for_db(ctx.db_path)
    cfg = load_smtp_config(ctx.db_path)

    with ctx.uow() as uow:
        run = _fetch_run(uow.conn, run_id)
        if run["status"] == "finalized":
            verify_if_match(parsed_if_match, int(run["revision"]))
            detail = get_run_detail(uow.conn, run_id)
            return {
                "run_id": run_id,
                "status": "finalized",
                "revision": int(run["revision"]),
                "artifact": detail["artifacts"][0] if detail["artifacts"] else None,
                "artifacts": detail["artifacts"],
                "already_finalized": True,
            }, int(run["revision"])

        verify_if_match(parsed_if_match, int(run["revision"]))
        if run["quality_review"] != "passed":
            raise AppError("quality_review_required", "质量核对未通过，不能定稿", 409, {"quality_review": run["quality_review"]})

        if body.get("scope_hash") is not None and body.get("scope_hash") != run["scope_hash"]:
            raise AppError("scope_changed", "报告范围已变化，请重新确认后再定稿", 409, {"scope_hash": run["scope_hash"]})
        facts = json.loads(run["facts_json"])
        if run["model"]:
            current_scope = compute_scope_hash(build_facts(uow.conn, str(run["report_date"]), facts.get("business_date")))
            if current_scope != run["scope_hash"]:
                raise AppError(
                    "scope_changed",
                    "AI 生成后事实范围已变化，请重新生成并同意外发",
                    409,
                    {"scope_hash": run["scope_hash"], "current_scope_hash": current_scope},
                )

        slots = [
            _slot_public(r)
            for r in uow.conn.execute("SELECT * FROM report_slots WHERE run_id = ? ORDER BY rowid ASC", (run_id,)).fetchall()
        ]
        new_rev = int(run["revision"]) + 1
        run_for_render = {**_run_public(run), "revision": new_rev}
        html_bytes = render_report_html(run_for_render, slots, facts)
        artifact_sha = _sha256(html_bytes)

        safe_date = "".join(ch for ch in str(run["report_date"]) if ch.isdigit() or ch == "-")[:10]
        file_path = paths.reports_dir / f"report-{safe_date}-{run_id[:12]}-v{new_rev}.html"
        ensure_writable(file_path, paths.root)
        atomic_write(file_path, html_bytes, root=paths.root, private=True, mode=0o600)
        disk_sha = _sha256(Path(file_path).read_bytes())
        if disk_sha != artifact_sha:
            raise AppError("artifact_write_failed", "产物文件写入校验失败", 500)

        # Companion JSON and Markdown snapshots in the sandbox reports directory.
        md_lines = [f"# 项目周报 {run['report_date']}", ""] + [f"## {s['title']}\n\n{s['narrative_md']}\n" for s in slots]
        atomic_write(paths.reports_dir / f"report-{safe_date}-{run_id[:12]}-v{new_rev}.md", "\n".join(md_lines), root=paths.root)
        atomic_write(
            paths.reports_dir / f"report-{safe_date}-{run_id[:12]}-v{new_rev}.json",
            canonical_json({"run": run_for_render, "slots": slots, "artifact_sha": artifact_sha}),
            root=paths.root,
        )

        snapshot = (
            normalize_recipients(body["recipients"])
            if body.get("recipients") is not None
            else list(cfg.get("authorized_recipients") or [])
        )
        policy_hash = smtp_policy_hash(cfg)
        existing = uow.conn.execute(
            "SELECT * FROM report_artifacts WHERE run_id = ? AND artifact_sha = ?",
            (run_id, artifact_sha),
        ).fetchone()
        now = _now_iso()
        if existing is not None:
            artifact_row = existing
        else:
            artifact_id = uuid.uuid4().hex
            uow.execute(
                "INSERT INTO report_artifacts "
                "(id, run_id, artifact_sha, file_path, recipient_snapshot_json, smtp_policy_hash, "
                "send_status, created_at, sent_at) "
                "VALUES (?, ?, ?, ?, ?, ?, 'not_sent', ?, NULL)",
                (artifact_id, run_id, artifact_sha, str(file_path), json.dumps(snapshot, ensure_ascii=False), policy_hash, now),
            )
            artifact_row = _fetch_artifact(uow.conn, artifact_id)

        uow.execute(
            "UPDATE report_runs SET status = 'finalized', revision = ?, updated_at = ? WHERE id = ?",
            (new_rev, now, run_id),
        )
        uow.add_audit("report.finalize", "report_run", run_id, {"revision": int(run["revision"])}, {"artifact_sha": artifact_sha, "revision": new_rev})
        uow.add_outbox("report.changed", {"run_id": run_id, "status": "finalized"})
        artifacts = [
            _artifact_public(r)
            for r in uow.conn.execute("SELECT * FROM report_artifacts WHERE run_id = ?", (run_id,)).fetchall()
        ]
        return {
            "run_id": run_id,
            "status": "finalized",
            "revision": new_rev,
            "artifact": _artifact_public(artifact_row),
            "artifacts": artifacts,
            "already_finalized": False,
        }, new_rev


def list_run_artifacts(ctx, run_id: str) -> tuple[list[dict], int]:
    with engine.connection(ctx.db_path, readonly=True) as conn:
        run = _fetch_run(conn, run_id)
        rows = conn.execute(
            "SELECT * FROM report_artifacts WHERE run_id = ? ORDER BY created_at DESC, id DESC", (run_id,)
        ).fetchall()
    return [_artifact_public(r) for r in rows], int(run["revision"])


_WEEKLY_MAIL_LOCK = threading.RLock()


def _weekly_mail_path(db_path: str | Path) -> Path:
    return paths_for_db(db_path).config_dir / "weekly_mail.json"


def load_weekly_mail_config(db_path: str | Path) -> dict:
    defaults = {"recipients": [], "cc": [], "enabled": True, "revision": 1, "smtp_fingerprint": ""}
    with _WEEKLY_MAIL_LOCK:
        target = _weekly_mail_path(db_path)
        try:
            if target.is_file() and not target.is_symlink() and target.stat().st_size <= 256 * 1024:
                raw = json.loads(target.read_text(encoding="utf-8"))
                if isinstance(raw, dict):
                    return {
                        "recipients": normalize_recipients(raw.get("recipients") or []),
                        "cc": normalize_recipients(raw.get("cc") or []),
                        "enabled": bool(raw.get("enabled", True)),
                        "revision": max(1, int(raw.get("revision", 1) or 1)),
                        "smtp_fingerprint": str(raw.get("smtp_fingerprint") or ""),
                    }
        except (OSError, ValueError, TypeError, AppError):
            pass
    return defaults


def save_weekly_mail_config(db_path: str | Path, body: dict) -> dict:
    if not isinstance(body, dict):
        raise field_error("body", "请求体须为 JSON 对象")
    current = load_weekly_mail_config(db_path)
    recipients = normalize_recipients(body["recipients"], "recipients") if "recipients" in body else current["recipients"]
    cc_list = normalize_recipients(body["cc"], "cc") if "cc" in body else current["cc"]
    enabled_raw = body.get("enabled", current["enabled"])
    if not isinstance(enabled_raw, bool):
        raise field_error("enabled", "enabled 须为布尔值")
    cfg = load_smtp_config(db_path)
    with _WEEKLY_MAIL_LOCK:
        latest = load_weekly_mail_config(db_path)
        saved = {
            "recipients": recipients,
            "cc": cc_list,
            "enabled": enabled_raw,
            "revision": latest["revision"] + 1,
            "smtp_fingerprint": smtp_policy_hash(cfg),
        }
        paths = paths_for_db(db_path)
        atomic_write(
            paths.config_dir / "weekly_mail.json",
            json.dumps(saved, ensure_ascii=False, sort_keys=True, indent=2),
            root=paths.root,
            private=True,
            mode=0o600,
        )
    return weekly_mail_public(db_path)


def weekly_mail_public(db_path: str | Path) -> dict:
    cfg = load_smtp_config(db_path)
    weekly = load_weekly_mail_config(db_path)
    fp = weekly["smtp_fingerprint"]
    current_hash = smtp_policy_hash(cfg)
    return {
        "recipients": list(weekly["recipients"]),
        "cc": list(weekly["cc"]),
        "enabled": weekly["enabled"],
        "revision": int(weekly["revision"]),
        "effective_recipients": list(weekly["recipients"]) if weekly["recipients"] else list(cfg.get("authorized_recipients") or []),
        "smtp_changed": bool(fp and fp != current_hash),
        "smtp_authorized_recipients": list(cfg.get("authorized_recipients") or []),
        "smtp_fingerprint": fp,
    }


def _send_to_and_cc(body: dict, cfg: dict) -> tuple[list[str], list[str], list[str]]:
    raw_targets = _proof_target_recipients(cfg, body.get("recipients"))
    cc_list = normalize_recipients(body["cc"], "cc") if body.get("cc") is not None else []
    cc_set = set(cc_list)
    targets = [t for t in raw_targets if t not in cc_set]
    union = normalize_recipients(list(targets) + list(cc_list))
    return targets, cc_list, union


def issue_run_proof(ctx, run_id: str, body: dict) -> tuple[dict, int]:
    if not isinstance(body, dict) or not isinstance(body.get("artifact_id"), str) or not body["artifact_id"]:
        raise field_error("artifact_id", "须提供 artifact_id")
    kind = body.get("kind", "eml")
    if kind not in ("eml", "send"):
        raise field_error("kind", "kind 须为 eml 或 send")
    cfg = load_smtp_config(ctx.db_path)
    with engine.connection(ctx.db_path, readonly=True) as conn:
        run = _fetch_run(conn, run_id)
        artifact = _fetch_artifact(conn, body["artifact_id"])
        if artifact["run_id"] != run_id:
            raise AppError("not_found", "产物不属于该周报", 404)
        run_rev = int(run["revision"])
        artifact_sha = str(artifact["artifact_sha"])
    if kind == "eml":
        token, exp = issue_proof(
            ctx.db_path,
            kind="eml",
            run_id=run_id,
            report_version=run_rev,
            artifact_sha=artifact_sha,
        )
    else:
        _targets, _cc, union = _send_to_and_cc(body, cfg)
        token, exp = issue_proof(
            ctx.db_path,
            kind="send",
            run_id=run_id,
            report_version=run_rev,
            artifact_sha=artifact_sha,
            smtp_policy_hash=smtp_policy_hash(cfg),
            recipients_hash=recipients_hash(union),
        )
    return {"proof": token, "expires_at": exp, "kind": kind}, run_rev


def _proof_target_recipients(cfg: dict, explicit) -> list[str]:
    if explicit is not None:
        return normalize_recipients(explicit)
    return normalize_recipients(cfg.get("authorized_recipients") or [])


def get_artifact_download(ctx, artifact_id: str) -> tuple[Path, str, str]:
    with engine.connection(ctx.db_path, readonly=True) as conn:
        artifact = _fetch_artifact(conn, artifact_id)
        run = _fetch_run(conn, artifact["run_id"])
        run_date = str(run["report_date"])
        file_path = Path(str(artifact["file_path"]))
        expected_sha = str(artifact["artifact_sha"])
    safe_path = resolve_checked(file_path)
    if safe_path.is_symlink() or not safe_path.is_file():
        raise AppError("not_found", "产物文件不存在", 404)
    if _sha256(safe_path.read_bytes()) != expected_sha:
        raise AppError("artifact_hash_mismatch", "产物文件哈希与账本不一致", 409)
    safe_name = "".join(ch for ch in run_date if ch.isdigit() or ch == "-")[:10]
    filename = f"report-{safe_name}-{expected_sha[:8]}.html"
    return safe_path, filename, expected_sha


def _read_verified_html(artifact) -> bytes:
    file_path = resolve_checked(artifact["file_path"])
    if file_path.is_symlink() or not file_path.is_file():
        raise AppError("artifact_hash_mismatch", "定稿产物文件缺失", 409)
    data = file_path.read_bytes()
    if _sha256(data) != str(artifact["artifact_sha"]):
        raise AppError("artifact_hash_mismatch", "定稿产物文件哈希不匹配，已拒绝处理", 409)
    return data


def export_eml(ctx, artifact_id: str, body: dict) -> tuple[Path, int]:
    body = body if isinstance(body, dict) else {}
    confirm = body.get("confirm_send")
    if confirm is not False:
        if confirm is True:
            raise AppError("use_send_endpoint", "一键发送请调用 /send 接口，导出 .eml 须 confirm_send=false", 422)
        raise field_error("confirm_send", "导出 .eml 草稿须显式 confirm_send=false")

    with engine.connection(ctx.db_path, readonly=True) as conn:
        artifact = _fetch_artifact(conn, artifact_id)
        run = _fetch_run(conn, artifact["run_id"])
        if run["status"] != "finalized":
            raise AppError("report_not_finalized", "报告未定稿，不能导出邮件草稿", 409)
        verify_proof(
            ctx.db_path,
            body.get("proof"),
            kind="eml",
            run_id=str(run["id"]),
            report_version=int(run["revision"]),
            artifact_sha=str(artifact["artifact_sha"]),
        )
        html_bytes = _read_verified_html(artifact)
        cfg = load_smtp_config(ctx.db_path)
        from_addr = cfg.get("from_addr") or cfg.get("user") or "report@localhost"
        weekly = load_weekly_mail_config(ctx.db_path)
        recipients = (
            normalize_recipients(body["recipients"])
            if body.get("recipients") is not None
            else (
                list(weekly["recipients"])
                or json.loads(artifact["recipient_snapshot_json"] or "[]")
                or list(cfg.get("authorized_recipients") or [])
            )
        )
        if not recipients:
            recipients = [from_addr]
        cc_list = (
            normalize_recipients(body["cc"], "cc")
            if body.get("cc") is not None
            else list(weekly["cc"])
        )
        msg = build_email_message(
            from_addr=from_addr,
            to=recipients,
            subject=f"项目进展周报 {run['report_date']}",
            text_body=f"附件为本期定稿周报（{run['report_date']}），SHA-256：{artifact['artifact_sha']}。\n",
            html_bytes=html_bytes,
            cc=cc_list,
        )
        eml_bytes = msg.as_bytes(policy=SMTP_POLICY)
        rev = engine.current_revision(conn)

    paths = paths_for_db(ctx.db_path)
    eml_path = paths.reports_dir / f"report-{artifact_id}.eml"
    atomic_write(eml_path, eml_bytes, root=paths.root, private=True, mode=0o600)
    return eml_path, rev


def _set_send_status(ctx, artifact_id: str, status: str, *, sent_at: str | None = None) -> int:
    with ctx.uow() as uow:
        uow.execute(
            "UPDATE report_artifacts SET send_status = ?, sent_at = ? WHERE id = ?",
            (status, sent_at, artifact_id),
        )
    return uow.revision


def _error_body(status_code: int, code: str, message: str, data: dict, rev: int) -> dict:
    return {
        "data": data,
        "revision": rev,
        "error": {
            "code": code,
            "message": message,
            "details": data,
        },
    }


def send_artifact(ctx, artifact_id: str, body: dict) -> tuple[int, dict]:
    body = body if isinstance(body, dict) else {}
    weekly = load_weekly_mail_config(ctx.db_path)
    if not weekly["enabled"]:
        raise AppError("weekly_mail_disabled", "周报邮件投递未启用，请在配置中心开启", 409)
    if body.get("confirm_send") is not True:
        raise field_error("confirm_send", "一键发送须显式 confirm_send=true")

    cfg = load_smtp_config(ctx.db_path)
    policy_hash = smtp_policy_hash(cfg)
    targets: list[str] = []
    cc_list: list[str] = []
    envelope: list[str] = []

    with ctx.uow() as uow:
        artifact = _fetch_artifact(uow.conn, artifact_id)
        run = _fetch_run(uow.conn, artifact["run_id"])
        if artifact["send_status"] != "not_sent":
            raise AppError(
                "artifact_already_sent_or_attempted",
                "该产物已进入发送流程或已发送，禁止重复发送",
                409,
                {"send_status": artifact["send_status"], "artifact_id": artifact_id},
            )
        if run["status"] != "finalized":
            raise AppError("report_not_finalized", "报告未定稿，禁止发送", 409)
        if run["quality_review"] != "passed":
            raise AppError("quality_review_required", "质量核对未通过，禁止发送", 409)

        targets, cc_list, envelope = _send_to_and_cc(body, cfg)
        if not targets:
            raise field_error("recipients", "收件人列表不能为空")
        allowed = {str(r).lower() for r in (cfg.get("authorized_recipients") or [])}
        unauthorized = [r for r in envelope if r not in allowed]
        if unauthorized:
            raise AppError("recipient_not_authorized", "收件人不在 SMTP 授权名单中", 403, {"recipients": unauthorized})

        verify_proof(
            ctx.db_path,
            body.get("send_proof") or body.get("proof"),
            kind="send",
            run_id=str(run["id"]),
            report_version=int(run["revision"]),
            artifact_sha=str(artifact["artifact_sha"]),
            smtp_policy_hash=policy_hash,
            recipients_hash=recipients_hash(envelope),
        )
        now = _now_iso()
        uow.execute(
            "UPDATE report_artifacts SET send_status = 'sending', recipient_snapshot_json = ? WHERE id = ? AND send_status = 'not_sent'",
            (json.dumps(targets, ensure_ascii=False), artifact_id),
        )
        uow.add_audit("report.send.claim", "report_artifact", artifact_id, None, {"send_status": "sending"})
        uow.add_outbox("report.send.state", {"artifact_id": artifact_id, "send_status": "sending"})

    # UoW committed: 'sending' reservation is durable before touching SMTP.
    file_path = resolve_checked(str(artifact["file_path"]))
    html_bytes: bytes | None = None
    precheck_error = ""
    try:
        if file_path.is_symlink() or not file_path.is_file():
            precheck_error = "定稿产物文件缺失"
        else:
            html_bytes = file_path.read_bytes()
            if _sha256(html_bytes) != str(artifact["artifact_sha"]):
                precheck_error = "DATA 前产物哈希与账本 artifact_sha 不一致"
    except OSError:
        precheck_error = "读取定稿产物文件失败"

    with engine.connection(ctx.db_path, readonly=True) as conn:
        fresh = _fetch_artifact(conn, artifact_id)
        fresh_snap = json.loads(fresh["recipient_snapshot_json"] or "[]")
    cfg_now = load_smtp_config(ctx.db_path)
    if fresh["send_status"] != "sending":
        precheck_error = precheck_error or "发送占位状态已被外部修改"
    if sorted(fresh_snap) != sorted(targets) or recipients_hash(cfg_now.get("authorized_recipients") or []) != recipients_hash(cfg.get("authorized_recipients") or []):
        precheck_error = precheck_error or "DATA 前收件人快照或默认授权名单已变化"
    if smtp_policy_hash(cfg_now) != policy_hash:
        precheck_error = precheck_error or "DATA 前 SMTP 配置指纹已变化"

    if precheck_error:
        rev = _set_send_status(ctx, artifact_id, "failed")
        return 409, _error_body(409, "pre_send_check_failed", precheck_error, {"artifact_id": artifact_id, "send_status": "failed"}, rev)

    if body.get("dry_run") is True:
        now = _now_iso()
        rev = _set_send_status(ctx, artifact_id, "sent", sent_at=now)
        return 200, {"data": {"artifact_id": artifact_id, "send_status": "sent", "sent_at": now, "dry_run": True}, "revision": rev}

    mailer, injected = resolve_mailer(ctx.db_path, cfg_now)
    if mailer is None and not injected:
        now = _now_iso()
        rev = _set_send_status(ctx, artifact_id, "failed", sent_at=now)
        return 502, _error_body(502, "smtp_not_configured", "SMTP 未配置，无法发送邮件", {"artifact_id": artifact_id, "send_status": "failed"}, rev)

    from_addr = cfg_now.get("from_addr") or cfg_now.get("user") or "report@localhost"
    try:
        msg = build_email_message(
            from_addr=from_addr,
            to=targets,
            cc=cc_list,
            subject=f"项目进展周报 {run['report_date']}",
            text_body=f"本邮件附定稿周报，SHA-256：{artifact['artifact_sha']}。\n",
            html_bytes=html_bytes,
        )
        call_mailer(mailer, msg, envelope)
    except Exception as exc:
        outcome = classify_smtp_error(exc)
        now = _now_iso()
        if outcome == "unknown":
            rev = _set_send_status(ctx, artifact_id, "unknown")
            return 502, _error_body(
                502,
                "send_result_unknown",
                "SMTP 发送结果不明（可能超时或断连），已置为 unknown 并永久阻塞自动重发，请人工核实",
                {"artifact_id": artifact_id, "send_status": "unknown"},
                rev,
            )
        rev = _set_send_status(ctx, artifact_id, "failed", sent_at=now)
        return 502, _error_body(
            502,
            "smtp_send_failed",
            "SMTP 服务器明确拒绝本次邮件，send_status 已置为 failed，不会自动重发",
            {"artifact_id": artifact_id, "send_status": "failed"},
            rev,
        )

    # Post-DATA verification: artifact bytes and recipient/smtp snapshot must still match.
    post_ok = True
    try:
        post_ok = _sha256(Path(file_path).read_bytes()) == str(artifact["artifact_sha"])
    except OSError:
        post_ok = False
    with engine.connection(ctx.db_path, readonly=True) as conn:
        after_row = _fetch_artifact(conn, artifact_id)
    cfg_after = load_smtp_config(ctx.db_path)
    if (
        json.loads(after_row["recipient_snapshot_json"] or "[]") != targets
        or smtp_policy_hash(cfg_after) != policy_hash
    ):
        post_ok = False

    now = _now_iso()
    if not post_ok:
        rev = _set_send_status(ctx, artifact_id, "unknown")
        return 502, _error_body(
            502,
            "post_send_snapshot_changed",
            "SMTP 已接受邮件，但 DATA 后复核发现产物或名单快照变化，已置为 unknown 禁止重发",
            {"artifact_id": artifact_id, "send_status": "unknown"},
            rev,
        )
    rev = _set_send_status(ctx, artifact_id, "sent", sent_at=now)
    return 200, {"data": {"artifact_id": artifact_id, "send_status": "sent", "sent_at": now}, "revision": rev}
