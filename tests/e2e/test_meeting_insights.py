import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from uuid import uuid4

from playwright.sync_api import expect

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
            else:
                rows = [dict(speaker=0, category="议题", kind="明确表达", text="版本上线时间", refs=[1])]
            raw = json.dumps(
                dict(
                    model="ui-test",
                    choices=[
                        dict(message={"content": json.dumps({"items": rows})}, finish_reason="stop")
                    ],
                )
            ).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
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
        p.get_by_role("combobox", name="历史录音").click()
        p.get_by_role("option", name="分析演示").click()
        p.get_by_role("button", name="生成会议分析").click()
        assert not calls
        p.get_by_text("确认生成", exact=True).click()
        area = p.get_by_role("region", name="会议分析")
        expect(area.get_by_text("版本上线时间")).to_be_visible(timeout=15000)
        area.get_by_role("combobox", name="查看分析").click()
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
        assert len(calls) == 2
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
