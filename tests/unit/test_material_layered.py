import threading
from concurrent.futures import ThreadPoolExecutor

from app.bootstrap.context import AppContext
from app.modules.ai.errors import BudgetExceededError
from app.modules.ai.gateway import AiGateway, FakeProvider, LlmRequest, compute_cache_key
from app.modules.ai.material_v5 import triage_document
from app.modules.ai.pipeline.layered import material_groups, read_fact
from app.modules.ai.pipeline.material import (
    chunk_material,
    run_material_pipeline,
    split_in_half_with_pos,
)
from app.platform.config import paths_for_db
from app.platform.db import engine


def test_long_mixed_lines_and_late_action():
    text = "🌟" + "API" * 70 + "！？！\n\n" + "中文" * 55
    parts = chunk_material(text, 25, hard_limit=True)
    assert all(text[p.start_offset : p.end_offset] == p.text and len(p.text) <= 25 for p in parts)
    assert "".join(p.text for p in parts) == text.replace("\n", "")
    assert split_in_half_with_pos("123456789。abcdefghijklmno")[1][1] == 10
    share = "经验分享，知识分享，讲师培训，实战分享。" + "方法论。" * 6500
    assert not triage_document(share)["extract_enabled"]
    assert triage_document(share + "会后由张三负责提交项目报告。")["extract_enabled"]


def test_chronology_and_scope():
    def make(pos, role, quote, scope="财务"):
        return read_fact(dict(line=pos, role=role, quote=quote, scope=scope), {pos: quote}, "facts", 0)

    for later, role, scope, expected in [
        ("改到下周一", "correction", "财务", "superseded"),
        ("撤销前述安排", "withdrawal", "财务", "superseded"),
        ("不同意见", "conflict", "财务", "conflict"),
        ("改到下周一", "correction", "销售", "conflict"),
    ]:
        old = make(0, "action", "周五评审")
        new = make(8, role, later, scope)
        rows = [{"ids": [new["id"], old["id"]], "replaces": [old["id"]]}]
        material_groups([old, new], rows, [])
        assert old["state"] == expected
    assert not read_fact(dict(line=1, role="risk", quote="相邻段"), {1: "当前段"}, "facts", 0)


def test_layered_pipeline_coverage_isolation_and_resume(db_path):
    ctx = AppContext(db_path)
    text = "🌟菜单必须可填写。规则必须内置。下周由王五负责评审。"

    def read(req):
        return {
            "items": [
                dict(line=r["line"], quote=r["text"], topic="菜单", role="requirement")
                for r in req.user_payload["main"][:2]
            ]
            + [{"line": 0, "quote": "虚构数字700"}]
        }

    def gap(req):
        r = req.user_payload["main"][-1]
        return {"items": [dict(line=r["line"], quote=r["text"], topic="评审", role="action")]}

    def group(req):
        ids = [r["id"] for r in req.user_payload["facts"]]
        return {
            "items": [
                dict(
                    ids=ids[:2], title="菜单规则", layer="primary", kind="requirement", uncertain=False
                ),
                dict(
                    ids=ids[2:],
                    title="评审",
                    layer="primary",
                    kind="task",
                    uncertain=False,
                    fields={"owner": "李四"},
                ),
            ]
        }

    provider = FakeProvider(
        by_purpose={"material_facts": read, "material_gap": gap, "material_group": group}
    )
    gw = AiGateway(db_path, paths_for_db(db_path).config_dir, provider=provider)
    try:
        for n in range(2):
            result = run_material_pipeline(
                ctx, text=text, gateway=gw, pipeline_version="layered", do_precision_review=False
            )
            assert result["stats"]["gap_added"] == 1
            assert result["stats"]["cache_hits"] == 3 * n
            assert result["analysis"]["quarantine"]
            assert len(result["review_groups"]["primary"]) == 1
            card = result["candidates"][0]
            assert "填写" in card["data"]["statement"] and "内置" in card["data"]["statement"]
            assert "requester" not in card["data"]
            assert len(result["rejected_candidates"]) == 1
            for f in result["analysis"]["facts"]:
                ev = f["evidence"]
                assert text[ev["start"] : ev["end"]] == ev["quote"]
    finally:
        ctx.close_services()


