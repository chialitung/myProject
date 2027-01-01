import json

from app.modules.meetings import behavior_v2 as b


def make_item():
    return {
        "id": "b" * 32,
        "title": "周例会沟通复盘",
        "created": 1754889600000,
        "turns": [
            {"start": 0, "end": 960000, "speaker": 1, "text": "这个项目方案非常重要，我们可能要再讨论一下，嗯，大概先这样。" + "说明背景" * 60, "final": True},
            {"start": 960000, "end": 1008000, "speaker": 2, "text": "我认为预算超了？", "final": True},
            {"start": 1008000, "end": 1056000, "speaker": 1, "text": "这个方案就这样定了。", "final": True},
            {"start": 1100000, "end": 1120000, "speaker": 2, "text": "你说得对，我确认一下时间节点？", "final": True},
        ],
        "people": {},
    }


def test_compute_stats_and_labels():
    item = make_item()
    labels = b.normalize_labels({"1": "张三", "2": "张三"}, [1, 2])
    assert labels["1"] != labels["2"] and labels["1"].startswith("张三")
    labels = {"1": "张三", "2": "李四"}
    stats = b.compute_stats(item, 1, labels, min_turn=10)
    sess = stats["session"]
    me = sess["me_metrics"]
    assert me is not None
    assert me["turns"] == 2
    assert sess["all"]["李四"]["turns"] == 2
    assert sess["me"] if "me" in sess else True
    assert 0 < me["share_chars"] < 1 and me["filler_per_1k"] > 0 and me["hedge_per_1k"] > 0
    assert stats["target_speaker"] == 1


def test_behavior_validate_report_and_redaction():
    item = make_item()
    labels = {"1": "张三", "2": "李四"}
    stats = b.compute_stats(item, 1, labels, min_turn=10)
    ev_rows, ctx_info = b.select_evidence_windows(item, 1, stats)
    valid_ids = {r["id"] for r in ev_rows}
    raw = {
        "patterns": [
            {
                "dimension": "填充词", "title": "汇报时模糊限定偏多", "impact": "中",
                "quote_ref": 1, "context_refs": [2],
                "what": "分析对象在说明方案背景时多次使用大概、可能", "why": "听会者难以判断方案是否已明确",
                "better": "方案目前还有两项参数未定，我今天下班前给出确认结果", "action": "先给结论再给待定项",
                "trigger": "汇报方案进展时", "target": "填充词密度控制在每千字 5 次以下",
            },
            {
                # Invalid pattern: quote ref not in valid_ids -> dropped.
                "dimension": "发言比", "title": "无效", "impact": "高", "quote_ref": 999,
                "context_refs": [], "what": "x", "why": "y", "better": "z", "action": "z", "trigger": "x", "target": "x",
            },
        ],
        "highlights": [{"behavior_text": "快速拍板推进", "effect": "减少会期拖延", "refs": [3]}],
        "listening": [
            {"ref": 2, "heard": "对方担心预算超支", "action": "复述", "alternative": "你担心预算超支，我们先核对差额对吗"},
            # Listening ref pointing to target speaker must be dropped.
            {"ref": 1, "heard": "错", "action": "追问", "alternative": "错"},
        ],
    }
    val = b.validate_behavior(raw, item, 1, valid_ids)
    assert len(val["patterns"]) == 1 and val["patterns"][0]["quote_ref"] == 1
    assert len(val["listening"]) == 1 and val["listening"][0]["ref"] == 2

    # Add amount and ID number into what to verify redaction.
    val["patterns"][0]["why"] = "涉及 7,025 万元预算，证件号 110101199003071234"
    report = b.build_behavior_report(item, stats, val, {}, ["填充词", "打断"], ctx_info)
    assert report["header"]["strength"].startswith("低")
    assert report["patterns"][0]["quote"] == item["turns"][0]["text"]
    assert report["patterns"][0]["timestamp"] == "[00:00:00]"
    assert report["actions"][0]["script"] == val["patterns"][0]["better"]

    draft = {"behavior": report, "stats": stats}
    md = b.behavior_markdown(draft, redact=True)
    assert "张三" not in md and "李四" not in md
    assert "同事 A" in md and "本人" in md
    assert "7,025" not in md and "7025" not in md and "110101199003071234" not in md
    q = b.behavior_quality(md)
    assert q["verdict"] == "PASS", q
    assert "使用边界声明" in md

    sjson = json.loads(b.redacted_stats_json(draft))
    assert "张三" not in json.dumps(sjson, ensure_ascii=False)
    fwd, inv = b.redaction_plan(report)
    assert inv[fwd["张三"]] == "张三"
    html_text = b.behavior_html(draft, redact=True)
    assert html_text.startswith("<!DOCTYPE html>") and "<table>" in html_text
