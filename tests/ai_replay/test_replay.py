from __future__ import annotations

import json
from pathlib import Path

import pytest

from app.modules.ai.gateway import AiGateway, FakeProvider, LlmRequest, ReplayProvider
from app.modules.ai.pipeline.material import run_material_pipeline
from app.modules.ai.pipeline.narrative import build_narrative_with_llm
from app.modules.ai.pipeline.precheck import deep_precheck_one
from app.modules.ai.prompts import get_prompt
from app.modules.ai.prompts.precheck_deep import SCHEMA as PRE_SCHEMA
from app.modules.ai.prompts.precheck_deep import SYSTEM_PROMPT as PRE_SYS
from app.modules.ai.providers import ReplayMissError
from app.platform.config import paths_for_db
from evals.replay import load_case_records

ROOT = Path(__file__).resolve().parents[2]


def test_replay_provider_hash_matching_and_miss_error():
    key_payload = {"b": 2, "a": "中文"}
    r1 = LlmRequest("p", "v1", "系统提示", key_payload, {"type": "object"})
    r2_same_diff_order = LlmRequest("p", "v1", "系统提示", {"a": "中文", "b": 2}, {"type": "object"})
    rp = ReplayProvider()
    rp.register(r1, {"value": "回放命中"})
    out = rp.complete(r2_same_diff_order)
    assert json.loads(out.text)["value"] == "回放命中"

    with pytest.raises(ReplayMissError) as exc:
        rp.complete(LlmRequest("p", "v1", "不同 system", key_payload, {"type": "object"}))
    assert "未命中" in str(exc.value)


def test_static_replay_json_files_load_and_match():
    records = load_case_records(ROOT / "evals" / "replay")
    assert len(records) >= 2
    pv, sys_p, schema = get_prompt("precheck_deep")
    case_file = json.loads((ROOT / "evals/replay/precheck_polish_ok.json").read_text(encoding="utf-8"))
    entry = case_file["precheck_polish_ok"]
    req = LlmRequest(
        entry["purpose"], pv, sys_p, entry["user_payload"], schema,
    )
    rp = ReplayProvider(records=records)
    out = rp.complete(req)
    assert json.loads(out.text)["verdict"] == "ok"