def test_budget_reservation_is_atomic(db_path):
    ctx = AppContext(db_path)
    job_id = ctx.job_queue.enqueue("ai.material", {"max_tokens": 180})
    gateway = AiGateway(
        db_path,
        paths_for_db(db_path).config_dir,
        provider=FakeProvider(default={"items": []}, latency_s=0.25),
    )
    barrier = threading.Barrier(2)

    def invoke(i):
        req = LlmRequest("facts", "v", "s", {"i": i}, {}, max_tokens=125, job_id=job_id)
        barrier.wait()
        try:
            gateway.complete_structured(req)
            return True
        except BudgetExceededError:
            return False

    try:
        with ThreadPoolExecutor(2) as pool:
            assert sorted(pool.map(invoke, range(2))) == [False, True]
        with engine.connection(db_path, readonly=True) as conn:
            assert (
                conn.execute(
                    "SELECT COUNT(*) FROM ai_usage_ledger WHERE job_id=?", (job_id,)
                ).fetchone()[0]
                == 1
            )
    finally:
        ctx.close_services()


def test_fingerprint_covers_sampling_inputs():
    req = LlmRequest("facts", "v", "s", {}, {})
    from dataclasses import replace

    assert (
        len(
            {
                compute_cache_key("m", r)
                for r in (
                    req,
                    replace(req, system_prompt="n"),
                    replace(req, max_tokens=2),
                    replace(req, user_payload={"after": "context"}),
                )
            }
        )
        == 4
    )


def test_outline_preserves_unassigned_and_untrusted_ids():
    from app.modules.ai.pipeline.layered import sections

    facts = [
        {
            "id": str(i),
            "role": "action",
            "scope": "",
            "topic": "评审",
            "evidence": {"start": i, "quote": "下周开会"},
        }
        for i in range(14)
    ]

    def outline(*args):
        return [dict(heading="评审", ids=[1, 4, 4, 100]), dict(heading="重复", ids=[4])]

    indexed = sections(facts, outline, [])
    assert len(indexed) == 2 and len(indexed[0][1]) == 2
    assert sorted(i["id"] for _, section in indexed for i in section) == sorted(f["id"] for f in facts)


def test_matching_ambiguity_explicit_id_and_scope(db_path):
    from app.modules.ai.material_matching import match_candidate, scoped_rows

    with engine.connection(db_path) as conn:
        conn.execute("INSERT INTO modules (id,name,order_no) VALUES (1,'模块一',1),(2,'模块二',2)")
        conn.executemany(
            "INSERT INTO records (id,kind,title,module_id,status) VALUES (?,'task','同名评审',?,'todo')",
            [(i, 1 if i < 20 else 2) for i in range(1, 21)],
        )
        rows = scoped_rows(conn, "task", 1)
        cand = dict(kind="task", title="同名评审", data={})
        result = match_candidate(conn, {}, cand, rows)
        assert result["truncated"] and result["total"] == 19
        assert result["operation"] == "choose"
        assert match_candidate(conn, {}, dict(cand, explicit_target="task:19"), rows)["target_id"] == 19
        assert (
            match_candidate(conn, {}, dict(cand, explicit_target="risk:19"), rows)["operation"]
            == "choose"
        )
        assert (
            match_candidate(conn, {}, dict(cand, explicit_target="task:20"), rows)["operation"]
            == "choose"
        )
        assert match_candidate(conn, {}, cand, [])["operation"] == "create"
        assert match_candidate(conn, {}, dict(cand, progress_only=True), [])["operation"] == "choose"


def test_independent_facts_and_card_metrics():
    from evals.layered_material import score, score_targets, stability

    labels = dict(
        facts=[{"id": "menu"}, {"id": "built_in", "critical": True}],
        actions=[dict(id="form", facts=["menu", "built_in"], kind="requirement", critical=True)],
    )
    card = dict(
        id="a",
        layer="primary",
        intents=["form"],
        kind="requirement",
        complete_body_facts=["menu", "built_in"],
        located=True,
        supported=True,
    )
    complete = [dict(id=i, body="complete", supported=True, located=True) for i in ("menu", "built_in")]
    full = score(labels, dict(facts=complete, cards=[card, dict(card, id="duplicate")]))
    assert (full["coverage"], full["precision"], full["recall"]) == (1, 0.5, 1)
    for bad in (
        dict(card, kind="task"),
        dict(card, complete_body_facts=["menu"]),
        dict(card, supported=False),
    ):
        assert score(labels, dict(facts=complete, cards=[bad]))["recall"] == 0
    empty = score(labels, dict(facts=[], cards=[]))
    assert empty["precision"] is None and empty["recall"] == 0
    assert stability([empty, full]) == 0
    expected = [dict(id="t", op="update", kind="task", target="101", fields=["due_date"])]
    assert score_targets(expected, expected)["precision"] == 1
    assert score_targets(expected, [dict(expected[0], fields=["owner"])])["coverage"] == 0


