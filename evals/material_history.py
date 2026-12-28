"""Index isolated evaluation attempts without opening the board's active database."""

from __future__ import annotations

import argparse
import json
import sqlite3
from contextlib import closing
from pathlib import Path

from app.modules.ai.material_history import (
    encode,
    finish,
    history_path,
    ledger,
    observe,
    open_history,
    revision,
    sha256_hex,
    summarize,
)
from evals.live_material import gold_content_sha256, verify_cold_usage
from evals.material_trace import trace

ROOT = Path(__file__).resolve().parents[1]
EVAL_ROOT = ROOT / ".runtime/live-material-eval"
ARCHIVE = EVAL_ROOT / "material-history.sqlite3"


def read(path):
    return closing(sqlite3.connect(Path(path).resolve().as_uri() + "?mode=ro", uri=True))


def archive_report(report, gold, text, job_db, *, archive=ARCHIVE, changes=(), version=None):
    """One job can have several attempts and several assessments of the same output."""
    job = report.get("job_id")
    with read(job_db) as db:
        row = db.execute(
            "SELECT id,created_at,updated_at,payload_json FROM job_queue WHERE kind='ai.material' "
            "AND (?='' OR id=?) ORDER BY created_at DESC LIMIT 1",
            (job or "", job),
        ).fetchone()
    if not row or json.loads(row[3]).get("text") != text:
        raise ValueError("作业或原文不匹配")
    job, start, end, _ = row
    key = sha256_hex(text)
    run = sha256_hex(encode([job, key]))
    sidecar = history_path(job_db)
    metadata = None
    if sidecar.is_file():
        with read(sidecar) as local:
            metadata = local.execute(
                """SELECT run_id,started,finished,version,changes_json,prompts_json,
            code_hash, (SELECT detail_json FROM observations WHERE run_id=runs.run_id AND kind='usage'
              ORDER BY recorded DESC LIMIT 1) FROM runs JOIN revisions USING(revision)
            WHERE job_id=? AND text_hash=? ORDER BY started DESC LIMIT 1""",
                (job, key),
            ).fetchone()
    prompts = fingerprint = None
    if metadata:
        run, start, finished, version, notes, bundle, fingerprint, attempt_usage = metadata
        end = finished or end
        changes = json.loads(notes)
        prompts = json.loads(bundle) if bundle else None
    version = version or report.get("analysis_version") or report.get("version") or "unknown"
    usage = (
        json.loads(attempt_usage)
        if metadata and attempt_usage
        else summarize(ledger(job_db, job).values())
    )
    settings = {
        k: report.get(k) for k in ("experiment", "sampling", "extraction_mode", "prompt_version")
    }
    with open_history(archive) as db:
        db.execute("INSERT OR IGNORE INTO sources VALUES(?,?)", (key, text))
        rev = revision(db, version, changes, prompts, fingerprint)
        db.execute(
            """INSERT OR IGNORE INTO runs(run_id,job_id,started,origin,document,text_hash,
           chars,revision,status,settings_json) VALUES(?,?,?,'evaluation',?,?,?,?,'running',?)""",
            (run, job, start, report["document"], key, len(text), rev, encode(settings)),
        )
        finish(
            db,
            run,
            report,
            usage,
            finished=end,
            failure="WorkerExit" if not report.get("job_id") else None,
        )
        if report.get("status") == "succeeded" and report.get("gold_sha256") == gold_content_sha256(
            gold
        ):
            details = trace(report, gold["items"])
            observe(db, run, "strict", dict(gold=report["gold_sha256"], **details))
        if report.get("cold_usage"):
            observe(
                db,
                run,
                "cold",
                dict(
                    verified=verify_cold_usage(report),
                    hits=sum(x.get("prompt_cache_hit_tokens") or 0 for x in report["cold_usage"]),
                ),
            )
    return run


def show(path, limit, run_id):
    with read(path) as db:
        db.row_factory = sqlite3.Row
        rows = db.execute(
            """SELECT started,run_id,version,coalesce(document,substr(text_hash,1,10)) source,
            status,model,calls,cost_yuan,primary_count,reference_count,isolated_count,incomplete,
            (SELECT json_extract(detail_json,'$.overall.f1') FROM observations o WHERE
            o.run_id=timeline.run_id AND kind='strict' ORDER BY recorded DESC LIMIT 1) main_f1,
            changes_json FROM timeline WHERE ? IS NULL OR run_id=? ORDER BY started DESC LIMIT ?""",
            (run_id, run_id, limit),
        )
        for row in rows:
            print(encode(dict(row)))
        if run_id:
            for record in db.execute(
                "SELECT kind,recorded,detail_json FROM observations WHERE run_id=? ORDER BY recorded",
                (run_id,),
            ):
                print(encode(dict(record)))


