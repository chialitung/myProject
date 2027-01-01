import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from uuid import uuid4

import pytest
from playwright.sync_api import expect

# v1 UI entry is hidden in v2 (code and endpoints kept intact). Skip UI-driven v1 tests
# without deleting them; API-level v1 tests in tests/integration remain active.
pytestmark = pytest.mark.skip(reason="v1 会议纪要界面已隐藏（代码与接口保留）；v2 UI 见 test_meeting_minutes_v2.py")

from app.modules.ai.config import ai_config_path, save_ai_config


def test_minutes_ui_with_loopback_provider(browser, server):
    db = server["db_path"]
    cfg = ai_config_path(db)
    previous = cfg.read_bytes() if cfg.exists() else None
    root = db.parent.parent / "meetings" / db.name
    root.mkdir(parents=True, exist_ok=True)
    key = uuid4().hex
    turns = [dict(start=0, end=48000, speaker=1, text="我反对提前上线。", final=True)]
    (root / (key + ".json")).write_text(
        json.dumps(
            dict(id=key, title="分析演示", turns=turns, created=1234567, finished=True, marks=[])
        ),
        encoding="utf8",
    )
    (root / (key + ".wav")).write_bytes(bytes(96044))
    calls = []

    class Model(BaseHTTPRequestHandler):
        def do_GET(self):
            raw = json.dumps({"models": [{"name": "ui-test", "digest": "e2e"}]}).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

        def do_POST(self):
            data = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            calls.append(data)
            if "仅整理逐人分析" in data["messages"][0]["content"]:
                rows = [
                    dict(speaker=1, category="态度", kind="明确表达", text="反对提前上线", refs=[1]),
                    dict(
                        speaker=1,
                        category="目的",
                        kind="AI推断",
                        text="可能希望维持原计划",
                        refs=[1],
                        reason="对提前上线提出异议",
                    ),
                ]
                body_obj = dict(items=rows)
            else:
                rows = [dict(speaker=0, category="议题", kind="明确表达", text="版本上线时间", refs=[json.loads(data["messages"][1]["content"])["turns"][0]["id"]])]
                body_obj = dict(items=rows)
            if self.path.endswith("/api/chat"):
                text = json.dumps(body_obj, ensure_ascii=False)
                chunks = [
                    dict(model="ui-test", done=False, message={"role": "assistant", "content": text}),
                    dict(model="ui-test", done=True, done_reason="stop", message={"role": "assistant", "content": ""},
                         prompt_eval_count=20, eval_count=len(text)),
                ]
                raw = ("\n".join(json.dumps(c, ensure_ascii=False) for c in chunks) + "\n").encode()
                ctype = "application/x-ndjson"
            else:
                raw = json.dumps(
                    dict(
                        model="ui-test",
                        choices=[dict(message={"content": json.dumps(body_obj, ensure_ascii=False)}, finish_reason="stop")],
                    ),
                    ensure_ascii=False,
                ).encode()
                ctype = "application/json"
            self.send_response(200)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

    local = ThreadingHTTPServer(("127.0.0.1", 0), Model)
    threading.Thread(target=local.serve_forever, daemon=True).start()
    ctx = browser.new_context(locale="zh-CN")
    try:
        save_ai_config(
            db,
            dict(
                provider="local",
                model="ui-test",
                enabled=True,
                base_url=f"http://127.0.0.1:{local.server_port}/v1",
            ),
        )
        p = ctx.new_page()
        p.goto(server["base_url"] + "/meetings")
        p.get_by_role('button',name='历史会议',exact=True).click()
        p.get_by_role('button', name='分析演示').click()
        p.get_by_role('tab',name='会议纪要').click()
        trigger = p.get_by_role("button", name="会议纪要与分析")
        expect(trigger).to_be_enabled()
        popup = p.get_by_role("dialog", name="生成会议纪要与分析？", exact=True)
        trigger.press("Enter")
        expect(popup.get_by_role("button", name="取消")).to_be_focused()
        p.keyboard.press("Escape")
        expect(trigger).to_be_focused()
        for width in [1440, 1280, 1024, 800, 390]:
            p.set_viewport_size({"width": width, "height": 844})
            trigger.click()
            expect(popup).to_be_in_viewport(ratio=1)
            expect(popup).not_to_contain_text("本地服务")
            expect(popup).not_to_contain_text("ui-test")
            popup.get_by_role("button", name="取消").click()
            expect(popup).to_have_count(0)
        trigger.click()
        p.get_by_role("heading", name="会议纪要",exact=True).click()
        expect(popup).to_have_count(0)
        assert not calls
        trigger.click()
        with p.expect_request(lambda r: r.url.endswith('/analysis') and r.method=='POST') as req:
            popup.get_by_text("确认生成", exact=True).click()
        assert req.value.post_data_json['allow_external'] is False
        area = p.get_by_role("region", name="会议分析")
        expect(area.get_by_text("版本上线时间")).to_be_visible(timeout=15000)
        p.get_by_role("tab", name="转录文字").click()
        p.get_by_role("tab", name="会议纪要").click()
        expect(area.get_by_text("版本上线时间")).to_be_visible()
        area.get_by_role("button", name="重新分析").click()
        p.get_by_role("dialog", name="重新生成会议纪要与分析？").get_by_role("button", name="取消").click()
        p.get_by_role('tab',name='参会人分析').click()
        area.get_by_role("combobox", name="参会人").click()
        p.get_by_role("option", name="说话人 1").click()
        expect(area.get_by_text("AI推断")).to_be_visible()
        expect(area.get_by_text("明确表达")).to_be_visible()
        area.locator("summary").last.click()
        expect(area.locator("blockquote").last).to_contain_text("我反对提前上线。")
        with p.expect_download() as dl:
            area.get_by_text("导出纪要与分析").click()
        doc = dl.value.path().read_text(encoding="utf8")
        assert "可能希望维持原计划" in doc and "推断理由" in doc and "我反对提前上线。" in doc
        for w in [1440, 1280, 1024, 800, 390]:
            p.set_viewport_size({"width": w, "height": 844})
            assert p.evaluate("document.documentElement.scrollWidth <= innerWidth")
        assert len(calls) == 2  # meeting-15: personal round-1 (6000-char batch) + minutes; no model self-review round
        assert all("仅整理逐人分析（复核）" not in c["messages"][0]["content"] for c in calls)
        assert all(c.get("options", {}).get("num_predict") == -1 for c in calls)
        assert all(c.get("options", {}).get("num_ctx", 0) >= 32768 for c in calls)
        with p.expect_response("**/session/close"):
            p.locator(".ui-back-link").click()
    finally:
        ctx.close()
        local.shutdown()
        local.server_close()
        if previous is None:
            cfg.unlink(missing_ok=True)
        else:
            cfg.write_bytes(previous)