def test_resume_truncation_uses_children_only(db_path):
    from app.modules.ai.providers import RawProviderResponse

    ctx = AppContext(db_path)
    try:
        jid = ctx.job_queue.enqueue("ai.material", {})
        provider = FakeProvider(
            [
                RawProviderResponse(
                    text="{}",
                    model="fake-model",
                    prompt_tokens=10,
                    completion_tokens=1,
                    finish_reason="length",
                )
            ]
        )
        gw = AiGateway(db_path, paths_for_db(db_path).config_dir, provider=provider)
        req = LlmRequest("facts", "layered.3.facts", "system", {}, {}, job_id=jid)
        assert gw.complete_structured(req).finish_reason == "length"
        second = gw.complete_structured(req)
        assert second.cache_hit and second.finish_reason == "length"
        with engine.connection(db_path, readonly=True) as conn:
            assert conn.execute("SELECT COUNT(*) FROM ai_usage_ledger").fetchone()[0] == 1
    finally:
        ctx.close_services()


def test_model_restriction_before_network_and_timeout_accounting(db_path):
    import httpx
    import pytest

    from app.modules.ai.errors import AiDisabledError, AiProviderError
    from app.modules.ai.providers import DeepSeekProvider

    calls = []

    def timeout(request):
        calls.append(request.url.host)
        raise httpx.ReadTimeout("timeout")

    ctx = AppContext(db_path)
    try:
        provider = DeepSeekProvider(
            api_key="placeholder", model="other", transport=httpx.MockTransport(timeout)
        )
        gw = AiGateway(db_path, paths_for_db(db_path).config_dir, provider=provider)
        jid = ctx.job_queue.enqueue("ai.material", {"max_cost_yuan": 0.05})
        req = LlmRequest(
            "facts", "layered.4.facts", "s", {"main": []}, {}, job_id=jid, allow_external=True
        )
        with pytest.raises(AiDisabledError):
            gw.complete_structured(req)
        assert not calls
        provider.model = "deepseek-flash"
        with pytest.raises(AiProviderError):
            gw.complete_structured(req)
        with pytest.raises(BudgetExceededError):
            gw.complete_structured(req)
        assert len(calls) == 1
        with engine.connection(db_path, readonly=True) as conn:
            assert (
                conn.execute("SELECT status FROM ai_usage_ledger WHERE job_id=?", (jid,)).fetchone()[0]
                == "unsettled"
            )
    finally:
        ctx.close_services()


def test_approved_rule_exception_then_cancelled_proposal():
    from app.modules.ai.pipeline.layered import make_card

    quotes = ["导出须主管审核。", "已认证客户可免审。", "撤销免审特例。"]
    facts = [
        read_fact({"line": i, "role": role, "quote": q, "topic": "导出"}, {i: q}, "facts", 0)
        for i, (role, q) in enumerate(zip(("requirement", "decision", "withdrawal"), quotes))
    ]
    row = dict(
        title="导出审核",
        layer="primary",
        kind="requirement",
        uncertain=False,
        ids=[f["id"] for f in facts],
        replaces=[facts[1]["id"]],
    )
    groups = material_groups(facts, [row], [])
    cand = make_card(*groups[0], ["requirement"], {}, None, None)
    assert cand["layer"] == "primary"
    assert cand["data"]["statement"] == quotes[0]
    assert [f["state"] for f in facts] == ["current", "superseded", "withdrawn"]


