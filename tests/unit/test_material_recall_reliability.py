from __future__ import annotations

import threading
import time

import pytest

from app.bootstrap.context import AppContext
from app.modules.ai.errors import AiProviderError, BudgetExceededError
from app.modules.ai.gateway import AiGateway, FakeProvider
from app.modules.ai.pipeline.material import chunk_material, run_material_pipeline
from app.modules.ai.providers import RawProviderResponse
from app.platform.config import paths_for_db
from app.platform.db import engine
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


def _text(n: int) -> str:
    return "\n\n".join(f"项目第{i + 1}组数据分级政策要求团队完成权限核验与记录归档工作。" for i in range(n))


def _extract_one(req) -> dict:
    body = req.user_payload["text"]
    return {"items": [{"kind": "task", "title": body[:10], "quotes": [body[:24]]}]}


def _run(ctx, text: str, fp: FakeProvider, **kwargs) -> dict:
    opts = {
        "chunk_chars": 28, "do_enrich": False, "do_link_extract": False,
        "do_merge_review": False, "do_cluster_naming": False,
    }
    opts.update(kwargs)
    return run_material_pipeline(ctx, text=text, gateway=_gw(ctx, fp), **opts)


def test_consecutive_provider_errors_then_success(ctx):
    text = _text(1)
    quote = "现有数据分级政策要求项目导出必须审批留痕"
    extra = "审批负责人须在下周前完成权限台账复核"
    text = f"{quote}，{extra}。"
    fp = FakeProvider(by_purpose={
        "material_extract": {"items": [{"kind": "task", "title": "首遍候选", "quotes": [quote]}]},
        "material_recall": [
            AiProviderError("限流 sk-secret123456", retryable=True),
            TimeoutError("网络超时"),
            {"items": [{"kind": "task", "title": "补漏审批任务", "quotes": [extra]}]},
        ],
    })
    res = _run(ctx, text, fp)
    rp = res["recall_pass"]
    assert rp["failed_chunks"] == 0 and rp["retries"] == 2 and rp["provider_retries"] == 2
    assert rp["provider_attempts"] == 3 and rp["retry_errors"] == 1
    assert rp["errors"] == {"AiProviderError": 2}
    assert any(c["title"] == "补漏审批任务" for c in res["candidates"])


def test_rate_limit_recall_concurrency_bounded_two(ctx):
    text = _text(8)
    assert len(chunk_material(text, max_chars=28)) >= 6
    lock = threading.Lock()
    seen_once: set[str] = set()
    active = 0
    peak = 0

    def recall(req):
        nonlocal active, peak
        assert req.timeout_s >= 90.0
        key = req.user_payload["text"]
        with lock:
            first = key not in seen_once
            seen_once.add(key)
            active += 1
            peak = max(peak, active)
        try:
            time.sleep(0.025)
            if first:
                raise AiProviderError("模拟限流 HTTP 429", retryable=True, details={"http_status": 429})
            return {"items": []}
        finally:
            with lock:
                active -= 1

    fp = FakeProvider(by_purpose={"material_extract": _extract_one, "material_recall": recall})
    res = _run(ctx, text, fp)
    rp = res["recall_pass"]
    assert rp["failed_chunks"] == 0 and rp["concurrency"] == 2 and rp["max_concurrency_seen"] <= 2
    assert peak == 2 and rp["retries"] == len(seen_once) and rp["errors"]["AiProviderError"] == len(seen_once)


