from __future__ import annotations

import json
import stat

from app.api.ai import get_ai_gateway_dep
from app.modules.ai.config import ai_config_path
from app.modules.ai.gateway import AiGateway, FakeProvider
from app.modules.knowledge.infrastructure.vector_client import VectorUnavailable
from app.platform.config import paths_for_db


def test_settings_ai_crud_key_never_echoed_and_ssrf(client, app):
    r1 = client.get("/api/v2/settings/ai")
    assert r1.status_code == 200 and r1.headers.get("etag")
    d1 = r1.json()["data"]
    assert d1["has_api_key"] is False and "api_key" not in d1

    secret = "sk-contract-test-secret-ABCDEFGH123456"
    r2 = client.put("/api/v2/settings/ai", json={
        "provider": "deepseek", "model": "deepseek-chat", "base_url": "https://api.deepseek.com",
        "api_key": secret, "enabled": True,
    })
    assert r2.status_code == 200 and r2.json()["data"]["has_api_key"] is True
    assert secret not in r2.text
    rg = client.get("/api/v2/settings/ai")
    assert secret not in rg.text and rg.json()["data"]["model"] == "deepseek-chat"

    from app.platform.sandbox import posix_permissions_effective

    cfg_file = ai_config_path(app.state.ctx.db_path)
    assert cfg_file.is_file()
    if posix_permissions_effective(cfg_file):
        assert stat.S_IMODE(cfg_file.stat().st_mode) & 0o077 == 0
    assert json.loads(cfg_file.read_text(encoding="utf-8"))["api_key"] == secret

    # SSRF private IP & non-whitelist host blocked on save
    r_bad_ip = client.put("/api/v2/settings/ai", json={"base_url": "http://169.254.169.254/latest/meta-data"})
    assert r_bad_ip.status_code == 422
    r_bad_host = client.put("/api/v2/settings/ai", json={"base_url": "https://not-in-whitelist.evil.example/v1"})
    assert r_bad_host.status_code == 422
    # Custom domain added to allowlist succeeds
    r_custom = client.put("/api/v2/settings/ai", json={"base_url": "https://llm-gateway.company.example/v1", "allowed_hosts": ["api.deepseek.com", "llm-gateway.company.example"]})
    assert r_custom.status_code == 200

    # Explicit clear api_key
    r_clear = client.put("/api/v2/settings/ai", json={"clear_api_key": True})
    assert r_clear.status_code == 200 and r_clear.json()["data"]["has_api_key"] is False


def test_settings_ai_test_connection_consent_and_usage(client, app, monkeypatch):
    monkeypatch.delenv("TM_BOARD2_DEEPSEEK_API_KEY", raising=False)
    save_path = app.state.ctx.db_path
    from app.modules.ai.config import save_ai_config

    save_ai_config(save_path, {"provider": "deepseek", "base_url": "https://api.deepseek.com", "model": "deepseek-flash", "api_key": "sk-ext-test"})

    # External provider without confirm_external -> 403 consent error
    r1 = client.post("/api/v2/settings/ai/test", json={})
    assert r1.status_code == 403 and r1.json()["error"]["code"] == "external_consent_required"

    fp = FakeProvider({"ok": True})
    gw = AiGateway(save_path, paths_for_db(save_path).config_dir, provider=fp)
    app.dependency_overrides[get_ai_gateway_dep] = lambda: gw
    r2 = client.post("/api/v2/settings/ai/test", json={"confirm_external": True})
    assert r2.status_code == 200 and r2.json()["data"]["ok"] is True

    # Local Fake provider does not require external confirm
    r3 = client.post("/api/v2/settings/ai/test", json={})
    assert r3.status_code == 200

    # Usage ledger reflects settled call (or cache hit)
    ru = client.get("/api/v2/ai/usage")
    assert ru.status_code == 200
    u = ru.json()["data"]
    assert "by_status" in u and "prompt_tokens" in u and "completion_tokens" in u and "unsettled" in u


def test_knowledge_routes_full_flow_and_degradation(client, app):
    r0 = client.get("/api/v2/knowledge/status")
    assert r0.status_code == 200
    st0 = r0.json()["data"]
    assert st0["vector_status"] == "not_installed" and st0["degradation_reason"]

    r_doc = client.post("/api/v2/knowledge/documents", json={
        "title": "支付网关超时处置手册", "text": "支付网关超时阈值为30秒，遇到超时先查看熔断器状态，再排查下游账务服务。",
        "source_type": "document", "source_ref": "kb://manual/pay-timeout",
    })
    assert r_doc.status_code == 201, r_doc.text
    doc_id = r_doc.json()["data"]["id"]

    r_list = client.get("/api/v2/knowledge/documents")
    assert r_list.status_code == 200
    assert any(d["id"] == doc_id for d in r_list.json()["data"]["items"])

    r_search = client.post("/api/v2/knowledge/search", json={"query": "支付网关超时", "limit": 5})
    assert r_search.status_code == 200
    sd = r_search.json()["data"]
    assert sd["mode_used"] == "keyword" and sd["degradation_reason"]
    assert len(sd["hits"]) >= 1
    hit = sd["hits"][0]
    for k in ("chunk_id", "doc_id", "title", "text", "snippet", "score", "source_ref"):
        assert k in hit
    assert hit["source_ref"] == "kb://manual/pay-timeout"

    r_reindex = client.post("/api/v2/knowledge/reindex", json={})
    assert r_reindex.status_code == 200
    gen_after = r_reindex.json()["data"]["generation"]
    st_after = client.get("/api/v2/knowledge/status").json()["data"]
    assert st_after["active_generation"] == gen_after

    # Inject failing vector client -> hybrid search degrades to BM25 with Chinese reason and hits still returned
    class FailingVector:
        model = "broken"

        def status(self):
            return {"state": "ready", "configured": True, "model": "broken"}

        def embed(self, texts, timeout=None):
            raise VectorUnavailable("模拟向量 worker 超时")

        def close(self):
            pass

    app.state.ctx._vector_client = FailingVector()
    r_hybrid = client.post("/api/v2/knowledge/search", json={"query": "支付网关超时", "mode": "hybrid"})
    assert r_hybrid.status_code == 200
    hd = r_hybrid.json()["data"]
    assert hd["mode_used"] == "keyword" and hd["degradation_reason"] and len(hd["hits"]) >= 1
    app.state.ctx._vector_client = None

    # Validation errors
    assert client.post("/api/v2/knowledge/documents", json={"title": "", "text": "x"}).status_code == 422
    assert client.post("/api/v2/knowledge/search", json={"query": ""}).status_code == 422

    # Delete via POST .../delete and DELETE method both supported
    assert client.post(f"/api/v2/knowledge/documents/{doc_id}/delete").status_code == 200
    assert not any(h["doc_id"] == doc_id for h in client.post("/api/v2/knowledge/search", json={"query": "支付网关"}).json()["data"]["hits"])

    r_doc2 = client.post("/api/v2/knowledge/documents", json={"title": "第二篇文档", "text": "库存同步异常排查指南正文内容"})
    did2 = r_doc2.json()["data"]["id"]
    assert client.request("DELETE", f"/api/v2/knowledge/documents/{did2}").status_code == 200
    assert client.get(f"/api/v2/knowledge/documents/{did2}").status_code in (404, 405)