def test_repair_branch_resumes_once_per_job(db_path):
    from dataclasses import replace

    import pytest

    from app.modules.ai.errors import AiOutputInvalid
    from app.modules.ai.providers import RawProviderResponse

    ctx = AppContext(db_path)
    try:
        provider = FakeProvider([RawProviderResponse(text="{"), {"items": []}, {"items": []}])
        gw = AiGateway(db_path, paths_for_db(db_path).config_dir, provider=provider)
        jid = ctx.job_queue.enqueue("ai.material", {})
        req = LlmRequest("facts", "layered.4.facts", "sys", {}, {}, job_id=jid)
        repair = replace(req, purpose="facts_repair", system_prompt="sys repair")
        for n in range(2):
            with pytest.raises(AiOutputInvalid):
                gw.complete_structured(req)
            assert gw.complete_structured(repair).cache_hit == bool(n)
        assert len(provider.calls) == 2
        new = replace(req, job_id=ctx.job_queue.enqueue("ai.material", {}))
        assert not gw.complete_structured(new).cache_hit
    finally:
        ctx.close_services()


def test_relative_deadline_requires_review_but_action_is_retained():
    from app.modules.ai.pipeline.layered import make_card

    q = "这周提交工作量评估。"
    fact = read_fact({"line": 0, "role": "action", "quote": q}, {0: q}, "facts", 0)
    for value in ("本周", "2026-02-31", "2027-01-03"):
        row = dict(
            title="提交工作量评估",
            layer="primary",
            kind="task",
            uncertain=False,
            fields={"due_date": value},
        )
        card = make_card(row, [fact], ["task"], {}, None, None)
        assert card["layer"] == "primary" and card["status"] == "needs_review"
        assert not card["data"].get("due_date") and "日期" in card["layer_reason"]


def test_nearby_rule_may_answer_question_only_in_same_scope():
    from app.modules.ai.pipeline.layered import flag_possible_answers

    for scope, offset, expected in (
        ("甲", 50, "reference"),
        ("乙", 50, "primary"),
        ("甲", 1200, "primary"),
    ):
        cards = [
            dict(
                kind="agenda",
                layer="primary",
                fact_ids=["f1"],
                evidence_quote="上限是什么？",
                candidate_id="1",
                evidence_end=6,
            ),
            dict(
                kind="requirement",
                layer="primary",
                fact_ids=["f2"],
                evidence_quote="上限根据岗位确定。",
                title="上限取决于岗位",
                candidate_id="2",
                evidence_start=offset,
            ),
        ]
        facts = {
            "f1": dict(scope="甲", topic="上限规则"),
            "f2": dict(scope=scope, topic="上限取决于岗位"),
        }
        topics = [dict(candidate_id=k, heading="岗位配置") for k in ("1", "2")]
        flag_possible_answers(cards, topics, facts)
        assert cards[0]["layer"] == expected
        if expected == "reference":
            assert topics[0]["state"] == "possible_answer"
            assert cards[0]["possible_answer"] == "2"


def test_mixed_language_gap_uses_nearby_context_without_citing_it(db_path):
    text = "讨论上线。Important changes are pending. We agreed to follow up.\n背景说明。这个工具太慢了。"

    def gap(req):
        rows = req.user_payload["main"]
        assert len(rows) == 2
        assert "讨论上线" in rows[0]["before"] and "背景说明" in rows[1]["before"]
        return {
            "items": [
                dict(line=r["line"], quote=r["text"], role=role, topic="检查")
                for r, role in zip(rows, ["action", "risk"], strict=True)
            ]
            + [dict(line=0, quote="背景说明", role="background")]
        }

    ctx = AppContext(db_path)
    try:
        provider = FakeProvider(by_purpose={"material_gap": gap})
        result = run_material_pipeline(
            ctx,
            gateway=AiGateway(db_path, paths_for_db(db_path).config_dir, provider=provider),
            text=text,
            pipeline_version="layered",
            do_link_extract=False,
        )
        assert result["stats"]["gap_added"] == 2
        assert len(result["analysis"]["quarantine"]) == 1
        assert [f["role"] for f in result["analysis"]["facts"]] == ["action", "risk"]
    finally:
        ctx.close_services()


def test_reconsideration_never_revives_withdrawals_or_mixed_kinds():
    from app.modules.ai.pipeline.layered import reconsider_analysis

    row = dict(layer="analysis", kind="none")
    rule = dict(state="current", role="requirement")
    proposal = reconsider_analysis(row, [rule])
    assert proposal == dict(layer="reference", kind="requirement", uncertain=True)
    for other in (
        dict(state="withdrawn", role="withdrawal"),
        dict(state="current", role="action"),
        dict(state="conflict", role="requirement"),
    ):
        assert reconsider_analysis(row, [rule, other]) is row