def test_permanent_error_visible_redacted_and_not_cached(ctx, monkeypatch):
    secret = "sk-liveSecret999999"
    monkeypatch.setenv("TM_BOARD2_DEEPSEEK_API_KEY", secret)
    quote = "现行审批制度要求项目负责人签署数据使用承诺"
    text = quote + "，其余内容待补充。"
    job_id = "job_recall_perm_visible"

    def bad(_req):
        raise AiProviderError(f"鉴权永久失败 {secret}", retryable=False)

    fp = FakeProvider(by_purpose={"material_extract": {"items": [{"kind": "task", "title": "首遍", "quotes": [quote[:12]]}]}, "material_recall": bad})
    r1 = _run(ctx, text, fp, job_id=job_id)
    rp = r1["recall_pass"]
    assert rp["failed_chunks"] == 1 and rp["retries"] == 3 and rp["retry_errors"] == 3
    assert rp["provider_attempts"] == 4 and rp["errors"]["AiProviderError"] == 4
    failure = rp["failures"][0]
    assert failure["error_code"] and failure["error_type"] == "AiProviderError"
    assert secret not in str(rp) and secret not in str(r1["failed_chunks"])
    assert "***REDACTED***" in failure["message"]
    with engine.connection(ctx.db_path, readonly=True) as conn:
        row = conn.execute(
            "SELECT status, error_json FROM ai_job_steps WHERE job_id = ? AND step_key LIKE '%' LIMIT 50",
            (job_id,),
        ).fetchall()
    recall_rows = [x for x in row if x[1] and "AiProviderError" in x[1]]
    assert recall_rows and all(x[0] == "failed" and secret not in x[1] for x in recall_rows)

    extra_text = "权限负责人须在月底前完成台账复核"
    text2 = text + extra_text
    fp2 = FakeProvider(by_purpose={
        "material_extract": {"items": []},
        "material_recall": {"items": [{"kind": "task", "title": "恢复后补漏", "quotes": [extra_text]}]},
    })
    r2 = _run(ctx, text2, fp2, job_id=job_id)
    assert r2["recall_pass"]["failed_chunks"] == 0
    assert any(c["title"] == "恢复后补漏" for c in r2["candidates"])


def test_invalid_json_one_format_retry_and_permanent_failure(ctx):
    quote = "客户要求系统新增批量权限审计导出能力"
    text = quote + "，具体流程还需明确。"
    fp = FakeProvider(by_purpose={
        "material_extract": {"items": [{"kind": "task", "title": "首遍", "quotes": [quote[:10]]}]},
        "material_recall": [
            RawProviderResponse(text="这不是合法JSON", finish_reason="stop"),
            lambda req: {"items": [{"kind": "requirement", "title": "审计导出需求", "quotes": [quote]}]} if req.user_payload.get("format_retry") else {"items": []},
        ],
    })
    res = _run(ctx, text, fp)
    assert res["recall_pass"]["format_retries"] == 1 and res["recall_pass"]["retries"] == 1
    assert res["recall_pass"]["failed_chunks"] == 0
    assert any(c["title"] == "审计导出需求" for c in res["candidates"])

    fp_bad = FakeProvider(by_purpose={
        "material_extract": {"items": [{"kind": "task", "title": "首遍", "quotes": [quote[:10]]}]},
        "material_recall": lambda _req: RawProviderResponse(text="坏输出", finish_reason="stop"),
    })
    r_bad = _run(ctx, text, fp_bad, job_id="job_recall_bad_json")
    assert r_bad["recall_pass"]["format_retries"] == 1 and r_bad["recall_pass"]["failed_chunks"] == 1
    assert r_bad["recall_pass"]["retry_errors"] == 1
    assert r_bad["recall_pass"]["failed_error_types"] == {"AiOutputInvalid": 1}
    assert r_bad["recall_pass"]["failures"][0]["error_type"] == "AiOutputInvalid"


def test_budget_error_never_retried_in_recall(ctx):
    quote = "现行数据政策要求项目导出文件必须加密保存"
    text = quote + "，其他流程说明。"
    calls = []

    def budget_fail(_req):
        calls.append(1)
        raise BudgetExceededError()

    fp = FakeProvider(by_purpose={
        "material_extract": {"items": [{"kind": "requirement", "title": "加密政策", "quotes": [quote[:12]], "requester": "安全部"}]},
        "material_recall": budget_fail,
    })
    res = _run(ctx, text, fp)
    assert res["status"] == "paused_budget" and len(calls) == 1
    assert res["recall_pass"]["retries"] == 0 and res["recall_pass"]["provider_retries"] == 0
    assert any(c["title"] == "加密政策" for c in res["candidates"])
