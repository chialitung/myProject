from __future__ import annotations

import inspect

import pytest

from app.bootstrap.context import AppContext
from app.modules.ai.gateway import AiGateway, FakeProvider
from app.modules.ai.material_links import extract_material_links_with_llm
from app.modules.ai.pipeline.material import run_material_pipeline
from app.modules.ai.providers import RawProviderResponse
from app.platform.config import paths_for_db
from app.platform.db.uow import UnitOfWork


@pytest.fixture
def ctx(db_path):
    with UnitOfWork(db_path) as uow:
        uow.execute("INSERT INTO modules (id, name, order_no) VALUES (1, '支付模块', 1)")
        uow.execute(
            "INSERT INTO stages (id, module_id, seq, stage_key, name, order_no) "
            "VALUES (1, 1, 1, 'dev', '开发实施', 1)"
        )
    app_ctx = AppContext(db_path)
    yield app_ctx
    app_ctx.close_services()


def _gw(ctx, fp: FakeProvider) -> AiGateway:
    return AiGateway(ctx.db_path, paths_for_db(ctx.db_path).config_dir, provider=fp)


def _sentences(n: int) -> list[str]:
    return [f"负责人张三需在{7 + i}天内完成第{i + 1}项独立接口联调并提交验收记录。" for i in range(n)]


def _run(ctx, text: str, fp: FakeProvider, **kwargs) -> dict:
    opts = {
        "do_cluster_naming": False, "do_link_extract": False,
        "do_gap_fill": False, "do_merge_review": False,
    }
    opts.update(kwargs)
    return run_material_pipeline(ctx, text=text, gateway=_gw(ctx, fp), **opts)


def _baseline(ctx, text: str, sentences: list[str]) -> dict[str, dict]:
    items = [{"kind": "task", "title": f"联调任务{i}", "quotes": [s]} for i, s in enumerate(sentences)]
    fp = FakeProvider(by_purpose={"material_extract": {"items": items}})
    res = _run(ctx, text, fp, do_enrich=False)
    assert len(res["candidates"]) == len(sentences)
    return {c["candidate_id"]: c for c in res["candidates"]}


def _assert_evidence_unchanged(res: dict, baseline: dict[str, dict]) -> None:
    for c in res["candidates"]:
        base = baseline[c["candidate_id"]]
        for key in ("evidences", "evidence_quote", "evidence_start", "evidence_end"):
            assert c.get(key) == base.get(key)


def test_default_enrich_batch5_token_timeout_and_all_fields(ctx):
    assert inspect.signature(run_material_pipeline).parameters["enrich_batch_size"].default == 5
    sentences = _sentences(7)
    text = "\n\n".join(sentences)
    baseline = _baseline(ctx, text, sentences)
    sizes: list[int] = []

    def enrich(req):
        items = req.user_payload["candidates"]
        sizes.append(len(items))
        assert req.max_tokens >= 3072 and req.timeout_s >= 60.0
        return {"items": [{"candidate_id": x["candidate_id"], "detail": x["evidence_quotes"][0]} for x in items]}

    fp = FakeProvider(by_purpose={"material_extract": {"items": []}, "material_enrich": enrich})
    res = _run(ctx, text, fp, do_enrich=True)
    en = res["enrich"]
    assert sizes == [5, 2] and en["batch_size"] == 5
    assert en["received"] == 7 and en["fields_applied"] == 7 and en["candidates_enriched"] == 7
    assert en["retries"] == 0 and en["incomplete"] == 0 and en["failed"] == 0 and en["length_responses"] == 0
    _assert_evidence_unchanged(res, baseline)


def test_enrich_length_empty_retries_halved_missing_batches(ctx):
    sentences = _sentences(5)
    text = "\n\n".join(sentences)
    baseline = _baseline(ctx, text, sentences)
    seen_sizes: list[int] = []

    def enrich(req):
        items = req.user_payload["candidates"]
        seen_sizes.append(len(items))
        assert req.max_tokens >= 3072 and req.timeout_s >= 60.0
        if not req.user_payload.get("format_retry"):
            return RawProviderResponse(text='{"items":[{"candidate_id":', finish_reason="length")
        assert len(items) <= 3
        return {"items": [{"candidate_id": x["candidate_id"], "owner": "张三"} for x in items]}

    fp = FakeProvider(by_purpose={"material_extract": {"items": []}, "material_enrich": enrich})
    res = _run(ctx, text, fp, do_enrich=True)
    en = res["enrich"]
    assert seen_sizes == [5, 3, 2]
    assert en["length_responses"] == 1 and en["retries"] == 2
    assert en["received"] == 5 and en["incomplete"] == 0 and en["failed"] == 0
    assert en["fields_applied"] == 5
    _assert_evidence_unchanged(res, baseline)


