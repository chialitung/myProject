import json
from types import SimpleNamespace

import httpx
import pytest

from app.modules.ai.model_contracts import LlmRequest
from app.modules.ai.providers import OllamaNativeLocalProvider
from app.modules.meetings import insights, summary_tiers


SCHEMA = {
    "type": "object",
    "properties": {
        "items": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {"text": {"type": "string"}},
                "required": ["text"],
            },
        }
    },
    "required": ["items"],
}


def test_native_provider_uses_unlimited_predict_large_ctx_and_schema():
    seen = {}

    def handler(request):
        seen["url"] = str(request.url)
        seen["body"] = json.loads(request.content)
        return httpx.Response(
            200,
            json={
                "model": "qwen3.5:4b",
                "done": True,
                "done_reason": "stop",
                "prompt_eval_count": 120,
                "eval_count": 45,
                "message": {"role": "assistant", "content": '{"items":[{"text":" ok "}]}'},
            },
        )

    provider = OllamaNativeLocalProvider(
        base_url="http://127.0.0.1:11434/v1",
        model="qwen3.5:4b",
        transport=httpx.MockTransport(handler),
        num_ctx=32768,
    )
    req = LlmRequest(
        purpose="meeting_insights",
        prompt_version="meeting-15",
        system_prompt="系统提示",
        user_payload={"turns": [{"id": 3, "speaker": 1, "text": "我主张燕麦拿铁"}]},
        response_schema=SCHEMA,
        max_tokens=4096,
        timeout_s=600,
    )
    resp = provider.complete(req)
    assert seen["url"] == "http://127.0.0.1:11434/api/chat"
    body = seen["body"]
    assert body["think"] is False
    assert body["stream"] is True  # streaming enables the repetition watchdog
    assert body["format"] == SCHEMA
    # Output token generation is uncapped regardless of req.max_tokens.
    assert body["options"]["num_predict"] == -1
    assert body["options"]["num_ctx"] >= 32768
    assert "max_tokens" not in body
    assert provider.is_external is False
    assert provider.multipass_capable is True
    assert resp.finish_reason == "stop"
    assert resp.prompt_tokens == 120 and resp.completion_tokens == 45
    assert json.loads(resp.text)["items"][0]["text"] == " ok "


def test_native_provider_rejects_non_loopback_and_grows_ctx_for_long_input():
    with pytest.raises(Exception):
        OllamaNativeLocalProvider(base_url="https://api.deepseek.com/v1")

    seen = {}

    def handler(request):
        seen["body"] = json.loads(request.content)
        return httpx.Response(
            200,
            json={
                "done": True,
                "done_reason": "length",
                "message": {"role": "assistant", "content": '{"items":[]}'},
            },
        )

    provider = OllamaNativeLocalProvider(transport=httpx.MockTransport(handler), num_ctx=32768)
    long_text = "这是一段很长的发言内容用来测试上下文自适应扩容。" * 1500
    provider.complete(
        LlmRequest(
            purpose="meeting_insights",
            prompt_version="meeting-15",
            system_prompt="s",
            user_payload={"turns": [{"id": 1, "speaker": 1, "text": long_text}]},
            response_schema=SCHEMA,
        )
    )
    assert seen["body"]["options"]["num_ctx"] > 32768


def test_make_gateway_normal_tier_uses_native_unlimited_provider(monkeypatch):
    from pathlib import Path

    monkeypatch.setattr(
        "app.modules.meetings.summary_tiers.load_ai_config",
        lambda db: {"provider": "local", "model": "qwen3.5:4b", "base_url": "http://127.0.0.1:11434/v1", "enabled": True},
    )
    ctx = SimpleNamespace(db_path=Path("/tmp/nonexistent-native-test.sqlite3"))
    spec = summary_tiers.resolve_tier(ctx, "normal")
    gw = summary_tiers.make_gateway(ctx, spec)
    assert isinstance(gw._provider, OllamaNativeLocalProvider)
    assert gw._provider.unlimited_output is True
    assert gw._provider.num_ctx >= 32768