def test_external_minutes_confirmation(browser, isolated_server):
    db = isolated_server['db_path']
    root = db.parent.parent / 'meetings' / db.name
    root.mkdir(parents=True, exist_ok=True)
    key = uuid4().hex
    item = dict(id=key, title='外发确认样例', created=1, finished=True, marks=[],
                turns=[dict(start=0, end=16000, text='模拟发言', speaker=1)])
    (root/(key+'.json')).write_text(json.dumps(item))
    page = browser.new_page(locale='zh-CN')
    sent = []

    def intercept(route):
        if route.request.method == 'POST':
            sent.append(route.request.post_data_json)
            route.fulfill(status=409, json={'error': {'message': '模拟提交失败'}})
        else:
            route.fulfill(json=dict(state='idle', external=True, target='api.deepseek.com',
                                    model='deepseek-flash', result=None))

    try:
        page.route('**/meetings/'+key+'/analysis', intercept)
        page.goto(isolated_server['base_url']+'/meetings')
        page.get_by_role('button',name='历史会议',exact=True).click()
        page.get_by_role('button', name='外发确认样例').click()
        page.get_by_role('tab',name='参会人分析').click()
        trigger = page.get_by_role('button', name='会议纪要与分析')
        trigger.click()
        popup = page.get_by_role('dialog', name='生成会议纪要与分析？')
        expect(popup).not_to_contain_text('api.deepseek.com')
        expect(popup).not_to_contain_text('发言原文')
        popup.get_by_role('button', name='取消').click()
        assert not sent
        trigger.click()
        popup.get_by_role('button', name='同意外发并生成').click()
        expect(page.get_by_text('模拟提交失败')).to_be_visible()
        assert sent == [dict(allow_external=True, target='api.deepseek.com', model='deepseek-flash')]
        trigger.click()
        expect(popup).to_be_visible()
    finally:
        page.close()


def test_summary_tier_selector_sends_explicit_tier_and_tier_target(browser, isolated_server):
    key = uuid4().hex
    root = isolated_server["db_path"].parent.parent / "meetings" / isolated_server["db_path"].name
    root.mkdir(parents=True, exist_ok=True)
    (root / (key + ".json")).write_text(
        json.dumps(dict(id=key, title="档位选择样例", created=1, finished=True, marks=[],
                        turns=[dict(start=0, end=16000, text="模拟发言", speaker=1)])),
        encoding="utf8",
    )
    page = browser.new_page(locale="zh-CN")
    posted = []
    tiers = [
        dict(key="normal", label="普通总结", model="qwen3.5:4b", target="127.0.0.1",
             external=False, available=True, hint="本机 Ollama 运行，不发送外部接口，不消耗 API 费用"),
        dict(key="advanced", label="高级总结", model="deepseek-flash", target="api.deepseek.com",
             external=True, available=True, hint="DeepSeek V4.1 Flash，发言文本将外发至官方接口并产生费用"),
    ]

    def intercept(route):
        if route.request.method == "POST":
            posted.append(route.request.post_data_json)
            route.fulfill(status=200, json={"state": "running", "part": 1, "total": 1})
        else:
            route.fulfill(json=dict(state="idle", external=False, target="127.0.0.1",
                                    model="qwen3.5:4b", tiers=tiers, result=None))

    try:
        page.route("**/meetings/" + key + "/analysis", intercept)
        page.goto(isolated_server["base_url"] + "/meetings")
        page.get_by_role("button", name="历史会议", exact=True).click()
        page.get_by_role("button", name="档位选择样例").click()
        page.get_by_role("tab", name="会议纪要", exact=True).click()
        area = page.get_by_role("region", name="会议分析")

        # Default tier is normal local 4B; switch to advanced DeepSeek Flash.
        page.get_by_role("combobox", name="总结档位").click()
        page.get_by_role("option", name="高级总结", exact=True).click()
        page.get_by_role("button", name="会议纪要与分析", exact=True).click()
        popup = page.get_by_role("dialog", name="生成会议纪要与分析？", exact=True)
        expect(popup).to_contain_text("DeepSeek V4.1 Flash")
        with page.expect_request(lambda r: r.url.endswith("/analysis") and r.method == "POST"):
            popup.get_by_role("button", name="同意外发并生成", exact=True).click()
        assert posted == [dict(allow_external=True, model="deepseek-flash",
                               target="api.deepseek.com", tier="advanced")]
    finally:
        page.close()