def test_reconsideration_needs_explicit_review_and_individual_confirmation(db_path):
    text = "审批只允许由总部完成。"
    ctx = AppContext(db_path)
    try:
        for index, verdict in enumerate(("keep", "promote", "conflict")):

            def review(req, verdict=verdict):
                card = req.user_payload["groups"][0]
                assert card["layer"] == "reference"
                return {"items": [dict(id=card["id"], verdict=verdict, reason="有明确适用范围")]}

            provider = FakeProvider(
                by_purpose={
                    "material_facts": {
                        "items": [dict(line=0, quote=text, topic="审批", role="requirement")]
                    },
                    "material_group": {
                        "items": [dict(ids=["1"], title="总部审批", kind="none", layer="analysis")]
                    },
                    "material_check": review,
                }
            )
            result = run_material_pipeline(
                ctx,
                text=text + str(index),
                pipeline_version="layered",
                gateway=AiGateway(db_path, paths_for_db(db_path).config_dir, provider=provider),
            )
            c = result["candidates"][0]
            assert c["original_layer"] == "analysis" and not c["default_selected"]
            assert (c["layer"] == "primary") == (verdict == "promote")
            if verdict == "promote":
                assert c["status"] == "needs_review"
    finally:
        ctx.close_services()


def test_comparison_preserves_one_to_one_and_separate_layers():
    from evals.material_trace import trace

    def entry(start, kind="task", layer="primary"):
        return dict(
            kind=kind, start=start, end=start + 5, layer=layer, title="条目", candidate_id=str(start)
        )

    report = dict(candidates=[entry(0), entry(10, "agenda"), entry(20, layer="reference")])
    labels = [dict(entry(start), id=str(i)) for i, start in enumerate([0, 1, 10, 20])]
    data = trace(report, labels)
    assert [x["why"] for x in data["hits"]] == ["命中", "一对一挤压", "主单异类", "备查"]
    assert len(data["extras"]) == 1


def test_global_review_keeps_anchor_changes_and_unknown_decisions():
    from app.modules.ai.pipeline.layered import prioritize

    cards = [
        dict(
            candidate_id=str(i),
            kind="task",
            layer="primary",
            title="任务",
            evidence_quote="任务",
            evidence_start=i,
        )
        for i in range(1, 13)
    ]
    cards[4]["is_change"] = True
    cards[8].update(kind="agenda", evidence_quote="We can call another meeting to review the system.")

    def review(*args):
        return [
            dict(id=str(i), issue=issue, anchor=str(anchor), reason="检查")
            for i, issue, anchor in [
                (1, "duplicate", 2),
                (2, "generic", 0),
                (3, "duplicate", 1),
                (4, "duplicate", 80),
                (5, "presentation", 0),
                (6, "answered", 7),
                (7, "unknown", 0),
                (8, "generic", 0),
                (9, "presentation", 0),
            ]
        ]

    prioritize(cards, review, [])
    assert [c["candidate_id"] for c in cards if c["layer"] == "reference"] == ["1", "8"]
    assert cards[0]["related_primary"] == "2"


def test_type_review_requires_proof_and_rebuilds_payload():
    from app.modules.ai.pipeline.layered import check_types, make_card

    facts = {}
    cards = []
    for i in range(8):
        quote = ("下周" if i == 3 else "") + f"审批组{i}负责每次发布审核。"
        fact = read_fact(dict(line=i, quote=quote, role="action"), {i: quote}, "facts", 0)
        facts[fact["id"]] = fact
        cards.append(
            make_card(
                dict(title="发布审核", kind="task", layer="primary", uncertain=False),
                [fact],
                ["task", "requirement"],
                {},
                None,
                None,
            )
        )

    def call(*args):
        return [
            dict(id=str(i), proof=proof, kind=kind, reason="属于周期职责")
            for i, proof, kind in [
                (1, "负责每次发布审核", "requirement"),
                (2, "材料未提及", "requirement"),
                (3, "负责每次发布审核", "risk"),
                (4, "负责每次发布审核", "requirement"),
                (5, "审批组4", "requirement"),
                (9, "负责每次发布审核", "requirement"),
            ]
        ]

    original = cards[0]["candidate_id"]
    check_types(cards, facts, call, [], ["task", "requirement"], {}, None, None)
    assert cards[0]["original_kind"] == "task" and cards[0]["kind"] == "requirement"
    assert cards[0]["candidate_id"] == original and cards[0]["status"] == "needs_review"
    assert "detail" not in cards[0]["data"] and cards[0]["data"]["statement"].startswith("审批组0")
    assert all(c["kind"] == "task" for c in cards[1:])


