import json
from types import SimpleNamespace

import pytest

from app.modules.ai import material_history as history
from app.modules.ai.adoption import adoption_event
from app.platform.db import engine


@pytest.mark.parametrize(
    "kind,data,overrides",
    [
        (
            "task",
            dict(stage_id=1, owner="李明", description="内容"),
            dict(title="原题", status="todo", stage_id=1, owner="李明", detail="内容"),
        ),
        (
            "risk",
            dict(due_date="2027-01-01", event="提示"),
            dict(desc="提示", status="open", due="2027-01-01"),
        ),
        ("agenda", dict(type="meeting"), dict(agenda_type="meeting", status="open")),
        (
            "requirement",
            dict(statement="内容", acceptance_criteria="甲\n乙"),
            dict(statement="内容", acceptance_criteria=["甲", "乙"]),
        ),
    ],
)
def test_unchanged_form_is_direct_even_when_server_populates_defaults(kind, data, overrides):
    c = dict(candidate_id="x", kind=kind, data=data, title="原题")
    snapshot = dict(overrides=overrides, applied_data=dict(id=123, created_at="now", **overrides))
    event = adoption_event(c, snapshot, kind, "123", "create", "now")
    assert event["mode"] == "direct" and not event["changed_fields"]


def test_diff_tracks_removal_kind_operation_and_link():
    original = dict(candidate_id="x", kind="task", data=dict(owner="乙"))
    event = adoption_event(
        original,
        dict(overrides=dict(owner=None, target_requirement_id="Q1")),
        "requirement",
        "Q1",
        "link",
        "now",
    )
    assert event["mode"] == "edited"
    assert event["changed_fields"] == ["kind", "operation", "owner", "target_requirement_id"]
    assert event["changes"]["owner"] == {"before": "乙", "after": None}


def test_recorded_counts_do_not_double_count_replay_or_reference(db_path):
    ctx = SimpleNamespace(db_path=db_path)

    @history.record_analysis
    def analyze(ctx, **kwargs):
        return dict(
            status=kwargs["status"],
            candidates=[
                dict(
                    kind="task",
                    candidate_id=str(i),
                    title="原题",
                    data=dict(title="原题"),
                    layer="reference" if i == 7 else "primary",
                )
                for i in range(8)
            ],
        )

    analyze(ctx, job_id="j", text="原文", status="paused_budget")
    analyze(
        ctx,
        job_id="j",
        text="原文",
        status="succeeded",
        archive_source=dict(channel="background", filename="会议.md"),
    )
    assert history.record_review(
        db_path, "j", "decision", dict(items=[dict(candidate_id="3", decision="accepted")])
    )
    assert history.record_review(
        db_path,
        "j",
        "decision",
        dict(
            items=[
                dict(candidate_id=str(i), decision=d)
                for i, d in enumerate(["rejected", "accepted", "merged"], 3)
            ]
        ),
    )
    with engine.connection(db_path) as db:
        db.execute(
            """INSERT INTO ai_material_documents(id,job_id,source_text,text_hash,created_at)
        VALUES('doc','j','原文','hash',?)""",
            (history.now(),),
        )
        for i in [0, 1, 2, 7]:
            data = dict(
                overrides=dict(title="改后" if i == 1 else "原题"),
                review_merged=i == 2,
                applied_data=dict(title="入库"),
            )
            db.execute(
                """INSERT INTO ai_material_applications(id,job_id,document_id,candidate_id,
            target_kind,target_id,candidate_snapshot,created_at)
            VALUES(?,'j','doc',?,'task',?,?,?)""",
                (str(i), str(i), str(i), json.dumps(data), history.now()),
            )
        db.commit()
    history.record_applied(db_path, "j")
    history.record_applied(db_path, "j")
    with history.open_history(history.history_path(db_path)) as db:
        assert db.execute("SELECT count(*) FROM observations WHERE kind='adoption'").fetchone() == (4,)
        assert db.execute(
            "SELECT applied_count FROM adoption_metrics WHERE latest_success=0"
        ).fetchone() == (0,)
        row = db.execute("""SELECT filename,candidates,direct_count,edited_count,merged_count,applied_count,rejected_count,
            accepted_pending,merged_away,pending_count,direct_rate,adoption_rate,direct_share
            FROM adoption_metrics WHERE latest_success=1""").fetchone()
        assert row == ("会议.md", 7, 1, 1, 1, 3, 1, 1, 1, 1, 1 / 7, 3 / 7, 1 / 3)
        assert db.execute(
            "SELECT changed_fields FROM adoption_cards WHERE adoption='edited'"
        ).fetchone() == ('["title"]',)

    from evals.material_history import adoption_summary, read

    with read(history.history_path(db_path)) as db:
        report = adoption_summary(db, 10)
        assert report["totals"]["jobs"] == 1
        assert report["totals"]["direct_rate"] == 1 / 7
        assert report["changed_fields"] == [{"field": "title", "cards": 1}]
        assert "原文" not in str(report) and "改后" not in str(report)


def test_zero_denominators(db_path):
    @history.record_analysis
    def analyze(ctx, **kwargs):
        return dict(status="succeeded", candidates=[])

    analyze(SimpleNamespace(db_path=db_path), text="无候选")
    with history.open_history(history.history_path(db_path)) as db:
        assert db.execute(
            "SELECT candidates,direct_rate,adoption_rate,direct_share FROM adoption_metrics"
        ).fetchone() == (0, None, None, None)
