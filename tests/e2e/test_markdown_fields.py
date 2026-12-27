"""Markdown 字段展示解析与源码保存的真实后端 E2E。"""

from __future__ import annotations

import time
import uuid
from datetime import date, timedelta

import httpx
import pytest
from conftest import ensure_v1_edit_mode
from playwright.sync_api import expect

TODAY = date.today()


def iso(offset: int) -> str:
    return (TODAY + timedelta(days=offset)).isoformat()


def wait_for_cond(page, fn, timeout: float = 10.0) -> None:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if fn():
            return
        page.wait_for_timeout(150)
    raise AssertionError("condition not met within timeout")


class MarkdownApi:
    def __init__(self, base_url: str) -> None:
        self.base = base_url
        self.client = httpx.Client(base_url=base_url, trust_env=False, timeout=20.0)
        sess = self.get("/api/v2/session")
        self.csrf = sess["data"]["csrf_token"]
        self.rev = int(sess.get("revision") or 0)
        self.client.headers.update({
            "X-Requested-With": "XMLHttpRequest",
            "X-CSRF-Token": self.csrf,
            "Origin": self.base,
        })

    def req(self, method: str, path: str, body=None, ok=(200, 201)) -> dict:
        headers = {"Idempotency-Key": uuid.uuid4().hex} if method not in ("GET", "HEAD", "OPTIONS") else {}
        if method in ("PATCH", "DELETE"):
            headers["If-Match"] = f'"rev-{self.rev}"'
        resp = self.client.request(method, path, json=body, headers=headers)
        payload = resp.json()
        if isinstance(payload, dict) and isinstance(payload.get("revision"), int):
            self.rev = payload["revision"]
        assert resp.status_code in ok, f"{method} {path} -> {resp.status_code}: {payload}"
        return payload

    def get(self, path: str) -> dict:
        resp = self.client.get(path)
        assert resp.status_code == 200, f"GET {path}: {resp.text[:200]}"
        payload = resp.json()
        if isinstance(payload.get("revision"), int):
            self.rev = payload["revision"]
        return payload

    def create_module(self, name: str) -> dict:
        return self.req("POST", "/api/v2/modules", {"name": name}, ok=(201,))["data"]

    def create_stage(self, module_id: int, name: str) -> dict:
        return self.req("POST", "/api/v2/stages", {
            "module_id": module_id, "stage_key": "dev", "name": name,
            "plan_start": iso(-5), "plan_end": iso(20),
        }, ok=(201,))["data"]

    def create_record(self, kind: str, data: dict) -> dict:
        return self.req("POST", "/api/v2/records", {"kind": kind, "data": data}, ok=(201,))["data"]

    def detail(self, kind: str, rid: int) -> dict:
        return self.get(f"/api/v2/records/{kind}/{rid}")["data"]


@pytest.fixture
def md_api(server) -> MarkdownApi:
    return MarkdownApi(server["base_url"])


@pytest.fixture
def md_page(browser, server):
    context = browser.new_context(viewport={"width": 1440, "height": 900}, locale="zh-CN")
    page = context.new_page()
    errors: list[str] = []
    page.on("pageerror", lambda err: errors.append(str(err)))
    try:
        yield page
    finally:
        context.close()
        assert errors == [], f"pageerror: {errors}"