def test_short_answers_need_an_object_and_intentions_are_not_commitments():
    from app.modules.ai.pipeline.layered import evidence_gap

    def gap(kind, *quotes):
        return evidence_gap(dict(kind=kind, evidences=[{"quote": q} for q in quotes]))

    assert gap("requirement", "好去掉")
    assert gap("risk", "这个太慢了")
    assert gap("task", "如果有时间可以试一下。")
    assert not gap("requirement", "是否去掉旧版开关？", "好去掉")
    assert not gap("requirement", "如果没有权限就不允许删除。")
    assert not gap("task", "会后我去核对完整名单。")


def test_prioritize_preserves_later_exception_when_demoting_duplicates():
    from app.modules.ai.pipeline.layered import prioritize

    cards = [
        dict(
            candidate_id=str(i), layer="primary", title="权限", kind="requirement",
            evidence_start=i, evidence_quote="允许访问", evidences=[{"quote": "允许访问"}],
        )
        for i in range(12)
    ]
    cards[1]["evidences"].append({"quote": "仅限在职员工"})

    def call(stage, system, payload):
        assert payload["cards"][1][-1] == ["允许访问", "仅限在职员工"]
        return [dict(id="2", issue="duplicate", anchor="1", reason="同一权限")]

    prioritize(cards, call, [])
    assert cards[1]["layer"] == "primary"


def test_prototype_design_needs_confirmation_even_when_group_requests_primary(db_path):
    ctx = AppContext(db_path)
    try:
        for index, verdict in enumerate(("keep", "promote")):
            text = f"用户可以确认第{index+1}项。"

            def review(req, verdict=verdict):
                card = req.user_payload["groups"][0]
                assert card["layer"] == "reference"
                return {"items": [dict(id=int(card["id"]), verdict=verdict, reason="明确交互")]}

            provider = FakeProvider(by_purpose={
                "material_facts": {"items": [dict(line=0, quote=text, role="background")]},
                "material_group": {"items": [dict(
                    ids=["1"], title="确认操作", layer="primary", kind="requirement", uncertain=False
                )]},
                "material_check": review,
            })
            res = run_material_pipeline(
                ctx, text=text, pipeline_version="layered", full_review=True, do_gap_fill=False,
                gateway=AiGateway(db_path, paths_for_db(db_path).config_dir, provider=provider),
            )
            assert bool(res["review_groups"]["primary"]) == (verdict == "promote")
            assert not res["failed_chunks"]
    finally:
        ctx.close_services()


def test_merge_verifier_accepts_only_proof_from_the_proposed_anchor():
    from app.modules.ai.pipeline.layered import verified_duplicates

    cards = {
        "1": dict(title="主管免审", evidences=[dict(quote="主管本人免审")]),
        "2": dict(title="非主管提交", evidences=[dict(quote="非主管必须提交")]),
        "3": dict(title="审批规则", evidences=[dict(quote="主管本人免审，非主管必须提交")]),
    }
    rows = [dict(issue="duplicate", id="1", anchor=i) for i in ("2", "3")]

    def check(stage, system, payload):
        assert stage == "verify_merge"
        assert payload["pairs"][0]["source"]["quotes"] == ["主管本人免审"]
        return [dict(id=i, decision="merge", proof="主管本人免审") for i in (1, 2, 3)] + [None, {"id": 1}]

    assert verified_duplicates(rows, cards, check, []) == {("1", "3")}
    errors = []
    assert not verified_duplicates(rows, cards, lambda *_: None, errors)
    assert errors == [{"stage": "verify_merge", "reason": "length"}]


