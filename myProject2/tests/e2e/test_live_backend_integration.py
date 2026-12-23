"""Real end-to-end checks against the running FastAPI server without route mocks."""

from __future__ import annotations

import http.cookiejar
import json
import urllib.request
import uuid

import pytest


def _api(base_url: str, method: str, path: str, body=None, opener=None, headers=None, rev=None):
    h = {"X-Requested-With": "XMLHttpRequest"}
    if body is not None:
        h["Content-Type"] = "application/json"
    h.update(headers or {})
    if rev is not None:
        h["If-Match"] = f'"rev-{rev}"'
    if method not in ("GET", "HEAD"):
        h.setdefault("Idempotency-Key", uuid.uuid4().hex)
    req = urllib.request.Request(
        base_url + path,
        data=json.dumps(body, ensure_ascii=False).encode() if body is not None else None,
        headers=h,
        method=method,
    )
    opener = opener or urllib.request.build_opener()
    with opener.open(req, timeout=10) as resp:
        raw = json.loads(resp.read().decode())
        return resp.status, raw, dict(resp.headers)


@pytest.fixture
def seeded_live(server):
    base = server["base_url"]
    jar = http.cookiejar.CookieJar()
    opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(jar))
    _, session, _ = _api(base, "GET", "/api/v2/session", opener=opener)
    csrf = {"X-CSRF-Token": session["data"]["csrf_token"]}

    _, mod_res, _ = _api(base, "POST", "/api/v2/modules", {"name": "真实联调模块甲"}, opener, csrf)
    mid = mod_res["data"]["id"]
    _, stg_res, _ = _api(
        base, "POST", "/api/v2/stages",
        {
            "module_id": mid, "stage_key": "dev", "name": "联调开发阶段",
            "plan_start": "2026-12-01", "plan_end": "2026-12-28",
        },
        opener, csrf,
    )
    sid = stg_res["data"]["id"]
    _, task_res, _ = _api(
        base, "POST", "/api/v2/records",
        {
            "kind": "task",
            "data": {
                "title": "真实联调任务标题甲", "module_id": mid, "stage_id": sid,
                "owner": "测试员", "due_date": "2026-12-25", "detail": "真实接口写入详情",
            },
        },
        opener, csrf,
    )
    tid = task_res["data"]["id"]

    code, found, _ = _api(base, "GET", "/api/v2/search?q=%E7%9C%9F%E5%AE%9E%E8%81%94%E8%B0%83")
    assert code == 200
    assert any(r.get("title") == "真实联调任务标题甲" for r in found["data"]["records"])
    return {"base": base, "mid": mid, "sid": sid, "tid": tid}


def test_live_bootstrap_drawer_and_views(browser, runtime_errors, seeded_live):
    context = browser.new_context(viewport={"width": 1440, "height": 900}, locale="zh-CN")
    page = context.new_page()
    page.on("pageerror", lambda err: runtime_errors["pageerror"].append(str(err)))
    page.on("console", lambda msg: runtime_errors["console"].append(msg.text) if msg.type == "error" else None)
    base = seeded_live["base"]
    tid = seeded_live["tid"]
    try:
        resp = page.goto(f"{base}/?rec=task:{tid}", wait_until="domcontentloaded")
        assert resp is not None and resp.status == 200
        page.locator("body").filter(has_text="真实联调模块甲").wait_for(timeout=10000)
        page.locator("body").filter(has_text="真实联调任务标题甲").wait_for(timeout=10000)
        assert "真实联调任务标题甲" in page.locator("body").inner_text()

        for path in ("/board", "/gantt", "/settings"):
            r = page.goto(base + path, wait_until="domcontentloaded")
            assert r is not None and r.status == 200
    finally:
        context.close()

    assert runtime_errors["pageerror"] == []
    assert runtime_errors["console"] == []
