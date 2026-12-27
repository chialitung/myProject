import json
from types import SimpleNamespace

import httpx
import pytest

from app.modules.ai import material_history as history
from app.modules.ai.gateway import LlmRequest
from app.modules.ai.pipeline import layered
from app.modules.ai.providers import DeepSeekProvider
from app.platform.db import engine
from evals.material_history import archive_report, read


def test_attempts_failures_and_observations(db_path):
    ctx = SimpleNamespace(db_path=db_path)
    path = history.history_path(db_path)

    @history.record_analysis
    def run(ctx, **kw):
        if kw.get("cancel_event"):
            raise RuntimeError("NOT_STORED")
        return dict(
            status=kw["status"],
            text=kw["text"],
            candidates=[dict(title="保留", kind="task")],
            rejected_candidates=[dict(title="无依据")],
        )

    for status in ("paused_budget", "succeeded"):
        run(ctx, text="项目材料", job_id="job", status=status, api_key="NOT_STORED")
    with pytest.raises(RuntimeError):
        run(ctx, text="项目材料", cancel_event=True)
    with history.open_history(path) as db:
        rows = db.execute("SELECT status,job_id,run_id FROM timeline ORDER BY started").fetchall()
        assert [r[0] for r in rows] == ["paused_budget", "succeeded", "failed"]
        assert len({r[2] for r in rows}) == 3 and rows[0][1] == rows[1][1] == "job"
        assert db.execute("SELECT count(*) FROM cards").fetchone() == (4,)
        assert db.execute("SELECT count(*) FROM revisions").fetchone() == (1,)
        for _ in range(2):
            history.observe(db, rows[1][2], "action", {"why": "核实身份"})
        assert db.execute("SELECT count(*) FROM observations WHERE kind='action'").fetchone() == (1,)
    assert b"NOT_STORED" not in path.read_bytes()


def test_history_archive_failure_never_restarts_operation(db_path, monkeypatch):
    seen = []

    @history.record_analysis
    def run(ctx, **kwargs):
        seen.append(1)
        return {"status": "succeeded"}

    def fail(*args, **kwargs):
        raise OSError("disk")

    monkeypatch.setattr(history, "finish", fail)
    assert run(SimpleNamespace(db_path=db_path), text="材料")["status"] == "succeeded"
    assert seen == [1]


def test_reassess_once_and_reject_wrong_document(db_path):
    from evals.live_material import gold_content_sha256

    db_file = db_path.parent / "eval.sqlite3"
    with engine.connection(db_path) as db:
        db.execute("""INSERT INTO job_queue(id,kind,payload_json,status,run_at,created_at,updated_at)
                    VALUES('x','ai.material','{"text":"abc"}','succeeded','now','now','now')""")
        db.commit()
    gold = {"items": []}
    report = dict(
        job_id="x",
        document="sample",
        version="v11",
        candidates=[],
        status="succeeded",
        gold_sha256=gold_content_sha256(gold),
    )
    with pytest.raises(ValueError):
        archive_report(report, gold, "wrong", db_path, archive=db_file)
    for _ in range(2):
        archive_report(report, gold, "abc", db_path, archive=db_file)
    with read(db_file) as db:
        assert db.execute("SELECT count(*) FROM runs").fetchone() == (1,)
        assert db.execute("SELECT count(*) FROM observations WHERE kind='strict'").fetchone() == (1,)


def test_partition_preserves_all_evidence_and_rejects_ambiguous_subsets():
    facts = [
        layered.read_fact(dict(line=i, quote=q, role="requirement"), {i: q}, "facts", 0)
        for i, q in enumerate(["可从集团外选择", "支持名单外添加"])
    ]
    group = [(dict(kind="requirement", title="灵活选人"), facts)]

    def split(parts):
        return layered.partition_proposals(
            group, lambda *args: [dict(id=1, parts=parts)], {}, ["requirement"]
        )

    a, b = [
        dict(title=f["evidence"]["quote"], ids=[i], kind="requirement") for i, f in enumerate(facts, 1)
    ]
    assert len(split([a, b])) == 2
    for bad in (
        [a, a],
        [a],
        [b, dict(a, ids=[1, 2])],
        [a, dict(b, ids=[9])],
        [a, None],
        [a, dict(b, kind="risk")],
    ):
        assert split(bad) == group
    facts[0]["state"] = "superseded"
    assert split([a, b]) == group


