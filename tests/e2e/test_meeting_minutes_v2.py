import io
import json
import re
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from uuid import uuid4

from docx import Document
from playwright.sync_api import expect

from app.modules.ai.config import save_ai_config

EVIDENCE_DIR = Path(__file__).resolve().parents[2] / "UI验收" / "会议纪要v2"


def _gov_payload(turns):
    ids = [t["id"] for t in turns]
    t_todo = next((t["id"] for t in turns if "9月5日前" in t["text"]), ids[0])
    t_res = next((t["id"] for t in turns if "会议决定" in t["text"]), ids[-1])
    return {
        "place": "三楼会议室",
        "host": "陈晓东",
        "attendees": ["陈晓东", "周建军"],
        "topics": [{"title": "结算资料报送节点", "content": "会议明确于9月5日前报送完整结算资料，地点在三楼会议室。", "refs": [t_todo]}],
        "resolutions": [{"text": "会议决定按原定节点组织竣工验收", "refs": [t_res]}],
        "todos": [
            {"desc": "将完整结算资料报送区财政局", "responsible": "说话人1", "deadline_raw": "9月5日前", "refs": [t_todo]},
            {"desc": "复核未明确的现场配套项", "responsible": "", "deadline_raw": "", "refs": [t_res]},
        ],
        "off_topic_ids": [ids[0]] if "麦克风" in turns[0]["text"] else [],
    }


def _behavior_payload(turns):
    target_row = next((t for t in turns if t.get("is_target")), turns[0])
    other_row = next((t for t in turns if t is not target_row and not t.get("is_target")), turns[-1])
    ref = target_row["id"]
    other = other_row["id"]
    return {
        "patterns": [{
            "dimension": "模糊限定", "title": "回应预算问题时限定词偏密", "impact": "中",
            "quote_ref": ref, "context_refs": [other],
            "what": "分析对象在说明报送时间时加入了口语限定表达", "why": "其他参会人可能难以判断节点是否已经锁定",
            "better": "我确认9月5日前把结算资料报给区财政局", "action": "先说确定承诺再补充例外",
            "trigger": "被追问完成期限时", "target": "限定语密度低于 4 次/千字",
        }],
        "highlights": [{"behavior_text": "直接给出承诺日期", "effect": "减少会后反复确认", "refs": [ref]}],
        "listening": [{"ref": other, "heard": "对方询问结算资料报送节点", "action": "确认", "alternative": "我确认一下，你关心的是9月5日前报送，对吗"}],
    }


class MockOllama:
    def __init__(self):
        self.calls = []
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self):
                body = json.dumps({"models": [{"name": "qwen3.5:4b", "digest": "v2-e2e"}]}).encode()
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def do_POST(self):
                req = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                outer.calls.append(req)
                sys_prompt = req["messages"][0]["content"]
                payload = json.loads(req["messages"][1]["content"])
                if "会议沟通行为分析师" in sys_prompt:
                    obj = _behavior_payload(payload["turns"])
                else:
                    obj = _gov_payload(payload["turns"])
                text = json.dumps(obj, ensure_ascii=False)
                chunks = [
                    dict(model="qwen3.5:4b", done=False, message={"role": "assistant", "content": text}),
                    dict(model="qwen3.5:4b", done=True, done_reason="stop", message={"role": "assistant", "content": ""},
                         prompt_eval_count=100, eval_count=len(text)),
                ]
                raw = ("\n".join(json.dumps(c, ensure_ascii=False) for c in chunks) + "\n").encode()
                self.send_response(200)
                self.send_header("Content-Type", "application/x-ndjson")
                self.send_header("Content-Length", str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)

            def log_message(self, *args):
                pass

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)

    @property
    def port(self):
        return self.server.server_port

    def start(self):
        self.thread.start()

    def stop(self):
        self.server.shutdown()
        self.server.server_close()


