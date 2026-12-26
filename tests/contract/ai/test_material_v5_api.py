from __future__ import annotations

import json

from app.api.ai import get_ai_gateway_dep
from app.modules.ai.gateway import AiGateway, FakeProvider
from app.platform.config import paths_for_db


def _seed(ctx):
    with ctx.uow() as uow:
        uow.execute("INSERT OR IGNORE INTO modules (id, name, order_no) VALUES (1, '支付模块', 1)")
        uow.execute(
            "INSERT OR IGNORE INTO stages (id, module_id, seq, stage_key, name, order_no) "
            "VALUES (1, 1, 1, 'dev', '开发实施', 1)"
        )


def _provider():
    def extract(req):
        text = req.user_payload["text"]
        quote = "张三需在5天内完成支付接口联调并提交报告"
        if quote not in text:
            quote = text[:20]
        return {"items": [{
            "kind": "task", "title": "完成支付接口联调", "quotes": [quote],
            "temporal": "future", "certainty": "confirmed", "fact_role": "action", "origin": "inferred",
        }]}

    return FakeProvider(by_purpose={"material_extract": extract})


def test_material_jobs_accept_v5_params_and_return_stats(client, app):
    ctx = app.state.ctx
    _seed(ctx)
    fp = _provider()
    app.dependency_overrides[get_ai_gateway_dep] = lambda: AiGateway(
        ctx.db_path, paths_for_db(ctx.db_path).config_dir, provider=fp,
    )
    try:
        resp = client.post("/api/v2/ai/material/jobs", json={
            "text": "张三需在5天内完成支付接口联调并提交报告。",
            "allow_external": False,
            "extraction_mode": "high_recall",
            "relevance_policy": "strict",
            "do_precision_review": False,
            "do_precision_rules": False,
            "document_type": "述标",
            "force_extract": True,
            "do_infer_risk": True,
            "max_cost_yuan": 2.0,
        })
        assert resp.status_code == 201
        assert set(resp.json()["data"]) == {"job_id", "status"}
        jid = resp.json()["data"]["job_id"]
        payload = ctx.job_queue.get(jid)
        body = json.loads(payload["payload_json"])
        assert body["extraction_mode"] == "high_recall" and body["document_type"] == "bid"
        assert body["relevance_policy"] == "strict" and body["do_precision_review"] is False
        assert body["do_atomic_split"] is None  # None 交给 pipeline 按 balanced/非 legacy 决定
        assert body["do_precision_rules"] is False
        assert body["force_extract"] is True and body["do_infer_risk"] is True

        ctx.job_runner.start()
        try:
            assert ctx.job_runner.run_until_idle(timeout=15.0)
        finally:
            ctx.job_runner.stop(timeout=5.0)

        got = client.get(f"/api/v2/ai/jobs/{jid}")
        assert got.status_code == 200 and "revision" in got.json()
        d = got.json()["data"]
        assert d["status"] == "succeeded"
        result = d["result"]
        assert result["extraction_mode"] == "high_recall" and result["relevance_policy"] == "strict"
        assert result["do_precision_review"] is False and result["precision_review"]["llm_calls"] == 0
        assert result["do_atomic_split"] is False and result["atomic_split"]["llm_calls"] == 0
        assert result["do_precision_rules"] is False and result["precision_rules"]["enabled"] is False
        r_explicit = client.post("/api/v2/ai/material/run-sync", json={"text": "张三需在5天内完成权限核对并提交记录。", "do_atomic_split": True, "atomic_split_policy": "selective", "atomic_max_parents": 3, "do_precision_review": False})
        assert r_explicit.status_code == 200 and r_explicit.json()["data"]["do_atomic_split"] is True
        assert r_explicit.json()["data"]["atomic_split"]["enabled"] is True
        assert r_explicit.json()["data"]["atomic_split_policy"] == "selective"
        assert r_explicit.json()["data"]["atomic_max_parents"] == 3
        assert result["document_type"] == "bid" and result["do_infer_risk"] is True
        assert result["candidates"][0]["origin"] == "explicit"
        for key in ("triage", "relevance", "dedup", "enrich"):
            assert isinstance(result[key], dict)
        assert result["relevance"]["llm_calls"] == 0
    finally:
        app.dependency_overrides.pop(get_ai_gateway_dep, None)


