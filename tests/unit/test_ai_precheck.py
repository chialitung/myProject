from __future__ import annotations

from app.bootstrap.context import AppContext
from app.modules.ai.gateway import AiGateway, FakeProvider
from app.modules.ai.pipeline.precheck import (
    batch_precheck_with_local_first,
    deep_precheck_one,
    enforce_action_kind,
    is_polish_only,
)
from app.modules.records.application.handlers import create_record
from app.platform.config import paths_for_db


def test_polish_only_vs_business_change_classification():
    from app.modules.ai.pipeline.precheck import classify_patch_kind

    before = {"title": "完成支付接口联调工作，预算15万元", "due_date": "2026-12-20"}
    assert is_polish_only(before, {"title": "推进支付接口联调任务，预算15万元"}) is True
    assert classify_patch_kind(before, {"title": "推进支付接口联调任务，预算15万元"}) == "polish_only"
    assert classify_patch_kind(before, {"title": "推进支付接口联调任务，预算20万元"}) == "business_change"


def test_enforce_polish_only_reclassifies_numbers_dates_proper_nouns():
    b = {"title": "优化《支付网关》响应速度至30毫秒，截止2026-12-01", "owner": "张三"}
    assert enforce_action_kind("polish_only", b, {"title": "优化《支付网关》响应速度至50毫秒，截止2026-12-01"}) == ("business_change", True)
    assert enforce_action_kind("polish_only", b, {"title": "优化《支付网关》响应速度至30毫秒，截止2026-12-05"}) == ("business_change", True)
    assert enforce_action_kind("polish_only", b, {"title": "提升《其他网关》性能"}) == ("business_change", True)
    ok_kind, forced = enforce_action_kind("polish_only", b, {"title": "改进《支付网关》响应速度至30毫秒，截止2026-12-01"})
    assert ok_kind == "polish_only" and forced is False
    assert enforce_action_kind("content_edit", b, {"title": "改数字 99"}) == ("content_edit", False)


def test_precheck_local_first_cache_and_polish_forcing(db_path):
    with AppContext(db_path).uow() as uow:
        pass
    ctx = AppContext(db_path)
    with ctx.uow() as uow:
        uow.execute("INSERT INTO modules (id, name) VALUES (1, '模块A')")
        uow.execute("INSERT INTO stages (id, module_id, seq, stage_key, name) VALUES (1, 1, 1, 'dev', '开发')")

    candidate = {"title": "优化支付网关响应速度", "detail": "优化支付网关响应速度", "owner": "张三", "due_date": "2026-12-20", "stage_id": 1}
    local_only = deep_precheck_one(ctx, "task", candidate, use_ai=False)
    assert local_only["ai"] is None and local_only["cached"] is False

    fp = FakeProvider([{
        "verdict": "warning",
        "findings": [{
            "type": "polish",
            "message": "措辞润色",
            "field_patch": {"title": "提升支付网关响应效率"},
        }, {
            "type": "schedule",
            "message": "改期建议",
            "field_patch": {"due_date": "2026-12-25"},
        }],
    }])
    gw = AiGateway(db_path, paths_for_db(db_path).config_dir, provider=fp)
    r1 = deep_precheck_one(ctx, "task", candidate, gateway=gw, use_ai=True)
    assert r1["cached"] is False and r1["ai"] is not None
    assert r1["ai"]["findings"][0]["change_kind"] == "polish_only"
    assert r1["ai"]["findings"][1]["change_kind"] == "business_change"
    r2 = deep_precheck_one(ctx, "task", candidate, gateway=gw, use_ai=True)
    assert r2["cached"] is True and fp.call_count == 1
    ctx.close_services()


def test_batch_precheck_convergence_over_50_candidates(db_path):
    ctx = AppContext(db_path)
    with ctx.uow() as uow:
        uow.execute("INSERT INTO modules (id, name) VALUES (1, '模块A')")
        uow.execute("INSERT INTO stages (id, module_id, seq, stage_key, name) VALUES (1, 1, 1, 'dev', '开发')")
    for i in range(5):
        with ctx.uow() as uow:
            create_record(uow, "task", {
                "title": f"订单同步服务联调任务{i}", "stage_id": 1, "module_id": 1,
                "owner": "张三", "due_date": "2026-12-30", "detail": "已有任务详情",
            })

    items = []
    for i in range(50):
        if i < 5:
            items.append({"kind": "task", "candidate": {"title": f"订单同步服务联调任务{i}", "stage_id": 1, "module_id": 1, "owner": "李四", "due_date": "2026-12-30", "detail": "相似任务"}})
        else:
            items.append({"kind": "task", "candidate": {"title": f"独立模块建设任务序号{i}专属名称", "stage_id": 1, "module_id": 1, "owner": "王五", "due_date": "2026-12-28", "detail": "独有详情"}})

    fp = FakeProvider(by_purpose={"precheck_deep": lambda req: {"results": [{"index": it["index"], "verdict": "ok", "findings": []} for it in req.user_payload["items"]]}})
    gw = AiGateway(db_path, paths_for_db(db_path).config_dir, provider=fp)
    out = batch_precheck_with_local_first(ctx, items, gateway=gw, top_k=8)
    assert out["total"] == 50
    assert fp.call_count <= 10
    assert out["ai_llm_requests"] <= 1
    assert all(not it["sent_to_ai"] for it in out["items"] if not it["suspicious"])
    assert out["suspicious_total"] >= 5
    ctx.close_services()