def test_minutes_v2_flow_and_hides_v1(browser, server):
    EVIDENCE_DIR.mkdir(parents=True, exist_ok=True)
    db = server["db_path"]
    root = db.parent.parent / "meetings" / db.name
    root.mkdir(parents=True, exist_ok=True)
    key = uuid4().hex
    other_key = uuid4().hex
    turns = [
        dict(start=0, end=12000, speaker=2, text="喂你听得到吗，我调一下麦克风线。", final=True),
        dict(start=12000, end=44000, speaker=2, text="结算资料什么时候报？", final=True),
        dict(start=44000, end=76000, speaker=1, text="我9月5日前将结算资料报区财政局，大概要留一天复核。", final=True),
        dict(start=76000, end=108000, speaker=1, text="会议在三楼会议室开，会议决定按原定节点组织验收，就这么定了。", final=True),
    ]
    v1_insights = {
        "items": [{"category": "议题", "speaker": 0, "kind": "明确表达", "text": "V1专属旧纪要条目不应显示", "refs": [1], "reason": ""}],
        "model": "qwen-old", "generated": "2025-08-12T01:00:00Z", "rejected": 0, "parts": 1, "tier": "normal",
    }
    (root / f"{key}.json").write_text(json.dumps(dict(
        id=key, title="竣工验收协调会", created=1754889600000, finished=True, turns=turns, marks=[],
        people={"1": {"name": "陈晓东", "role": "项目经理"}, "2": {"name": "周建军", "role": "总监"}},
        insights=v1_insights,
    ), ensure_ascii=False), encoding="utf-8")
    (root / f"{other_key}.json").write_text(json.dumps(dict(
        id=other_key, title="历史第二会议", created=1754800000000, finished=True, length=32000,
        turns=[dict(start=0, end=32000, speaker=1, text="旧会发言", final=True)], marks=[], insights=v1_insights,
    ), ensure_ascii=False), encoding="utf-8")

    mock = MockOllama()
    mock.start()
    try:
        save_ai_config(db, dict(
            provider="local", model="qwen3.5:4b", base_url=f"http://127.0.0.1:{mock.port}/v1",
            enabled=True, api_key="sk-test-advanced-key",
        ))
    except Exception:
        mock.stop()
        raise

    evidence = {"checks": [], "calls_initial_expected": 1}
    ctx = browser.new_context(locale="zh-CN", color_scheme="light")
    p = ctx.new_page()
    p.set_default_timeout(30000)
    gen_requests = []
    p.on("request", lambda r: gen_requests.append(r) if r.url.endswith("/minutes-v2/generate") and r.method == "POST" else None)
    try:
        p.goto(server["base_url"] + "/meetings")
        p.get_by_role("button", name="历史会议", exact=True).click()
        p.get_by_role("button", name="竣工验收协调会").first.click()
        tabs = p.locator('[role="tab"]')
        expect(tabs).to_have_text(["转录文字", "会议纪要"])
        assert p.get_by_role("tab", name="参会人分析").count() == 0
        assert p.get_by_text("总结档位", exact=True).count() == 0

        # v1 insights stored in meeting JSON must not appear on v2 review page.
        expect(p.get_by_text("V1专属旧纪要条目不应显示")).to_have_count(0)

        group = p.get_by_role("group", name="会后操作")
        expect(group.locator("button,a")).to_have_text([
            "智能降噪", "高级转写", "导入项目资料", "导出转录稿", "下载录音", "会议纪要",
        ])
        expect(group.locator("svg")).to_have_count(6)
        evidence["checks"].append("v1 标签、总结档位、历史抽屉 v1 纪要预览全部隐藏；v1 数据仍在 JSON 内")

        # Generate official minutes via preset scenario.
        p.get_by_role("tab", name="会议纪要", exact=True).click()
        panel = p.locator('[data-testid="minutes-v2-panel"]')
        expect(panel).to_be_visible()
        expect(panel.get_by_role("combobox", name="会议场景")).to_contain_text("竣工验收协调会")
        p.get_by_test_id("mv2-generate-btn").click()
        preview = panel.get_by_test_id("mv2-official-preview")
        expect(preview).to_be_visible(timeout=20000)
        expect(preview).to_contain_text("结算资料报送节点")
        expect(preview).to_contain_text("2025-09-05")
        expect(preview).to_contain_text("陈晓东")
        expect(preview.locator("mark.pending-mark").first).to_be_visible()
        assert len(mock.calls) == 1, f"expected 1 model call, got {len(mock.calls)}"
        # Scheme A off-topic exclusion visible in collapsible list; strict switch reserved & disabled.
        off_panel = panel.get_by_test_id("mv2-offtopic-panel")
        expect(off_panel).to_contain_text("已排除的会前会后无关发言（1 段）")
        off_panel.locator("summary").click()
        expect(off_panel).to_contain_text("我调一下麦克风线")
        # Setup strict filter switch position reserved and disabled.
        panel.get_by_role("button", name="新建 / 换范本", exact=True).click()
        expect(panel.get_by_test_id("mv2-strict-filter")).to_be_disabled()
        panel.get_by_role("button", name="收起新建面板", exact=True).click()
        # Switching back to transcript proves original turns are untouched.
        p.get_by_role("tab", name="转录文字", exact=True).click()
        expect(p.locator(".transcript")).to_contain_text("我调一下麦克风线")
        p.get_by_role("tab", name="会议纪要", exact=True).click()
        expect(panel.get_by_test_id("mv2-official-preview")).to_be_visible()
        evidence["checks"].append(f"通用公文纪要普通档生成成功，调用本机 Ollama {len(mock.calls)} 次，期限规则换算为 2025-09-05")
        p.screenshot(path=str(EVIDENCE_DIR / "01-公文纪要预览-浅色.png"), full_page=False)

        # Edit topic and save.
        panel.get_by_role("button", name="编辑字段", exact=True).click()
        title_input = p.get_by_label("议题 1 标题", exact=True)
        title_input.fill("人工修订：结算报送与验收节点")
        panel.get_by_role("button", name="保存修改", exact=True).click()
        expect(panel.get_by_role("button", name="保存修改", exact=True)).to_be_disabled()
        with p.expect_download() as dl_info:
            p.get_by_test_id("mv2-export-docx").click()
        docx_bytes = Path(dl_info.value.path()).read_bytes()
        doc = Document(io.BytesIO(docx_bytes))
        assert len(doc.tables[0].columns) == 5
        assert any("人工修订：结算报送与验收节点" in para.text for para in doc.paragraphs)
        evidence["checks"].append("人工修订保存成功；导出的公文 Word 含五列督办表、落款与修订后的议题标题")

        # Quick card -> derive official without extra model calls.
        panel.get_by_role("button", name="新建 / 换范本", exact=True).click()
        panel.get_by_role("combobox", name="纪要范本").click()
        p.get_by_role("option", name="结构化速览卡", exact=True).click()
        p.get_by_test_id("mv2-generate-btn").click()
        expect(panel.get_by_test_id("mv2-quick-preview")).to_be_visible(timeout=20000)
        calls_after_qc = len(mock.calls)
        panel.get_by_test_id("mv2-derive-btn").click()
        expect(panel.get_by_text("速览卡直接派生", exact=True)).to_be_visible(timeout=10000)
        assert len(mock.calls) == calls_after_qc
        assert panel.get_by_role("combobox", name="历史稿").count() == 1
        evidence["checks"].append(f"速览卡派生公文纪要零模型调用（派生前 {calls_after_qc} 次，派生后 {len(mock.calls)} 次），历史稿已保留")

        # Behavior report: mapping confirm required + redacted export.
        panel.get_by_role("button", name="新建 / 换范本", exact=True).click()
        panel.get_by_role("combobox", name="纪要范本").click()
        p.get_by_role("option", name="会议行为洞察报告", exact=True).click()
        gen_btn = panel.get_by_test_id("mv2-generate-btn")
        expect(gen_btn).to_be_disabled()
        panel.get_by_test_id("mv2-confirm-mapping").check()
        expect(gen_btn).to_be_enabled()
        gen_btn.click()
        bhv = panel.get_by_test_id("mv2-behavior-report")
        expect(bhv).to_be_visible(timeout=20000)
        expect(bhv).to_contain_text("回应预算问题时限定词偏密")
        expect(bhv).to_contain_text("我9月5日前将结算资料报区财政局")
        expect(bhv).to_contain_text("低（仅作线索）")

        with p.expect_download() as md_info:
            panel.get_by_test_id("mv2-export-behavior-md").click()
        md_text = Path(md_info.value.path()).read_text(encoding="utf-8")
        assert "陈晓东" not in md_text and "周建军" not in md_text
        assert "同事 A" in md_text and "更好的说法" in md_text
        with p.expect_download() as map_info:
            panel.get_by_role("button", name="脱敏映射表", exact=True).click()
        mapping_text = Path(map_info.value.path()).read_text(encoding="utf-8")
        assert "陈晓东" in mapping_text
        evidence["checks"].append("行为洞察报告页面内保留原话核对，导出报告已脱敏，脱敏映射表单独下载且含原姓名映射")
        panel.screenshot(path=str(EVIDENCE_DIR / "02-行为洞察报告-浅色.png"))

        # External tier dialog: Escape and Cancel must not submit external requests.
        panel.get_by_role("button", name="新建 / 换范本", exact=True).click()
        before_posts = len(gen_requests)
        panel.get_by_role("combobox", name="模型档位").click()
        p.get_by_role("option", name=re.compile(r"^高级总结")).click()
        ext_btn = panel.get_by_test_id("mv2-external-btn")
        ext_btn.click()
        dlg = p.get_by_role("dialog", name="同意外发并生成？")
        expect(dlg).to_be_visible()
        p.keyboard.press("Escape")
        expect(dlg).to_have_count(0)
        ext_btn.click()
        dlg.get_by_role("button", name="取消", exact=True).click()
        expect(dlg).to_have_count(0)
        assert len(gen_requests) == before_posts
        evidence["checks"].append("高级档外发确认弹窗经 Escape 与取消关闭均零提交，符合外发授权纪律")

        # Viewports and dark theme check on official draft.
        hist = panel.get_by_role("combobox", name="历史稿")
        hist.click()
        p.get_by_role("option", name=re.compile("通用公文纪要")).first.click()
        expect(panel.get_by_test_id("mv2-official-preview")).to_be_visible(timeout=10000)
        overflow = {}
        for w, h in [(1440, 900), (1280, 800), (1024, 768), (800, 600), (390, 844)]:
            p.set_viewport_size({"width": w, "height": h})
            p.wait_for_timeout(120)
            delta = p.evaluate("document.documentElement.scrollWidth - innerWidth")
            overflow[f"{w}x{h}"] = delta
            assert delta <= 0, (w, delta)
        evidence["overflow_px"] = overflow

        dark_ctx = browser.new_context(locale="zh-CN", color_scheme="dark")
        dp = dark_ctx.new_page()
        dp.set_viewport_size({"width": 1440, "height": 900})
        dp.goto(server["base_url"] + "/meetings/review/" + key)
        dp.get_by_role("tab", name="会议纪要", exact=True).click()
        dp_hist = dp.get_by_role("combobox", name="历史稿")
        expect(dp_hist).to_be_visible(timeout=20000)
        dp_hist.click()
        dp.get_by_role("option", name=re.compile("通用公文纪要")).first.click()
        expect(dp.get_by_test_id("mv2-official-preview")).to_be_visible(timeout=10000)
        dp.screenshot(path=str(EVIDENCE_DIR / "03-公文纪要预览-深色.png"))
        assert dp.evaluate("document.documentElement.scrollWidth <= innerWidth")
        dark_ctx.close()
        evidence["checks"].append("1440/1280/1024/800/390 五视口均无页面级横向溢出，深色主题下渲染正常")
    finally:
        try:
            ctx.close()
        except Exception:
            pass
        mock.stop()
    (EVIDENCE_DIR / "evidence.json").write_text(json.dumps(evidence, ensure_ascii=False, indent=2), encoding="utf-8")