def test_drawer_markdown_preview_and_form_markdown_save(md_api, md_page) -> None:
    api = md_api
    tag = uuid.uuid4().hex[:6]
    mod = api.create_module(f"MD抽屉模块{tag}")
    stg = api.create_stage(mod["id"], f"MD抽屉阶段{tag}")
    task = api.create_record("task", {
        "title": f"MD工作项{tag}", "detail": "**重点**交付\n\n- 子项甲\n- 子项乙",
        "result": "**已产出**\n\n1. 文档\n2. 代码", "status": "done",
        "actual_date": iso(0), "owner": "张三", "module_id": mod["id"], "stage_id": stg["id"],
        "due_date": iso(3), "plan_start": iso(-1),
    })
    api.req("PATCH", f"/api/v2/records/task/{task['id']}", {
        "changes": {}, "progress_add": [{"id": uuid.uuid4().hex, "date": iso(0), "body": "完成 **联调** 验证"}],
    })
    risk = api.create_record("risk", {
        "title": f"MD风险{tag}", "desc": "**高风险**影响排期", "action": "1. 先做预案\n2. 每日跟进",
        "status": "open", "owner": "王工", "module_id": mod["id"], "stage_id": stg["id"],
        "due": iso(4), "due_date": iso(4),
    })
    agenda = api.create_record("agenda", {
        "title": f"MD事项{tag}", "type": "report", "detail": "汇报背景",
        "conclusion": "**结论明确**后续跟进", "status": "done", "done_date": iso(0),
        "owner": "陈工", "module_id": mod["id"],
    })

    page = md_page
    base = api.base

    page.goto(f"{base}/board?rec=task:{task['id']}")
    drawer = page.locator(f'[data-endpoint="task:{task["id"]}"]')
    drawer.get_by_test_id("drawer-edit-btn").wait_for()
    rich_summary = drawer.locator(".rich-summary.md-content").first
    expect(rich_summary.locator("strong")).to_have_text("重点")
    expect(rich_summary.locator("li")).to_have_count(2)
    assert "**重点**" not in rich_summary.inner_text()
    result_dd = drawer.locator("dd.md-content").first
    expect(result_dd.locator("strong")).to_have_text("已产出")
    expect(result_dd.locator("ol li")).to_have_count(2)
    progress_box = drawer.locator('section[aria-label="进展"] .progress-body.md-content').first
    expect(progress_box.locator("strong")).to_have_text("联调")

    drawer.get_by_test_id("drawer-edit-btn").click()
    detail_prose = drawer.get_by_test_id("form-detail").locator(".ProseMirror")
    expect(detail_prose.locator("strong")).to_have_text("重点")
    expect(detail_prose.locator("li")).to_have_count(2)
    detail_prose.fill("**保存后重点**\n\n- 新交付物")
    expect(detail_prose.locator("strong")).to_have_text("保存后重点")
    expect(detail_prose.locator("li")).to_have_text("新交付物")
    drawer.get_by_test_id("form-save-btn").click()
    expect(drawer).to_have_count(0, timeout=10000)
    page.goto(f"{base}/board?rec=task:{task['id']}")

    expect(rich_summary.locator("strong")).to_have_text("保存后重点", timeout=10000)
    expect(rich_summary.locator("li")).to_have_text("新交付物")
    saved_task = wait_detail_field(api, "task", task["id"], "detail", lambda v: "**保存后重点**" in v)
    assert "- 新交付物" in saved_task["detail"]
    assert "<strong" not in saved_task["detail"] and "<p>" not in saved_task["detail"] and "<ul>" not in saved_task["detail"]

    page.goto(f"{base}/board?rec=risk:{risk['id']}")
    rdrawer = page.locator(f'[data-endpoint="risk:{risk["id"]}"]')
    rdrawer.get_by_test_id("drawer-edit-btn").wait_for()
    expect(rdrawer.locator(".rich-summary.md-content strong")).to_have_text("高风险")
    expect(rdrawer.locator("dd.md-content ol li")).to_have_count(2)
    assert "**高风险**" not in rdrawer.locator(".rich-summary.md-content").inner_text()

    rdrawer.get_by_test_id("drawer-edit-btn").click()
    action_prose = rdrawer.get_by_test_id("form-risk-action").locator(".ProseMirror")
    action_prose.fill("- 新措施 **加粗**\n- 第二项")
    expect(action_prose.locator("strong")).to_have_text("加粗")
    rdrawer.get_by_test_id("form-save-btn").click()
    expect(rdrawer).to_have_count(0, timeout=10000)
    page.goto(f"{base}/board?rec=risk:{risk['id']}")
    expect(rdrawer.locator("dd.md-content li strong")).to_have_text("加粗", timeout=10000)
    saved_risk = api.detail("risk", risk["id"])
    assert "**加粗**" in saved_risk["action"] and saved_risk["action"].lstrip().startswith("- ")
    assert "<strong" not in saved_risk["action"] and "<ul>" not in saved_risk["action"]

    page.goto(f"{base}/board?rec=agenda:{agenda['id']}")
    adrawer = page.locator(f'[data-endpoint="agenda:{agenda["id"]}"]')
    adrawer.get_by_test_id("drawer-edit-btn").wait_for()
    expect(adrawer.locator("dd.md-content strong")).to_have_text("结论明确")