def test_filter_personal_stance_drops_five_objective_facts_and_meta_keeps_real_views():
    rows = [
        {"id": 1, "speaker": 1, "text": "南线货车昨天已经换了四条新轮胎。"},
        {"id": 2, "speaker": 1, "text": "上个月书屋一共借出了九百本书。"},
        {"id": 3, "speaker": 1, "text": "瑜伽垫上周已经全部消毒晾晒过了。"},
        {"id": 4, "speaker": 1, "text": "礼盒包装厂昨天寄来的五十个样品已经验过了。"},
        {"id": 5, "speaker": 1, "text": "寄养区的消毒灯管昨天已经全部换好了。"},
        {"id": 6, "speaker": 2, "text": "那就别争了，退房时间先维持十二点不变。"},
        {"id": 7, "speaker": 2, "text": "手册页数压到十六页以内怎么样，这样印刷成本好控制。"},
        {"id": 8, "speaker": 3, "text": "我只补充一句进度，没有表达支持或反对的态度。"},
        {"id": 9, "speaker": 3, "text": "月饼礼盒已经印了两千盒，我觉得这个数量正好。"},
    ]
    items = [
        dict(category="观点", speaker=1, kind="明确表达", text="南线货车昨天已经换了四条新轮胎", reason="", refs=[1]),
        dict(category="观点", speaker=1, kind="明确表达", text="上个月书屋借出九百本书", reason="", refs=[2]),
        dict(category="观点", speaker=1, kind="明确表达", text="瑜伽垫已消毒晾晒", reason="", refs=[3]),
        dict(category="观点", speaker=1, kind="明确表达", text="礼盒包装厂寄来的五十个样品已经验过", reason="", refs=[4]),
        dict(category="观点", speaker=1, kind="明确表达", text="寄养区消毒灯管已全部更换完毕", reason="", refs=[5]),
        dict(category="观点", speaker=2, kind="明确表达", text="退房时间维持十二点不变", reason="", refs=[6]),
        dict(category="观点", speaker=2, kind="明确表达", text="手册页数压到十六页以内", reason="", refs=[7]),
        dict(category="态度", speaker=3, kind="明确表达", text="未表达支持或反对态度", reason="", refs=[8]),
        dict(category="观点", speaker=3, kind="明确表达", text="两千盒数量正好", reason="", refs=[9]),
    ]
    out = insights.filter_personal_stance(items, rows)
    texts = [(x["category"], x["text"]) for x in out]
    assert len(out) == 3, texts
    assert ("观点", "退房时间维持十二点不变") in texts
    assert ("观点", "手册页数压到十六页以内") in texts
    assert ("观点", "两千盒数量正好") in texts


def test_filter_personal_stance_drops_invented_wuyiyi_keeps_real_attitudes():
    rows = [
        {"id": 1, "speaker": 1, "text": "卖品部的爆米花桶已经补货五百个了。"},
        {"id": 2, "speaker": 1, "text": "我没意见，就按这个方案办。"},
        {"id": 3, "speaker": 1, "text": "这个方案我不反对。"},
        {"id": 4, "speaker": 1, "text": "我对现在的排班不太满意。"},
    ]
    items = [
        dict(category="态度", speaker=1, kind="明确表达", text="对卖品部爆米花桶补货情况无异议", reason="", refs=[1]),
        dict(category="态度", speaker=1, kind="明确表达", text="对补货无意见", reason="", refs=[1]),
        dict(category="态度", speaker=1, kind="明确表达", text="对该方案无异议", reason="", refs=[2]),
        dict(category="态度", speaker=1, kind="明确表达", text="对方案无反对意见", reason="", refs=[3]),
        dict(category="态度", speaker=1, kind="明确表达", text="对排班不满意", reason="", refs=[4]),
    ]
    out = insights.filter_personal_stance(items, rows)
    texts = [x["text"] for x in out]
    assert "对卖品部爆米花桶补货情况无异议" not in texts
    assert "对补货无意见" not in texts
    assert "对该方案无异议" in texts
    assert "对方案无反对意见" in texts
    assert "对排班不满意" in texts


def test_analyze_multi_pass_skips_model_review_and_applies_deterministic_filter():
    rows = [
        {"id": 1, "speaker": 1, "text": "谁负责签约？"},
        {"id": 2, "speaker": 2, "text": "我主张包装箱统一换成五层瓦楞纸，承重更稳。"},
        {"id": 3, "speaker": 2, "text": "预算不能超过两千元。"},
        {"id": 4, "speaker": 1, "text": "纸箱库存昨天已经清点了，还有三百个。"},
    ]
    calls, prog = [], []

    def complete(prompt, payload, schema):
        calls.append((prompt, payload, schema))
        assert not prompt.startswith("仅整理逐人分析（复核）")
        assert "keep_indices" not in schema.get("properties", {})
        if "仅整理逐人分析" in prompt:
            sp = payload["turns"][0]["speaker"]
            items = (
                [
                    dict(category="要求", speaker=1, kind="明确表达", text="询问谁负责签约", reason="", refs=[1]),
                    dict(category="态度", speaker=1, kind="明确表达", text="对纸箱库存清点无异议", reason="", refs=[4]),
                ]
                if sp == 1
                else [
                    dict(category="观点", speaker=2, kind="明确表达", text="主张换五层瓦楞纸箱", reason="", refs=[2]),
                    dict(category="要求", speaker=2, kind="明确表达", text="预算不能超过两千元", reason="", refs=[3]),
                ]
            )
            return SimpleNamespace(data={"items": items}, model="fake", finish_reason="stop")
        return SimpleNamespace(
            data={"items": [dict(category="决议", speaker=0, kind="明确表达", text="包装箱换五层瓦楞纸", reason="", refs=[payload["turns"][0]["id"]])]},
            model="fake",
            finish_reason="stop",
        )

    result = insights.analyze(rows, complete, lambda a, b: prog.append((a, b)), tier="normal", multi_pass=True)
    personal = [c for c in result["items"] if c["speaker"]]
    # 2 speaker first-pass batches + 1 minute batch; no personal model-review round.
    assert len(calls) == 3
    texts = [x["text"] for x in personal]
    # No model review round anymore: first-pass items pass through to deterministic post-filters.
    assert "询问谁负责签约" in texts
    # Deterministic filter removes pseudo-attitude asserted over a pure fact.
    assert "对纸箱库存清点无异议" not in texts
    assert ("主张换五层瓦楞纸箱", [2]) in [(x["text"], x["refs"]) for x in personal]
    assert ("预算不能超过两千元", [3]) in [(x["text"], x["refs"]) for x in personal]
    assert result["version"] == "meeting-16"
    # Progress denominator is uniform and reaches 100%.
    assert {b for _, b in prog} == {3}
    assert prog[-1] == (3, 3)