def test_enrich_partial_retry_still_missing_keeps_minimal_and_counts_valid_only(ctx):
    sentences = _sentences(5)
    text = "\n\n".join(sentences)
    baseline = _baseline(ctx, text, sentences)
    ids = list(baseline.keys())
    retry_batches: list[list[str]] = []

    def enrich(req):
        items = req.user_payload["candidates"]
        batch_ids = [x["candidate_id"] for x in items]
        if not req.user_payload.get("format_retry"):
            return {"items": [
                {"candidate_id": ids[0], "detail": sentences[0]},
                {"candidate_id": ids[1], "due_date": "2099-01-01"},
                {"candidate_id": "bogus_not_requested", "detail": "不应计入"},
            ]}
        retry_batches.append(batch_ids)
        assert batch_ids == ids[2:5]
        return {"items": [{"candidate_id": ids[2], "owner": "张三"}]}

    fp = FakeProvider(by_purpose={"material_extract": {"items": []}, "material_enrich": enrich})
    res = _run(ctx, text, fp, do_enrich=True)
    en = res["enrich"]
    assert retry_batches == [ids[2:5]]
    assert en["retries"] == 1 and en["received"] == 3 and en["incomplete"] == 2 and en["failed"] == 2
    assert en["fields_applied"] == 2 and en["fields_rejected"] >= 1
    by_id = {c["candidate_id"]: c for c in res["candidates"]}
    assert "detail" in by_id[ids[0]]["data"] and "due_date" not in by_id[ids[1]]["data"]
    assert by_id[ids[1]]["status"] == "needs_review"
    assert by_id[ids[2]]["data"]["owner"] == "张三"
    for missing_id in (ids[3], ids[4]):
        assert set(by_id[missing_id]["data"]) == {"kind", "title"}
    _assert_evidence_unchanged(res, baseline)


def _link_candidates() -> list[dict]:
    return [
        {
            "candidate_id": "task1", "kind": "task", "status": "accepted", "chunk_index": 0,
            "title": "接口开发", "data": {"kind": "task", "title": "接口开发"},
            "evidences": [{"evidence_id": "ev_t1", "quote": "张三完成接口开发", "start": 0, "end": 8}],
        },
        {
            "candidate_id": "req1", "kind": "requirement", "status": "accepted", "chunk_index": 0,
            "title": "导出需求", "data": {"kind": "requirement", "title": "导出需求"},
            "evidences": [{"evidence_id": "ev_r1", "quote": "客户要求导出", "start": 10, "end": 16}],
        },
        {
            "candidate_id": "task2", "kind": "task", "status": "accepted", "chunk_index": 0,
            "title": "联调任务", "data": {"kind": "task", "title": "联调任务"},
            "evidences": [{"evidence_id": "ev_t2", "quote": "李四完成联调", "start": 20, "end": 26}],
        },
    ]


def test_link_max_tokens_2048_and_length_retry_keeps_evidence_gate(db_path):
    tokens: list[int] = []

    def links(req):
        tokens.append(req.max_tokens)
        assert req.max_tokens >= 2048
        if not req.user_payload.get("format_retry"):
            return RawProviderResponse(text='{"relations":[{"src":', finish_reason="length")
        pair = req.user_payload["pairs"][0]
        return {"relations": [{
            "src": pair["src"], "dst": pair["dst"], "type": pair["type"],
            "evidence_id": "ev_t1" if pair["src"] == "task1" else "ev_t2" if pair["src"] == "task2" else "ev_r1",
        }]}

    fp = FakeProvider(by_purpose={"material_link_extract": links})
    gw = AiGateway(db_path, paths_for_db(db_path).config_dir, provider=fp)
    out = extract_material_links_with_llm(gw, _link_candidates(), {"requirement_ids": set(), "record_ids": set()}, max_tokens=1024)
    assert tokens[0] >= 2048 and len(tokens) == 2 and tokens[1] > tokens[0]
    st = out["stats"]
    assert st["retries"] == 1 and st["length_responses"] == 1 and st["llm"] == 1
    assert len(out["relations"]) == 1 and out["relations"][0]["evidence_id"] in ("ev_t1", "ev_t2", "ev_r1")
    assert st["pair_candidates"] <= 40


def test_link_retry_still_empty_and_invalid_evidence_not_relaxed(db_path):
    def always_length(_req):
        return RawProviderResponse(text="", finish_reason="length")

    fp = FakeProvider(by_purpose={"material_link_extract": always_length})
    gw = AiGateway(db_path, paths_for_db(db_path).config_dir, provider=fp)
    out = extract_material_links_with_llm(gw, _link_candidates(), {"requirement_ids": set(), "record_ids": set()})
    assert out["relations"] == [] and out["stats"]["retries"] == 1 and out["stats"]["length_responses"] == 2

    def bad_evidence(req):
        pair = req.user_payload["pairs"][0]
        return {"relations": [{
            "src": pair["src"], "dst": pair["dst"], "type": pair["type"], "evidence_id": "ev_fake",
        }]}

    gw2 = AiGateway(db_path, paths_for_db(db_path).config_dir, provider=FakeProvider(by_purpose={"material_link_extract": bad_evidence}))
    out2 = extract_material_links_with_llm(gw2, _link_candidates(), {"requirement_ids": set(), "record_ids": set()})
    assert out2["relations"] == [] and out2["stats"]["retries"] == 0 and out2["rejected"]