def test_bindings_and_direction_check():
    q = [
        "for a group of positions who will be the final approval",
        "target position manager is accountable",
    ]
    assert layered.unsupported_authority("特定职位组拥有审批权", q)
    assert layered.unsupported_authority("manager负责", q)
    assert not layered.unsupported_authority("目标岗位经理负责", q)
    assert layered.unsupported_authority("由BP填写", ["他们再去填"])
    binding = dict(term="target position manager", role="actor", quote_index=2)
    assert layered.role_bindings(
        dict(
            bindings=[
                binding,
                None,
                dict(binding, quote_index=1),
                dict(binding, quote_index=True),
                dict(binding, term="GM"),
            ]
        ),
        q,
    ) == [binding]


def test_flash_thinking_control_survives_version_bump(monkeypatch):
    import app.modules.ai.providers as providers

    monkeypatch.setattr(providers, "validate_base_url", lambda *_: None)

    def respond(req):
        assert json.loads(req.content)["thinking"] == {"type": "disabled"}
        return httpx.Response(
            200,
            json={
                "choices": [{"message": {"content": "{}"}, "finish_reason": "stop"}],
                "model": "deepseek-flash",
                "usage": {},
            },
        )

    p = DeepSeekProvider(
        api_key="unused", model="deepseek-flash", transport=httpx.MockTransport(respond)
    )
    p.complete(LlmRequest("material_facts", "layered.10.1.facts", "s", {}, {}))


def test_history_keeps_one_source_and_committed_edits_only(db_path):
    ctx = SimpleNamespace(db_path=db_path)

    @history.record_analysis
    def run(ctx, **kw):
        return {"status": "succeeded", "candidates": [dict(candidate_id="one", title="初稿")]}

    run(ctx, text="材料原文", job_id="first")
    run(ctx, text="材料原文", job_id="second")
    with engine.connection(db_path) as db:
        db.execute(
            """INSERT INTO ai_material_documents(id,job_id,source_text,text_hash,created_at)
            VALUES('doc','first','材料原文','hash',?)""",
            (history.now(),),
        )
        db.execute(
            """INSERT INTO ai_material_applications(id,job_id,document_id,candidate_id,
            target_kind,target_id,candidate_snapshot,created_at)
            VALUES('a','first','doc','one','task','1','{"applied_data":{"title":"定稿"}}',?)""",
            (history.now(),),
        )
        db.commit()
    for _ in range(2):
        history.record_applied(db_path, "first")
    with history.open_history(history.history_path(db_path)) as db:
        assert db.execute("SELECT source_text FROM sources").fetchall() == [("材料原文",)]
        assert db.execute("""SELECT job_id,json_extract(detail_json,'$.applied_data.title')
            FROM observations JOIN runs USING(run_id) WHERE kind='applied'""").fetchall() == [
            ("first", "定稿")
        ]
        assert db.execute("SELECT count(*) FROM measurements WHERE f1 IS NULL").fetchone() == (2,)


def test_boundary_and_summary_focus_use_own_evidence():
    q = ["团队成员可以选择", "不在该部门内可以申请吗", "不在既有名单还可申请吗", "需要灵活支持"]
    members = [
        layered.read_fact(dict(line=i, topic=s, role="requirement", quote=s), {i: s}, "facts", 0)
        for i, s in enumerate(q)
    ]
    out = layered.partition_proposals(
        [(dict(kind="requirement", title="选择权限"), members)], lambda *_: [], {}, ["requirement"]
    )
    assert [len(group) for _, group in out] == [2, 2]
    assert layered.unsupported_authority(
        "特定岗位组为最终审批方", ["for specific positions who will be the final approval"]
    )
    quote = "全员自评可批量下载数据"
    card = dict(
        candidate_id="c",
        title="下载数据",
        kind="requirement",
        layer="primary",
        layer_reason="能力",
        data={},
        evidence_start=0,
        evidences=[dict(quote=quote)],
    )

    def response(title, proof):
        return lambda *_: [dict(id=1, title=title, proof=proof)]

    for title, proof in [
        (quote, "无此原文"),
        ("下载数据", "下载数据"),
        ("全员自评必须批量下载数据", quote),
    ]:
        sample = dict(card)
        layered.repair_summaries([sample], [], response(title, proof), {})
        assert sample["summary_pending"] and sample["title"] == card["title"]
    layered.repair_summaries([card], [], response(quote, quote), {})
    assert card["title"] == card["data"]["title"] == quote
    weak = dict(card, candidate_id="x", title="术语释义", evidences=[dict(quote="这是术语释义")])
    weak.pop("summary_checks")
    layered.select_independent(
        [card, weak],
        [],
        lambda *_: [
            dict(id=1, issue="example", reason="仅示例", proof=quote),
            dict(id=2, issue="glossary", reason="无行动", proof="术语释义"),
        ],
        {},
    )
    assert card["layer"] == "primary" and weak["layer"] == "reference"