def wait_detail_field(api: MarkdownApi, kind: str, rid: int, field: str, predicate, timeout: float = 10.0) -> dict:
    deadline = time.monotonic() + timeout
    last = api.detail(kind, rid)
    while time.monotonic() < deadline:
        if predicate(last.get(field) or ""):
            return last
        time.sleep(0.15)
        last = api.detail(kind, rid)
    raise AssertionError(f"{field} 未达到预期，最后值: {last.get(field)!r}")


def test_v1_home_markdown_editor_and_progress(md_api, md_page) -> None:
    api = md_api
    tag = uuid.uuid4().hex[:6]
    mod = api.create_module(f"MD首页模块{tag}")
    stg = api.create_stage(mod["id"], f"MD首页阶段{tag}")
    task = api.create_record("task", {
        "title": f"MD首页工作项{tag}", "detail": "**原始加粗**说明\n\n- 甲\n- 乙",
        "status": "doing", "owner": "张三", "module_id": mod["id"], "stage_id": stg["id"],
        "due_date": iso(2), "plan_start": iso(-1),
    })

    page = md_page
    page.goto(f"{api.base}/?rec=task:{task['id']}")
    ensure_v1_edit_mode(page)
    expect(page.locator("#tk-title")).to_have_value(task["title"], timeout=15000)

    detail = page.locator("#tk-detail")
    expect(detail.locator("strong")).to_have_text("原始加粗")
    expect(detail.locator("li")).to_have_count(2)
    assert "**原始加粗**" not in detail.inner_text()

    detail.fill("")
    page.locator('[data-md-field]').filter(has=detail).locator('button[data-md="bold"]').click()
    page.keyboard.type("整段加粗保存")
    expect(detail.locator("strong")).to_have_text("整段加粗保存")

    page.locator('[data-rel-add="progress"]').click()
    progress_input = page.locator("#tk-progress-body")
    progress_input.fill("**进展重点**已核对")
    expect(progress_input.locator("strong")).to_have_text("进展重点")
    page.locator('form[data-rel-form] button[type="submit"]').click()
    expect(page.locator(".progress-entry.rel-draft .md-content strong")).to_have_text("进展重点")

    page.locator("#tk-save").click()
    saved = wait_detail_field(api, "task", task["id"], "detail", lambda v: "**整段加粗保存**" in v)
    assert saved["detail"] == "**整段加粗保存**"
    body = wait_progress_body(api, task["id"])
    assert "**进展重点**" in body and "<strong" not in body


def wait_progress_body(api: MarkdownApi, rid: int, timeout: float = 10.0) -> str:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        bodies = [p.get("body", "") for p in api.detail("task", rid).get("progress") or []]
        for b in bodies:
            if "进展重点" in b:
                return b
        time.sleep(0.15)
    raise AssertionError("未找到已保存进展")


def test_markdown_xss_sanitized(md_api, md_page) -> None:
    api = md_api
    tag = uuid.uuid4().hex[:6]
    mod = api.create_module(f"MD安全模块{tag}")
    stg = api.create_stage(mod["id"], f"MD安全阶段{tag}")
    xss_detail = "**安全加粗** <img src=x onerror='window.__xss=1'> <script>window.__xss=2</script> [点我](javascript:alert(1))"
    task = api.create_record("task", {
        "title": f"MD安全任务{tag}", "detail": xss_detail, "status": "todo",
        "owner": "张三", "module_id": mod["id"], "stage_id": stg["id"],
        "due_date": iso(3), "plan_start": iso(-1),
    })

    page = md_page
    page.goto(f"{api.base}/board?rec=task:{task['id']}")
    drawer = page.locator(f'[data-endpoint="task:{task["id"]}"]')
    drawer.get_by_test_id("drawer-edit-btn").wait_for()
    summary = drawer.locator(".rich-summary.md-content").first
    expect(summary.locator("strong")).to_have_text("安全加粗")
    assert summary.locator("img, script").count() == 0
    assert summary.locator('a[href^="javascript:"]').count() == 0
    assert page.evaluate("() => window.__xss || 0") == 0

    drawer.get_by_test_id("drawer-edit-btn").click()
    prose = drawer.get_by_test_id("form-detail").locator(".ProseMirror")
    expect(prose.locator("strong")).to_have_text("安全加粗")
    assert prose.locator("img, script").count() == 0
    assert prose.locator('a[href^="javascript:"]').count() == 0
    assert page.evaluate("() => window.__xss || 0") == 0
