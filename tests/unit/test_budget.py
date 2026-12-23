from __future__ import annotations

import pytest

from app.modules.ai.gateway import (
    AiGateway,
    BudgetExceededError,
    FakeProvider,
    LlmRequest,
    recover_stale_reservations,
)
from app.modules.ai.pipeline.material import run_material_pipeline
from app.modules.ai.prompts.material_extract import SCHEMA, SYSTEM_PROMPT
from app.platform.config import paths_for_db
from app.platform.db import engine

SC = SCHEMA


def test_cost_budget_hard_stop_and_resume_with_extra_budget(db_path):
    from app.modules.ai.providers import RawProviderResponse

    def big(req):
        t = req.user_payload.get("text", "样本")
        q = t.strip().split("。")[0] + "。" if "。" in t else "需在7天内完成验收。"
        import json

        return RawProviderResponse(
            text=json.dumps({"items": [{"title": q[:18], "kind": "task", "evidence_quote": q}]}, ensure_ascii=False),
            prompt_tokens=3000,
            completion_tokens=7000,
            finish_reason="stop",
        )

    fp = FakeProvider(by_purpose={"material_extract": big})
    gw = AiGateway(db_path, paths_for_db(db_path).config_dir, provider=fp)
    ctx = __import__("app.bootstrap.context", fromlist=["AppContext"]).AppContext(db_path)
    text = "\n\n".join(f"第{i}段：需在7天内完成第{i}组验收测试并提交报告。" for i in range(20))
    job_id = ctx.job_queue.enqueue("ai.material", {"text": text, "max_cost_yuan": 0.08, "max_tokens": 500000})

    paused = run_material_pipeline(
        ctx, text=text, job_id=job_id, gateway=gw, max_tokens=2048, chunk_chars=120,
        do_gap_fill=False, do_cluster_naming=False,
    )
    assert paused["status"] == "paused_budget"
    assert ctx.job_queue.get(job_id)["status"] == "paused_budget"
    calls_after_pause = fp.call_count
    assert calls_after_pause >= 1

    # Budget stays enforced: further gateway calls on same job do not call provider
    with pytest.raises(BudgetExceededError):
        gw.complete_structured(LlmRequest("material_extract", "v1", SYSTEM_PROMPT, {"t": 1}, SC, max_tokens=2048, job_id=job_id))
    assert fp.call_count == calls_after_pause

    with engine.connection(db_path, readonly=True) as conn:
        ledger_non_released = int(conn.execute("SELECT COUNT(*) FROM ai_usage_ledger WHERE status IN ('settled','reserved')").fetchone()[0])
    assert ledger_non_released == calls_after_pause

    # Resume with extra cost budget continues and finishes remaining work

    conn = engine.connect(db_path)
    try:
        conn.execute("UPDATE ai_job_budgets SET extra_cost_yuan = extra_cost_yuan + 50 WHERE job_id=?", (job_id,))
        conn.execute("UPDATE job_queue SET status='queued', attempts=0 WHERE id=?", (job_id,))
        conn.commit()
    finally:
        conn.close()
    after = run_material_pipeline(
        ctx, text=text, job_id=job_id, gateway=gw, max_tokens=2048, chunk_chars=120,
        do_gap_fill=False, do_cluster_naming=False,
    )
    assert after["status"] == "succeeded"
    assert after["counts"]["total"] > paused["counts"]["total"]
    ctx.close_services()


def test_token_budget_and_extra_tokens(db_path):
    ctx_db = db_path
    conn = engine.connect(ctx_db)
    now = "2026-01-01T00:00:00+00:00"
    conn.execute(
        "INSERT INTO job_queue (id, kind, payload_json, status, run_at, created_at, updated_at) VALUES ('jtok', 'ai.material', '{}', 'running', ?, ?, ?)",
        (now, now, now),
    )
    conn.commit()
    conn.close()

    from app.modules.ai.providers import RawProviderResponse

    fp = FakeProvider([
        RawProviderResponse(text='{"value": 1}', prompt_tokens=3000, completion_tokens=4000),
        RawProviderResponse(text='{"value": 2}', prompt_tokens=3000, completion_tokens=4000),
    ])
    gw = AiGateway(ctx_db, paths_for_db(ctx_db).config_dir, provider=fp)
    # Seed max_tokens=5000 with est prompt ~3000 + max_tokens 2000 -> second call exceeds after settle
    conn = engine.connect(ctx_db)
    conn.execute("INSERT INTO ai_job_budgets (job_id, max_tokens, max_cost_yuan, updated_at) VALUES ('jtok', 8000, NULL, ?)", (now,))
    conn.commit()
    conn.close()

    r1 = gw.complete_structured(LlmRequest("p", "1", "s", {"a": "x" * 200}, {"type": "object"}, max_tokens=2000, job_id="jtok"))
    assert r1.data == {"value": 1}
    with pytest.raises(BudgetExceededError) as exc:
        gw.complete_structured(LlmRequest("p", "1", "s", {"a": "y" * 2000}, {"type": "object"}, max_tokens=2000, job_id="jtok"))
    assert exc.value.details["job_id"] == "jtok"

    conn = engine.connect(ctx_db)
    conn.execute("UPDATE ai_job_budgets SET extra_tokens = 50000 WHERE job_id = 'jtok'")
    conn.commit()
    conn.close()
    r2 = gw.complete_structured(LlmRequest("p", "1", "s", {"a": "y" * 2000}, {"type": "object"}, max_tokens=2000, job_id="jtok"))
    assert r2.data == {"value": 2}


def test_recover_stale_reservations_only_non_running_jobs(db_path):
    now = "2026-01-01T00:00:00+00:00"
    conn = engine.connect(db_path)
    for jid, st in (("job_running", "running"), ("job_dead", "failed")):
        conn.execute(
            "INSERT INTO job_queue (id, kind, payload_json, status, run_at, created_at, updated_at) VALUES (?, 'ai.material', '{}', ?, ?, ?, ?)",
            (jid, st, now, now, now),
        )
        conn.execute(
            "INSERT INTO ai_usage_ledger (id, job_id, provider, model, purpose, status, created_at, updated_at) VALUES (?, ?, 'fake', 'm', 'p', 'reserved', ?, ?)",
            ("l_" + jid, jid, now, now),
        )
    conn.commit()
    conn.close()

    fp = FakeProvider([])
    n = recover_stale_reservations(db_path)
    assert n == 1 and fp.call_count == 0
    with engine.connection(db_path, readonly=True) as conn:
        s_dead = conn.execute("SELECT status FROM ai_usage_ledger WHERE id='l_job_dead'").fetchone()[0]
        s_run = conn.execute("SELECT status FROM ai_usage_ledger WHERE id='l_job_running'").fetchone()[0]
    assert s_dead == "unsettled" and s_run == "reserved"

    # Explicit active_job_ids parameter
    n2 = recover_stale_reservations(db_path, active_job_ids={"job_running"})
    assert n2 == 0