def test_context_cannot_supply_a_second_eligibility_rule():
    quote = "这个人不在原有名单，需要临时添加"
    assert layered.mixed_membership("允许组织外或名单外人员", [quote])
    assert not layered.mixed_membership("拟议临时增加名单外人员", [quote])
    assert layered.unsupported_authority("由已有继任人选择继任者", ["已有的继任人让他去选"])
    assert layered.unsupported_authority("已有能力已上线", ["这里有这个功能"])


def test_focus_does_not_override_explicit_work_with_a_fragment_label():
    cards = [
        dict(
            candidate_id=str(i),
            kind=kind,
            title=title,
            layer="primary",
            layer_reason="原文",
            evidence_start=i,
            evidences=[dict(quote=q)],
        )
        for i, (kind, title, q) in enumerate(
            [
                ("risk", "人员不足", "I don't think we have enough people to interpret this"),
                ("task", "与主管讨论页面", "这个我和主管讨论一下"),
                ("agenda", "另约会议复查", "we will call another meeting to discuss the proposal"),
                ("requirement", "用本地仪表盘检查", "we will use the local dashboard"),
            ]
        )
    ]

    def decide(*args):
        return [
            dict(
                id=i + 1,
                issue="aside" if i % 2 else "fragment",
                reason="只有说明",
                proof=c["evidences"][0]["quote"],
            )
            for i, c in enumerate(cards)
        ]

    layered.select_independent(cards, [], decide, {})
    assert all(c["layer"] == "primary" for c in cards)


def test_restore_only_same_action_exemption_and_flag_role():
    assert layered.restore_qualifiers("不再检查", "不用再让主管检查") == "不用再检查"
    assert layered.restore_qualifiers("不再审批", "不用再检查") == "不再审批"
    assert layered.restore_qualifiers("不再检查", "仍要检查") == "不再检查"
    title = "该岗位组为最终审批方"
    card = dict(
        candidate_id="c",
        title=title,
        layer="reference",
        data={},
        evidences=[dict(quote="for a group of positions who will be the final approval")],
    )
    topic = dict(candidate_id="c", title=title)
    layered.check_final_roles([card], [topic])
    assert card["before_role_check"] == title
    assert card["title"] == topic["title"] == card["data"]["title"]
    assert card["title"].startswith("责任或状态待确认")


def test_merged_role_stays_with_original_quote():
    def card(start, text):
        return dict(
            kind="task",
            data={},
            candidate_id=str(start),
            evidences=[dict(evidence_id=str(start), start=start, end=start + len(text), quote=text)],
        )

    target = card(20, "经理复核")
    target["role_bindings"] = [dict(role="actor", term="经理", quote_index=1)]
    assert layered.attach_details(target, card(0, "经理提议"))
    assert target["role_bindings"][0]["quote_index"] == 2
    assert layered.attach_details(target, card(19, "由经理复核后提交"))
    assert target["role_bindings"] == [dict(role="actor", term="经理", quote_index=2)]
    assert target["evidences"][1]["quote"] == "由经理复核后提交"


@pytest.mark.parametrize("index,term", [(0, "经理"), (True, "经理"), (1, "主管"), (2, "经理")])
def test_merge_refuses_invalid_role_without_mutating_card(index, term):
    target = dict(
        kind="task",
        data={},
        candidate_id="a",
        evidences=[dict(evidence_id="a", start=10, end=14, quote="经理核对")],
        role_bindings=[dict(role="actor", term=term, quote_index=index)],
    )
    source = dict(candidate_id="b", evidences=[dict(evidence_id="b", start=1, end=5, quote="主管提交")])
    before = json.dumps(target)
    assert not layered.attach_details(target, source)
    assert json.dumps(target) == before
