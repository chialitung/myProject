from __future__ import annotations

import json
import threading

import pytest

from app.bootstrap.context import AppContext
from app.modules.ai.errors import AiProviderError
from app.modules.ai.gateway import AiGateway, FakeProvider
from app.modules.ai.integration import register_ai_jobs
from app.modules.ai.pipeline.material import chunk_material, merge_canonical, run_material_pipeline
from app.modules.ai.providers import RawProviderResponse
from app.platform.config import paths_for_db
from app.platform.db import engine
from app.platform.db.uow import UnitOfWork


@pytest.fixture
def material_ctx(db_path):
    with UnitOfWork(db_path) as uow:
        uow.execute("INSERT INTO modules (id, name, order_no) VALUES (1, '支付模块', 1)")
        uow.execute("INSERT INTO stages (id, module_id, seq, stage_key, name, order_no) VALUES (1, 1, 1, 'dev', '开发实施', 1)")
    ctx = AppContext(db_path)
    yield ctx
    ctx.close_services()


def _gw(db_path, fp):
    return AiGateway(db_path, paths_for_db(db_path).config_dir, provider=fp)


def test_context_window_not_allowed_for_evidence(material_ctx):
    text = "前段背景：王五负责支付网关架构。\n\n本段主体：赵六需在5天内完成联调测试并输出记录。"
    chunks = chunk_material(text, max_chars=80)
    assert chunks
    # Force 2 chunks so second chunk has context_before
    text2 = "前段背景：王五负责支付网关架构改造升级说明。\n\n" + "本段主体：赵六需在5天内完成联调测试并输出记录。" * 3
    chunks2 = chunk_material(text2, max_chars=45)
    assert len(chunks2) >= 2 and chunks2[1].context_before

    def extract(req):
        return {"items": [{"title": "网关架构改造", "kind": "task", "evidence_quote": "王五负责支付网关架构"}]}

    fp = FakeProvider(by_purpose={"material_extract": extract})
    res = run_material_pipeline(material_ctx, text=text2, gateway=_gw(material_ctx.db_path, fp), chunk_chars=45, do_gap_fill=False, do_cluster_naming=False)
    assert len(res["candidates"]) >= 1
    for c in res["candidates"]:
        assert "evidence_not_found" in c["reason_codes"]
        assert c["status"] != "accepted"
    # Ensure context_before was indeed passed in prompt
    assert any("context_before" in (c.user_payload or {}) for c in fp.calls)


def test_20plus_chunks_concurrency_bounded_4(material_ctx):
    filler = "需要覆盖单元测试、集成测试与回归验证全部环节"
    text = "\n\n".join(f"段落{i}：张三在7天内完成模块{i}的数据核对工作并提交详细验收报告，{filler * 8}。" for i in range(25))
    assert len(text) >= 5000
    chunks = chunk_material(text, max_chars=230)
    assert len(chunks) >= 20

    def extract(req):
        t = req.user_payload["text"]
        s = next((ln.strip() for ln in t.splitlines() if ln.strip()), "")
        return {"items": [{"title": s[:14], "kind": "task", "evidence_quote": s, "detail": s, "owner": "张三", "stage_id": 1, "due_date": "2026-12-31"}]}

    fp = FakeProvider(by_purpose={"material_extract": extract}, latency_s=0.025)
    res = run_material_pipeline(material_ctx, text=text, gateway=_gw(material_ctx.db_path, fp), chunk_chars=230, do_gap_fill=False)
    assert res["status"] == "succeeded"
    assert res["stats"]["chunks_total"] >= 20
    assert 1 < fp.max_concurrency_seen <= 4
    assert all(c["status"] in ("accepted", "needs_review") for c in res["candidates"])