def test_analyze_multi_pass_progress_reaches_total_when_cross_review_skipped(monkeypatch):
    # Enough text to split 2100-char minute batches into 2+ parts.
    rows = [
        {"id": i + 1, "speaker": (i % 2) + 1, "text": ("场地布置与物料核对情况说明第%d句。" % (i + 1)) * 3}
        for i in range(30)
    ]
    plan_reqs = list(insights.plan(rows, tier="normal", batch_chars=6000))
    minute_parts = sum(1 for _, kinds, _ in plan_reqs if kinds == insights.MINUTES)
    assert minute_parts > 1
    expected_total = len(plan_reqs) + 1

    def complete(prompt, payload, schema):
        if "仅整理逐人分析" in prompt:
            sp = payload["turns"][0]["speaker"]
            return SimpleNamespace(
                data={"items": [dict(category="观点", speaker=sp, kind="明确表达", text="主张按期布置场地", reason="", refs=[payload["turns"][0]["id"]])]},
                model="fake", finish_reason="stop",
            )
        tid = payload["turns"][0]["id"]
        return SimpleNamespace(
            data={"items": [dict(category="议题", speaker=0, kind="明确表达", text="场地布置情况说明", reason="", refs=[tid])]},
            model="fake", finish_reason="stop",
        )

    # Case 1: cross-batch minute evidence review is skipped -> final progress still hits (total, total).
    monkeypatch.setattr(insights.minute_review, "review_rows", lambda *a, **k: [])
    prog = []
    insights.analyze(rows, complete, lambda a, b: prog.append((a, b)), tier="normal", multi_pass=True)
    assert {b for _, b in prog} == {expected_total}
    assert prog[-1] == (expected_total, expected_total)
    assert all(prog[i][0] <= prog[i + 1][0] for i in range(len(prog) - 1))

    # Case 2: cross-batch minute review runs -> same denominator used and final (total, total).
    monkeypatch.setattr(insights.minute_review, "review_rows", lambda *a, **k: rows[:2])
    prog2 = []
    insights.analyze(rows, complete, lambda a, b: prog2.append((a, b)), tier="normal", multi_pass=True)
    assert {b for _, b in prog2} == {expected_total}
    assert prog2[-1] == (expected_total, expected_total)


def test_llm_request_per_request_presence_penalty_override():
    from app.modules.ai.model_contracts import LlmRequest as Req

    seen = []

    def handler(request):
        seen.append(json.loads(request.content))
        return httpx.Response(
            200,
            content=(json.dumps({"model": "qwen3.5:4b", "done": True, "done_reason": "stop",
                                 "prompt_eval_count": 10, "eval_count": 3,
                                 "message": {"role": "assistant", "content": '{"items":[]}'}}) + "\n").encode(),
            headers={"content-type": "application/x-ndjson"},
        )

    provider = OllamaNativeLocalProvider(transport=httpx.MockTransport(handler), presence_penalty=1.5)
    # Default request without override keeps provider default 1.5
    provider.complete(Req(purpose="meeting_insights", prompt_version="meeting-15", system_prompt="s", user_payload={}, response_schema=SCHEMA))
    # Review request with explicit override uses 0.5 and keeps num_predict=-1 & repeat_penalty=1.0
    provider.complete(Req(purpose="meeting_insights", prompt_version="meeting-15", system_prompt="s2", user_payload={}, response_schema=SCHEMA, presence_penalty=0.5))
    assert seen[0]["options"]["presence_penalty"] == 1.5
    assert seen[1]["options"]["presence_penalty"] == 0.5
    assert seen[1]["options"]["num_predict"] == -1
    assert seen[1]["options"]["repeat_penalty"] == 1.0