def test_semantic_review_protects_obligation_and_rejects_unverified():
    from app.modules.ai.pipeline.layered import review_portfolio

    cards = [
        dict(candidate_id=str(i), layer="primary", title="办理规则", kind="requirement",
             evidence_start=i, evidence_end=i+4, evidences=[dict(quote=q)], progress_only=False,
             field_evidence={}, explicit_target="", is_change=False, original_reason="规则")
        for i,q in enumerate(("每年按需复核", "仅讲解内容", "无法确认含义", "两种意见冲突"))
    ]
    def review(stage, system, payload):
        assert stage=="semantic_review"
        return [dict(id=c["id"],decision="conflict" if c["quotes"][0].endswith("冲突") else "context",
                     reason="判定", proof=c["quotes"][0] if not c["quotes"][0].startswith("无法") else "并非原文")
                for c in payload["cards"]]
    errors=[]
    review_portfolio(cards,[],{},"",review,errors,["requirement"],{},None,None)
    assert [c["review"] for c in cards]==["protected","context","unverified","conflict"]
    assert [c["layer"] for c in cards]==["primary","reference","reference","reference"]
    assert len(errors)==1 and errors[0]["id"]=="2"


def test_consolidate_keeps_all_evidence_and_protects_distinct_conditions():
    from app.modules.ai.pipeline.layered import prioritize

    cards = [dict(candidate_id=str(i), title="申请", layer="primary", kind="requirement",
                  data={"statement":q},evidence_start=i*10,evidence_quote=q,
                  evidences=[dict(evidence_id=str(i),quote=q,start=i*10,end=i*10+len(q))])
             for i,q in enumerate(["点击申请按钮","提交申请表单","仅限管理员","每年审核一次"]+["申请事项"]*8)]
    def call(stage,system,payload):
        if stage=="prioritize":
            return [dict(id=i,issue="duplicate",anchor="2",reason="同一动作") for i in (1,3)]+[
                dict(id=4,issue="generic",proof="每年审核一次",reason="泛称")]
        return [dict(id=i,decision="merge",proof="提交申请表单") for i in (1,2)]
    prioritize(cards,call,[],verify=True)
    assert cards[0]["layer"]=="reference" and cards[0]["related_primary"]=="1"
    assert cards[1]["data"]["statement"]=="点击申请按钮\n提交申请表单"
    assert cards[1]["included_cards"]==["0"]
    assert all(c["layer"]=="primary" for c in cards[1:])


def test_spoken_calendar_and_grade_need_exact_english_support():
    from app.modules.ai.pipeline.layered import grounded_title

    assert grounded_title("下周五进行演练", "next Friday we run the simulation")
    assert not grounded_title("下周四进行演练", "next Friday we run the simulation")
    assert not grounded_title("下周五进行演练", "last Friday we ran the simulation")
    assert grounded_title("ABC-1及ABC-2参会", "abc minus one and ABC minus two")
    assert not grounded_title("ABC-2参会", "abc minus one")
    assert not grounded_title("ABC-1参会", "other minus one")
    assert not grounded_title("新增1个部门", "abc minus one")


def test_join_does_not_create_evidence_across_unrelated_text():
    from app.modules.ai.pipeline.layered import attach_details
    from evals.live_material import pair_match_quality

    def card(i):
        q = f"第{i}个步骤"
        return dict(kind="requirement", data={"statement":q}, candidate_id=str(i),
                    evidences=[dict(start=i,end=i+len(q),quote=q,evidence_id=str(i))])
    anchor = card(100)
    source = card(5)
    assert attach_details(anchor, source)
    assert anchor["evidence_end"]-anchor["evidence_start"] == len(anchor["evidence_quote"])
    assert not pair_match_quality(anchor,dict(kind="requirement",start=50,end=56,evidence_quote="中间无关内容"))


def test_bare_assent_before_revision_stays_in_reference():
    from app.modules.ai.pipeline.layered import flag_revisions

    confirmed = dict(title="删除图片", layer="primary", evidences=[dict(quote="删除图片",end=4)])
    unclear = dict(title="去掉标题", layer="primary", evidences=[dict(quote="好去掉",end=7)])
    flag_revisions([confirmed,unclear], "删除图片好去掉。这个还是缩小一些吧")
    assert confirmed["layer"] == "primary" and unclear["layer"] == "reference"