def test_truncation_bisect_and_single_sentence_boost(material_ctx):
    # Long blocks trigger length; short blocks return real JSON with grounded evidence
    text = "\n\n".join(f"第{i}项：赵六需在{5 + i}天内完成支付网关联调并提交验收报告。" for i in range(6))
    calls = []

    def trunc_fn(req):
        t = req.user_payload["text"]
        calls.append(t)
        if len(t) > 45:
            return RawProviderResponse(text='{"items":[{"title":"半截"', prompt_tokens=100, completion_tokens=500, finish_reason="length")
        s = next((ln.strip() for ln in t.splitlines() if ln.strip()), "")
        return {"items": [{"title": s[:12], "kind": "task", "evidence_quote": s}]}

    fp = FakeProvider(by_purpose={"material_extract": trunc_fn})
    res = run_material_pipeline(material_ctx, text=text, gateway=_gw(material_ctx.db_path, fp), chunk_chars=200, max_tokens=512, do_gap_fill=False, do_cluster_naming=False)
    assert res["status"] == "succeeded"
    assert res["stats"]["truncations"] > 0 and res["stats"]["resplits"] > 0
    assert all("半截" not in str(c["title"]) for c in res["candidates"])
    assert res["counts"]["total"] >= 1
    with engine.connection(material_ctx.db_path, readonly=True) as conn:
        cache_n = int(conn.execute("SELECT COUNT(*) FROM ai_cache WHERE kind='material_extract'").fetchone()[0])
    assert cache_n >= 2

    # Single-sentence block with boosted retry on length
    single_text = "研发团队负责人张三须在七个工作日内完成支付网关重构联调并提交完整验收测试报告文档"
    boost_tokens = []

    def boost_fn(req):
        boost_tokens.append(req.max_tokens)
        if req.max_tokens < 1024:
            return RawProviderResponse(text="{\"items\":[", prompt_tokens=50, completion_tokens=50, finish_reason="length")
        return {"items": [{"title": "完成支付网关重构联调", "kind": "task", "evidence_quote": "完成支付网关重构联调"}]}

    db2 = material_ctx.db_path
    fp2 = FakeProvider(by_purpose={"material_extract": boost_fn})
    res2 = run_material_pipeline(material_ctx, text=single_text, gateway=_gw(db2, fp2), chunk_chars=200, max_tokens=512, do_gap_fill=False, do_cluster_naming=False)
    assert res2["stats"]["boosted_retries"] >= 1
    assert 1024 in boost_tokens
    assert res2["status"] == "succeeded"


def test_step_checkpoint_resume_no_duplicate_requests(material_ctx):
    text = "\n\n".join(f"第{i}项工作：张三在{4 + i}天内完成独立子任务{i}并输出文档。" for i in range(6))
    db_path = material_ctx.db_path
    job_id = material_ctx.job_queue.enqueue("ai.material", {"text": text, "chunk_chars": 60})

    # Fail one specific chunk on first run with non-retryable provider error
    fail_marker = {"failed_once": False}

    def flaky(req):
        t = req.user_payload["text"]
        if "独立子任务3" in t and not fail_marker["failed_once"]:
            fail_marker["failed_once"] = True
            raise AiProviderError("持久化测试模拟块失败", retryable=False)
        line = next((ln.strip() for ln in t.splitlines() if ln.strip()), "")
        quote = line[: min(len(line), 30)]
        return {"items": [{"title": quote[:14], "kind": "task", "evidence_quote": quote}]}

    gw = _gw(db_path, FakeProvider(by_purpose={"material_extract": flaky}))
    r1 = run_material_pipeline(material_ctx, text=text, job_id=job_id, gateway=gw, chunk_chars=60, do_gap_fill=False, do_cluster_naming=False)
    assert r1["status"] == "succeeded"
    assert len(r1["failed_chunks"]) >= 1
    with engine.connection(db_path, readonly=True) as conn:
        ok_steps_before = int(conn.execute("SELECT COUNT(*) FROM ai_job_steps WHERE job_id=? AND status='succeeded'", (job_id,)).fetchone()[0])
    assert ok_steps_before >= 1

    # Resume: already succeeded steps must make 0 new requests; only failed chunk re-runs
    fp2 = FakeProvider(by_purpose={"material_extract": flaky})
    gw2 = _gw(db_path, fp2)
    r2 = run_material_pipeline(material_ctx, text=text, job_id=job_id, gateway=gw2, chunk_chars=60, do_gap_fill=False, do_cluster_naming=False)
    assert r2["status"] == "succeeded"
    assert r2["failed_chunks"] == []
    assert fp2.call_count == 1  # only the previously failed chunk re-executed
    assert len(r2["candidates"]) > len(r1["candidates"])