def test_looks_like_loop_handles_variants_and_preserves_normal_lists():
    from app.modules.ai.providers import _looks_like_loop

    assert _looks_like_loop('{"keep": [' + "  \n  " * 80)
    assert _looks_like_loop('{"items":[' + '{"category":"议题"},' * 20)
    assert _looks_like_loop('{"keep":[' + ',{"index":%d,"text":"核实包装箱数量"}' * 40 % tuple(range(40)))
    normal_numbered = '{"items":[' + ','.join(
        '{"category":"议题","speaker":0,"text":"第%d号场地已核对完成准备就绪并记录归档","refs":[%d]}' % (i, i)
        for i in range(1, 60)
    ) + ']}'
    assert not _looks_like_loop(normal_numbered)


def test_stance_markers_no_false_women_exemption_and_keep_true_modal_views():
    rows = [
        {"id": 1, "speaker": 1, "text": "我们的库存已经领了八十公斤。"},
        {"id": 2, "speaker": 1, "text": "夜班司机应改为两班倒，已经拖了三天。"},
        {"id": 3, "speaker": 1, "text": "货车已经换了新轮胎，三天搭完所有展台不现实。"},
        {"id": 4, "speaker": 1, "text": "供应商昨天已经送齐四十箱物料。"},
    ]
    sources = {r["id"]: r for r in rows}
    pure_view = {"category": "观点", "text": "我们的库存已经领了八十公斤", "refs": [1]}
    assert insights._is_pure_fact_claim(pure_view, sources) is True
    # Real modal views that contain "已经" elsewhere in the same utterance must stay protected.
    for txt, ref in [("夜班司机应改为两班倒", [2]), ("三天搭完所有展台不现实", [3])]:
        claim = {"category": "观点", "text": txt, "refs": ref}
        assert insights._is_pure_fact_claim(claim, sources) is False
    for s in ("夜班司机应改为两班倒", "不同意增加夜班编制", "猫咪和狗狗的寄养房间要彻底分开",
              "展台主通道必须留够三米宽", "没必要换全新货架，加固一下就行", "对延期方案保留意见"):
        assert insights._STANCE_MARKERS.search(s), s
    for s in ("我们的库存还有八十公斤", "供应商已经完成供货", "主要物料已经到货", "这批货昨天已经发完了吧"):
        assert not insights._STANCE_MARKERS.search(s), s


def test_filter_personal_stance_expanded_meta_and_pseudo_attitude_variants():
    rows = [
        {"id": 1, "speaker": 1, "text": "卖品部的爆米花桶已经补货五百个了。"},
        {"id": 2, "speaker": 1, "text": "我没意见，就按这个方案办。"},
        {"id": 3, "speaker": 1, "text": "这件事我无所谓。"},
    ]
    items = [
        dict(category="态度", speaker=1, kind="明确表达", text="对排班未表态", reason="", refs=[1]),
        dict(category="态度", speaker=1, kind="明确表达", text="对该方案没有表态", reason="", refs=[1]),
        dict(category="观点", speaker=1, kind="明确表达", text="对班次安排无明确态度", reason="", refs=[1]),
        dict(category="态度", speaker=1, kind="明确表达", text="对补货没有反对意见", reason="", refs=[1]),
        dict(category="态度", speaker=1, kind="明确表达", text="对该方案不持异议", reason="", refs=[1]),
        dict(category="态度", speaker=1, kind="明确表达", text="对该方案无异议", reason="", refs=[2]),
        dict(category="态度", speaker=1, kind="明确表达", text="对方案不持异议", reason="", refs=[3]),
    ]
    out = insights.filter_personal_stance(items, rows)
    kept = {c["text"] for c in out}
    assert kept == {"对该方案无异议", "对方案不持异议"}, kept


def test_production_personal_has_no_model_review_guardrail_or_topic_nameerror_swallow():
    import ast
    from pathlib import Path

    assert not hasattr(insights, "_personal_review_pass")
    assert not hasattr(insights, "_is_suspect_personal")
    src = Path(insights.__file__).read_text(encoding="utf-8")
    tree = ast.parse(src)
    # No broad `except Exception:` handler that could silently swallow a NameError.
    for node in ast.walk(tree):
        if isinstance(node, ast.ExceptHandler) and node.type is not None:
            names = []
            if isinstance(node.type, ast.Name):
                names = [node.type.id]
            elif isinstance(node.type, ast.Tuple):
                names = [e.id for e in node.type.elts if isinstance(e, ast.Name)]
            assert "Exception" not in names and "BaseException" not in names
    # _topics is not referenced anywhere in insights.py anymore.
    assert "_topics" not in src
