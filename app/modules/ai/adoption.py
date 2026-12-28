"""Local material outcome reporting. Nothing in this module calls an AI provider."""

import json

# Keep review intent separate from committed writes. Limit each card to one outcome
# even after partial submission, retries or a second review in another tab.
SCHEMA = """
CREATE TABLE IF NOT EXISTS material_requests(
 job_id TEXT PRIMARY KEY, submitted TEXT NOT NULL, filename TEXT,
 text_hash TEXT NOT NULL REFERENCES sources, settings_json TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS material_events(
 job_id TEXT NOT NULL, recorded TEXT NOT NULL, event TEXT NOT NULL, detail_json TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS material_event_job ON material_events(job_id,recorded);
CREATE INDEX IF NOT EXISTS observation_lookup ON observations(run_id,kind,recorded);
CREATE VIEW IF NOT EXISTS adoption_cards AS
WITH original AS (
 SELECT c.*,row_number() OVER (PARTITION BY run_id,candidate_id ORDER BY
 CASE layer WHEN 'primary' THEN 0 WHEN 'reference' THEN 1 ELSE 2 END) AS ordinal
 FROM cards c WHERE candidate_id IS NOT NULL
), outcome AS (
 SELECT run_id,json_extract(detail_json,'$.candidate_id') cid,detail_json,
 row_number() OVER (PARTITION BY run_id,json_extract(detail_json,'$.candidate_id')
 ORDER BY rowid DESC) rn FROM observations WHERE kind='adoption'
), feedback AS (
 SELECT run_id,json_extract(i.value,'$.candidate_id') cid,json_extract(i.value,'$.decision') decision,
 row_number() OVER (PARTITION BY run_id,json_extract(i.value,'$.candidate_id')
 ORDER BY o.rowid DESC) rn FROM observations o,json_each(o.detail_json,'$.items') i
 WHERE o.kind='decision'
)
SELECT c.run_id,c.candidate_id,c.kind,c.layer,c.title,c.detail,
 json_extract(c.detail,'$.status') AS ai_status,
 json_extract(c.detail,'$.origin') AS origin,
 json_extract(c.detail,'$.operation') AS proposed_operation,
 coalesce(f.decision,'unreviewed') AS review_decision,
 coalesce(json_extract(a.detail_json,'$.mode'),'not_applied') AS adoption,
 json_extract(a.detail_json,'$.created') AS applied_at,
 json_extract(a.detail_json,'$.operation') AS operation,
 json_extract(a.detail_json,'$.changed_fields') AS changed_fields,
 a.detail_json AS application
FROM original c
LEFT JOIN outcome a ON a.run_id=c.run_id AND a.cid=c.candidate_id AND a.rn=1
LEFT JOIN feedback f ON f.run_id=c.run_id AND f.cid=c.candidate_id AND f.rn=1
WHERE c.ordinal=1;
CREATE VIEW IF NOT EXISTS adoption_metrics AS
WITH sums AS (
 SELECT run_id,count(*) AS candidates,
 sum(adoption='direct') AS direct_count,sum(adoption='edited') AS edited_count,
 sum(adoption='merged') AS merged_count,sum(adoption!='not_applied') AS applied_count,
 sum(adoption='not_applied' AND review_decision='rejected') AS rejected_count,
 sum(adoption='not_applied' AND review_decision='accepted') AS accepted_pending,
 sum(adoption='not_applied' AND review_decision='merged') AS merged_away,
 sum(adoption='not_applied' AND review_decision IN ('pending','unreviewed')) AS pending_count,
 min(applied_at) AS first_applied,max(applied_at) AS last_applied
 FROM adoption_cards WHERE layer='primary' GROUP BY run_id
)
SELECT t.run_id,t.job_id,t.started,t.finished,t.status,t.version,t.revision,t.text_hash,
 coalesce(t.document,q.filename) AS filename,t.chars,t.model,t.calls,t.input_tokens,t.output_tokens,
 t.cost_yuan,t.elapsed_ms,t.incomplete,coalesce(s.candidates,0) AS candidates,
 coalesce(direct_count,0) AS direct_count,coalesce(edited_count,0) AS edited_count,
 coalesce(merged_count,0) AS merged_count,coalesce(applied_count,0) AS applied_count,
 coalesce(rejected_count,0) AS rejected_count,coalesce(accepted_pending,0) AS accepted_pending,
 coalesce(merged_away,0) AS merged_away,coalesce(pending_count,0) AS pending_count,
 1.0*direct_count/nullif(candidates,0) AS direct_rate,
 1.0*applied_count/nullif(candidates,0) AS adoption_rate,
 1.0*direct_count/nullif(applied_count,0) AS direct_share,
 t.cost_yuan/nullif(applied_count,0) AS cost_per_adoption,
 first_applied,last_applied,
 round((julianday(first_applied)-julianday(t.finished))*86400,3) AS first_apply_seconds,
 t.run_id=(SELECT r.run_id FROM runs r WHERE r.job_id=t.job_id AND r.status='succeeded'
 ORDER BY r.started DESC LIMIT 1) AS latest_success
FROM timeline t LEFT JOIN sums s ON s.run_id=t.run_id
LEFT JOIN material_requests q ON q.job_id=t.job_id WHERE t.origin='pipeline';
"""


def adoption_event(original, snapshot, kind, target, operation, created):
    """Compare submitted values with the form as initially displayed, not DB defaults."""
    base = dict(original.get("data") or {})
    base.setdefault("title", original.get("title"))
    aliases = {
        "detail": ("desc", "description"),
        "desc": ("description", "event"),
        "statement": ("description", "detail"),
        "due": ("due_date",),
        "due_date": ("due",),
        "agenda_type": ("type",),
        "target_requirement_id": ("requirement_id",),
    }
    if kind in ("task", "risk", "agenda") and not base.get("status"):
        base["status"] = "todo" if kind == "task" else "open"
    original_op = original.get("operation") or base.get("operation") or "create"
    if kind == "requirement" and original_op == "update":
        aliases["target_requirement_id"] += ("id",)
    overrides = snapshot.get("overrides") or {}
    changes = {}
    for field, value in overrides.items():
        if field == "operation":
            continue
        old = next((base[k] for k in (field, *aliases.get(field, ())) if base.get(k) is not None), None)
        if isinstance(old, str) and isinstance(value, str) and old.strip() == value.strip():
            continue
        if old is None and value in (None, ""):
            continue
        if field in ("module_id", "stage_id", "target_requirement_id") and str(old) == str(value):
            continue
        if (
            field in ("acceptance_criteria", "open_questions")
            and isinstance(old, (str, list))
            and isinstance(value, list)
        ):
            lines = old.splitlines() if isinstance(old, str) else old
            old = [str(line).strip() for line in lines if str(line).strip()]
        if json.dumps(old, sort_keys=True) != json.dumps(value, sort_keys=True):
            changes[field] = {"before": old, "after": value}
    if original_op != operation:
        changes["operation"] = {"before": original_op, "after": operation}
    if original.get("kind") and original["kind"] != kind:
        changes["kind"] = {"before": original["kind"], "after": kind}
    merged = snapshot.get("review_merged") is True
    return dict(
        candidate_id=original["candidate_id"],
        kind=kind,
        target=target,
        operation=operation,
        created=created,
        mode="merged" if merged else "edited" if changes else "direct",
        changed_fields=sorted(changes),
        changes=changes,
        overrides=overrides,
        submitted=snapshot.get("data"),
        applied_data=snapshot.get("applied_data"),
    )
