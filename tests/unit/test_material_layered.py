import threading
from concurrent.futures import ThreadPoolExecutor

import pytest

from app.bootstrap.context import AppContext
from app.modules.ai.errors import BudgetExceededError
from app.modules.ai.gateway import AiGateway, FakeProvider, LlmRequest, compute_cache_key
from app.modules.ai.material_v5 import triage_document
from app.modules.ai.pipeline.layered import material_groups, read_fact
from app.modules.ai.pipeline.material import chunk_material, run_material_pipeline, split_in_half_with_pos
from app.platform.config import paths_for_db
from app.platform.db import engine


def test_long_mixed_lines_and_late_action():
    text = "🌟" + "API" * 70 + "！？！\n\n" + "中文" * 55
    parts = chunk_material(text, 25)
    assert all(text[p.start_offset:p.end_offset] == p.text and len(p.text) <= 25 for p in parts)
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
        return {"items": [dict(line=r["line"], quote=r["text"], topic="菜单", role="requirement")
                          for r in req.user_payload["main"][:2]] + [{"line": 0, "quote": "虚构数字700"}]}
    def gap(req):
        r = req.user_payload["main"][-1]
        return {"items": [dict(line=r["line"], quote=r["text"], topic="评审", role="action")]}
    def group(req):
        ids = [r["id"] for r in req.user_payload["facts"]]
        return {"items": [
            dict(ids=ids[:2], title="菜单规则", layer="primary", kind="requirement", uncertain=False),
            dict(ids=ids[2:], title="评审", layer="primary", kind="task", uncertain=False, fields={"owner": "李四"}),
        ]}
    provider = FakeProvider(by_purpose={"material_facts": read, "material_gap": gap, "material_group": group})
    gw = AiGateway(db_path, paths_for_db(db_path).config_dir, provider=provider)
    try:
        for n in range(2):
            result = run_material_pipeline(ctx, text=text, gateway=gw, pipeline_version="layered", do_precision_review=False)
            assert result["stats"]["gap_added"] == 1
            assert result["stats"]["cache_hits"] == 3*n
            assert result["analysis"]["quarantine"]
            assert len(result["review_groups"]["primary"]) == 1
            card = result["candidates"][0]
            assert "填写" in card["data"]["statement"] and "内置" in card["data"]["statement"]
            assert "requester" not in card["data"]
            assert len(result["rejected_candidates"]) == 1
            for f in result["analysis"]["facts"]:
                ev = f["evidence"]
                assert text[ev["start"]:ev["end"]] == ev["quote"]
    finally:
        ctx.close_services()


def test_budget_reservation_is_atomic(db_path):
    ctx = AppContext(db_path)
    job_id = ctx.job_queue.enqueue("ai.material", {"max_tokens": 180})
    gateway = AiGateway(db_path, paths_for_db(db_path).config_dir, provider=FakeProvider(
        default={"items": []}, latency_s=0.25))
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
            assert conn.execute("SELECT COUNT(*) FROM ai_usage_ledger WHERE job_id=?", (job_id,)).fetchone()[0] == 1
    finally:
        ctx.close_services()


def test_fingerprint_covers_sampling_inputs():
    req = LlmRequest("facts", "v", "s", {}, {})
    from dataclasses import replace
    assert len({compute_cache_key("m", r) for r in (req, replace(req, system_prompt="n"),
                replace(req, max_tokens=2), replace(req, user_payload={"after": "context"}))}) == 4