def test_material_run_sync_v5_options_and_default_envelope(client, app):
    ctx = app.state.ctx
    _seed(ctx)
    fp = _provider()
    app.dependency_overrides[get_ai_gateway_dep] = lambda: AiGateway(
        ctx.db_path, paths_for_db(ctx.db_path).config_dir, provider=fp,
    )
    try:
        r = client.post("/api/v2/ai/material/run-sync", json={
            "text": "张三需在5天内完成支付接口联调并提交报告。",
            "extraction_mode": "high_recall", "document_type": "bid",
            "force_extract": True, "do_infer_risk": False, "do_compact_recall": False,
        })
        assert r.status_code == 200 and set(r.json()) >= {"data", "revision"}
        d = r.json()["data"]
        assert d["extraction_mode"] == "high_recall" and d["document_type"] == "bid"
        assert d["force_extract"] is True and d["do_compact_recall"] is False
        assert d["recall_pass"]["llm_calls"] == 0
        assert all(c["origin"] == "explicit" for c in d["candidates"])

        r_default = client.post("/api/v2/ai/material/run-sync", json={"text": "普通项目材料正文，无特殊类型。"})
        assert r_default.status_code == 200 and "revision" in r_default.json()
        assert r_default.json()["data"]["extraction_mode"] == "balanced"
        assert r_default.json()["data"]["relevance_policy"] == "advisory"
        assert r_default.json()["data"]["do_atomic_split"] is True
        assert r_default.json()["data"]["atomic_split_policy"] == "selective"
        assert r_default.json()["data"]["atomic_max_parents"] == 8
        assert r_default.json()["data"]["do_precision_rules"] is True
        assert r_default.json()["data"]["precision_rules"]["llm_calls"] == 0
        bad = client.post("/api/v2/ai/material/run-sync", json={
            "text": "测试材料", "extraction_mode": "invalid_mode",
        })
        assert bad.status_code in (400, 422)
    finally:
        app.dependency_overrides.pop(get_ai_gateway_dep, None)


def test_layered_sync_queued_parity_and_guards(client, app):
    ctx = app.state.ctx
    _seed(ctx)
    def group(req):
        return {"items": [dict(title="完成支付接口联调", kind="task", ids=[req.user_payload["facts"][0]["id"]],
                               layer="primary", uncertain=False, fields={"owner": "张三"})]}
    text = "张三负责完成支付接口联调。"
    provider = FakeProvider(by_purpose={
        "material_facts": {"items": [dict(line=0, quote=text, role="action", topic="接口")]},
        "material_group": group,
    })
    gw = AiGateway(ctx.db_path, paths_for_db(ctx.db_path).config_dir, provider=provider)
    app.dependency_overrides[get_ai_gateway_dep] = lambda: gw
    body = dict(text=text, pipeline_version="layered", module_id=1, kinds=["task"], max_cost_yuan=1.0)
    route = "/api/v2/ai/material/"
    try:
        for invalid in ({"pipeline_version": "future"}, {"allow_external": "false"}, {"kinds": []},
                        {"max_cost_yuan": -1}, {"module_id": 9999}):
            assert client.post(route+"jobs", json={**body, **invalid}).status_code == 422
        sync = client.post(route+"run-sync", json=body)
        assert sync.status_code == 200, sync.text
        result = sync.json()["data"]
        assert len(result["review_groups"]["primary"]) == 1
        jid = client.post(route+"jobs", json=body).json()["data"]["job_id"]
        endpoint = f"/api/v2/ai/jobs/{jid}"
        assert "result" not in client.get(endpoint + "?compact=true").json()["data"]
        ctx.job_runner.start()
        try:
            assert ctx.job_runner.run_until_idle(timeout=15.0)
        finally:
            ctx.job_runner.stop(timeout=5.0)
        queued = client.get(endpoint).json()["data"]["result"]
        assert queued["pipeline_version"] == "layered"
        assert queued["review_groups"] == result["review_groups"]
        assert queued["analysis"]["facts"] == result["analysis"]["facts"]
        assert queued["stats"]["cache_hits"] == 2
    finally:
        app.dependency_overrides.pop(get_ai_gateway_dep, None)