def test_full_offline_replay_regression_suite(db_path):
    from app.bootstrap.context import AppContext
    from app.modules.records.application.handlers import create_record

    ctx = AppContext(db_path)
    with ctx.uow() as uow:
        uow.execute("INSERT INTO modules (id, name) VALUES (1, '模块A')")
        uow.execute("INSERT INTO stages (id, module_id, seq, stage_key, name) VALUES (1, 1, 1, 'dev', '开发')")
    with ctx.uow() as uow:
        create_record(uow, "task", {
            "title": "支付风控联调", "stage_id": 1, "module_id": 1,
            "owner": "张三", "due_date": "2026-12-20", "detail": "联调详情",
        })

    source_text = "张三需在7天内完成支付风控联调并输出报告，预算15万元。\n\n李四务必在本周内提交安全审计整改清单。"

    # Record replay responses keyed by canonical request hash for material + gap fill
    def material_case(req: LlmRequest) -> dict:
        t = req.user_payload.get("text", "")
        items = []
        for sent in t.splitlines():
            sent = sent.strip()
            if sent.startswith("张三"):
                items.append({"title": "完成支付风控联调", "kind": "task", "evidence_quote": "张三需在7天内完成支付风控联调并输出报告，预算15万元。", "owner": "张三", "due_date": "2026-12-20", "stage_id": 1})
            elif sent.startswith("李四"):
                items.append({"title": "务必本周内提交安全审计整改清单", "kind": "task", "evidence_quote": sent})
        return {"items": items}

    from app.modules.ai.prompts.material_extract import V4_PROMPT_VERSION, V4_SYSTEM_PROMPT

    pv_mat, sys_mat = V4_PROMPT_VERSION, V4_SYSTEM_PROMPT
    rp = ReplayProvider()
    gw_mat = AiGateway(db_path, paths_for_db(db_path).config_dir, provider=rp)
    # Pre-register exact expected chunk payloads (chunk_chars large enough for 1 chunk)
    expected_user = {
        "text": source_text,
        "context_before": "",
        "context_after": "",
        "kinds": ["requirement", "task", "risk", "agenda"],
        "requested_kinds": ["requirement", "task", "risk", "agenda"],
        "module_id": None,
        "module_name": None,
        "allowed_requirement_ids": [],
        "document_context": {"heading_path": ""},
    }
    r_probe = LlmRequest("material_extract", pv_mat, sys_mat, expected_user, {"x": 1})
    rp.register(r_probe, material_case(r_probe))

    res_mat = run_material_pipeline(
        ctx, text=source_text, gateway=gw_mat, chunk_chars=5000,
        prompt_version=V4_PROMPT_VERSION, do_gap_fill=False, do_cluster_naming=False,
        do_enrich=False, do_link_extract=False,
    )
    assert res_mat["status"] == "succeeded"
    assert res_mat["counts"]["total"] == 2
    assert res_mat["counts"]["accepted"] == 2, res_mat["candidates"]

    # Precheck replay via ReplayProvider
    cand = {"title": "支付风控联调", "stage_id": 1, "module_id": 1, "owner": "张三", "due_date": "2026-12-20", "detail": "联调详情"}
    from app.modules.ai.pipeline.precheck import _similar_summaries
    from app.modules.records.application.precheck_local import local_precheck

    local = local_precheck(db_path, "task", cand)
    neighbors = _similar_summaries(db_path, local)
    pre_payload = {"kind": "task", "candidate": cand, "local_issues": local["issues"], "similar_records": neighbors}
    rp_pre = ReplayProvider()
    rp_pre.register(LlmRequest("precheck_deep", pv_mat, PRE_SYS, pre_payload, PRE_SCHEMA), {"verdict": "warning", "findings": [{"type": "duplicate", "message": "存在同名相似任务", "field_patch": {"title": "支付风控联调优化"}}]})
    gw_pre = AiGateway(db_path, paths_for_db(db_path).config_dir, provider=rp_pre)
    p_out = deep_precheck_one(ctx, "task", cand, gateway=gw_pre, use_ai=True)
    assert p_out["ai"]["verdict"] == "warning"
    assert p_out["ai"]["findings"][0]["change_kind"] == "polish_only"

    # Narrative replay
    def narrative_llm(sys_p, payload, schema):
        return {"slots": [{"slot_key": s["slot_key"], "narrative_md": s["skeleton"], "cited_fact_ids": s["cited_fact_ids"]} for s in payload["slots"]]}

    n_out = build_narrative_with_llm({"f": {"fact_id": "F1", "value": 5}}, [{"slot_key": "k1", "skeleton": "共完成 5 项", "cited_fact_ids": ["F1"]}], narrative_llm)
    assert n_out["quality_review"] == "passed"

    _ = FakeProvider
    ctx.close_services()


def test_default_replay_provider_loads_evals_replay_dir():
    pv, sys_p, schema = get_prompt("precheck_deep")
    case_file = json.loads((ROOT / "evals/replay/precheck_polish_ok.json").read_text(encoding="utf-8"))
    entry = case_file["precheck_polish_ok"]
    req = LlmRequest(entry["purpose"], pv, sys_p, entry["user_payload"], schema)
    rp = ReplayProvider()
    out = rp.complete(req)
    assert json.loads(out.text)["verdict"] == "ok"


def test_deepseek_provider_reads_tm_board2_env_key(monkeypatch):
    monkeypatch.setenv("TM_BOARD2_DEEPSEEK_API_KEY", "sk-env-only-1234567890")
    monkeypatch.delenv("DEEPSEEK_API_KEY", raising=False)
    from app.modules.ai.providers import DeepSeekProvider

    p = DeepSeekProvider()
    assert p.api_key == "sk-env-only-1234567890"