def test_canonical_merge_cluster_naming_fallback_and_gap_fill(material_ctx):
    # Canonical merge via pure function
    base = {
        "status": "accepted", "default_selected": True, "kind": "task", "title": "完成支付联调",
        "data": {"title": "完成支付联调", "kind": "task"},
        "evidence_quote": "证据A", "evidences": [{"quote": "证据A", "start": 0, "end": 3}],
        "reasons": [], "reason_codes": [], "evidence_start": 0, "evidence_end": 3,
    }
    dup = {**base, "data": {"title": "完成支付联调，", "kind": "task"}, "evidence_quote": "证据B", "evidences": [{"quote": "证据B", "start": 5, "end": 8}]}
    merged = merge_canonical([base, dup])
    assert len(merged) == 1 and len(merged[0]["evidences"]) == 2 and merged[0]["merged_count"] == 2

    # Cluster naming failure falls back to first title; near-duplicates get cluster_id and are not dropped
    text = "支付接口联调任务需在7天内完成并验收\n支付接口联调任务需在7天内完成和验收确认\n\n库存盘点功能需在9月1日前完成部署上线"
    texts_seen = []

    def extract_by_chunk(req):
        t = req.user_payload["text"]
        items = []
        for line in t.splitlines():
            line = line.strip()
            if line and line not in texts_seen:
                texts_seen.append(line)
                items.append({"title": line[:22], "kind": "task", "evidence_quote": line})
        return {"items": items}

    def name_fail(req):
        raise AiProviderError("命名子任务失败", retryable=False)

    def gap_fn(req):
        return {"items": []}

    fp = FakeProvider(by_purpose={"material_extract": extract_by_chunk, "material_name_cluster": name_fail, "material_gap_fill": gap_fn})
    res = run_material_pipeline(material_ctx, text=text, gateway=_gw(material_ctx.db_path, fp), chunk_chars=80, do_gap_fill=True)
    assert res["status"] == "succeeded"
    clustered = [c for c in res["candidates"] if c.get("cluster_id")]
    assert len(clustered) >= 2
    for c in clustered:
        assert c.get("cluster_name")  # non-empty fallback from first candidate title

    # Gap fill error does not break existing verified candidates
    src_with_gap = "张三需在7天内完成核心功能开发并提交报告。\n另外，财务部门务必在12月20日前完成年度预算审计签字。"

    def extract_only_first(req):
        s = "张三需在7天内完成核心功能开发并提交报告。"
        return {"items": [{"title": "完成核心功能开发", "kind": "task", "evidence_quote": s}]}

    fp_gap_err = FakeProvider(by_purpose={"material_extract": extract_only_first, "material_gap_fill": [AiProviderError("补查失败", retryable=False)]})
    res_gap_err = run_material_pipeline(material_ctx, text=src_with_gap, gateway=_gw(material_ctx.db_path, fp_gap_err), chunk_chars=500, do_cluster_naming=False)
    assert res_gap_err["status"] == "succeeded"
    assert res_gap_err["counts"]["total"] >= 1
    assert "error" in res_gap_err["gap_fill"] or res_gap_err["gap_fill"]["added"] == 0


def test_job_cancel_and_progress_events(material_ctx):
    register_ai_jobs(material_ctx)
    material_ctx.job_runner.start()
    try:
        # Cancel a queued job before it runs
        jid = material_ctx.job_queue.enqueue("ai.material", {"text": "测试取消材料"})
        material_ctx.job_queue.cancel(jid)
        assert material_ctx.job_queue.get(jid)["status"] == "cancelled"

        # Real job run with cancel_event pre-set calls pipeline -> JobCancelled handled by JobRunner
        jid2 = material_ctx.job_queue.enqueue("ai.material", {"text": "测试取消材料", "chunk_chars": 50})
        job = material_ctx.job_queue.claim(jid2, lease_seconds=10)
        assert job is not None
        from app.platform.jobs.runner import JobCancelled, JobContext

        ev = threading.Event()
        ev.set()
        jctx = JobContext(job_id=jid2, kind="ai.material", payload=json.loads(job["payload_json"]), cancel_event=ev, job=job, queue=material_ctx.job_queue)
        handler = material_ctx.job_runner.handlers["ai.material"]
        with pytest.raises(JobCancelled):
            handler(jctx)
    finally:
        material_ctx.job_runner.stop(timeout=3.0)
        material_ctx.close_services()