def adoption_summary(db, limit, run_id=None):
    """Read-only totals count one successful background result per job, never raw text."""
    if not db.execute(
        "SELECT 1 FROM sqlite_master WHERE type='view' AND name='adoption_metrics'"
    ).fetchone():
        return {"available": False, "reason": "历史库尚无新版采纳记录"}
    db.row_factory = sqlite3.Row
    scope = """WITH sample AS (
        SELECT m.* FROM adoption_metrics m JOIN runs r USING(run_id)
        WHERE CASE WHEN :run IS NOT NULL THEN m.run_id=:run
        ELSE m.latest_success=1 AND json_extract(r.settings_json,'$.channel')='background' END
        ORDER BY m.started DESC LIMIT :size
    ) """
    args = dict(run=run_id, size=limit)

    def rows(statement):
        return [dict(row) for row in db.execute(scope + statement, args)]

    return dict(
        available=True,
        totals=rows("""SELECT count(*) jobs, sum(incomplete) incomplete,
            sum(candidates) candidates,sum(applied_count) applied,sum(direct_count) direct,
            sum(edited_count) edited,sum(merged_count) merged,sum(rejected_count) rejected,
            sum(accepted_pending) accepted_pending,sum(merged_away) merged_away,
            sum(pending_count) pending,
            1.0*sum(direct_count)/nullif(sum(candidates),0) direct_rate,
            1.0*sum(applied_count)/nullif(sum(candidates),0) adoption_rate,
            1.0*sum(direct_count)/nullif(sum(applied_count),0) direct_share
            FROM sample""")[0],
        by_kind=rows("""SELECT kind,count(*) candidates,sum(adoption='direct') direct,
            sum(adoption='edited') edited,sum(adoption='merged') merged,
            sum(adoption='not_applied' AND review_decision='rejected') rejected
            FROM sample JOIN adoption_cards USING(run_id)
            WHERE layer='primary' GROUP BY kind"""),
        changed_fields=rows("""SELECT j.value field,count(*) cards
            FROM sample JOIN adoption_cards c USING(run_id),json_each(c.changed_fields) j
            WHERE c.layer='primary' GROUP BY j.value ORDER BY cards DESC"""),
        runs=rows("""SELECT run_id,started,status,version,chars,model,calls,cost_yuan,elapsed_ms,
            incomplete,candidates,direct_count,edited_count,merged_count,rejected_count,
            pending_count,accepted_pending,direct_rate,adoption_rate,direct_share,first_apply_seconds
            FROM sample ORDER BY started DESC"""),
    )


def main():
    parser = argparse.ArgumentParser(description="查询材料分析时间线，按运行编号补记复核结论或优化动作")
    parser.add_argument("--db", type=Path, default=ARCHIVE)
    parser.add_argument("--run")
    parser.add_argument("--limit", type=int, default=20)
    parser.add_argument(
        "--adoption", action="store_true", help="只读汇总最近成功的后台作业，不打印原文或卡片"
    )
    parser.add_argument("--action")
    parser.add_argument("--review")
    args = parser.parse_args()
    if not args.db.is_file() or args.limit < 1:
        parser.error("需指定已有历史库和正数条数")
    if args.adoption:
        if args.action is not None or args.review is not None:
            parser.error("--adoption 仅限只读查询")
        with read(args.db) as db:
            print(encode(adoption_summary(db, args.limit, args.run)))
        return
    if args.action is not None or args.review is not None:
        with read(args.db) as db:
            if (
                not args.run
                or not db.execute("SELECT 1 FROM runs WHERE run_id=?", (args.run,)).fetchone()
            ):
                parser.error("需提供已有运行编号")
        with open_history(args.db) as db:
            for kind, content in (("action", args.action), ("review", args.review)):
                if content is not None:
                    if not content.strip():
                        parser.error("内容不能为空")
                    observe(db, args.run, kind, {"note": content.strip()})
    show(args.db, args.limit, args.run)


if __name__ == "__main__":
    main()
