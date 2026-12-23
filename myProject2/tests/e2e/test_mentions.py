"""带 @ 按钮输入框的干系人提及功能真实后端 E2E（对齐 1.0 tests/mentions_chrome.py）。"""

from __future__ import annotations

import time
import uuid
from datetime import date, timedelta

import httpx
import pytest
from playwright.sync_api import expect

TODAY = date.today()


def iso(offset: int) -> str:
    return (TODAY + timedelta(days=offset)).isoformat()


class MentionApi:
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
        if isinstance(payload, dict) and isinstance(payload.get("revision"), int) and payload["revision"] > self.rev:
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

    def detail(self, kind: str, rid: int) -> dict:
        return self.get(f"/api/v2/records/{kind}/{rid}")["data"]


@pytest.fixture(scope="module")
def mention_seed(server):
    api = MentionApi(server["base_url"])
    people = [
        {"name": "Alex Kim", "role": "项目管理", "email": "alex@example.com", "note": "", "enabled": True},
        {"name": "June Wu", "role": "产品验收", "email": "june@example.com", "note": "", "enabled": True},
        {"name": "Old User", "role": "历史人员", "email": "old@example.com", "note": "", "enabled": False},
        {"name": "张三", "role": "研发负责人", "email": "zs@example.com", "note": "", "enabled": True},
    ]
    for p in people:
        api.req("POST", "/api/v2/stakeholders", p, ok=(201,))
    api.get("/api/v2/stakeholders")
    mod = api.req("POST", "/api/v2/modules", {"name": f"提及模块{uuid.uuid4().hex[:6]}"}, ok=(201,))["data"]
    stg = api.req("POST", "/api/v2/stages", {
        "module_id": mod["id"], "stage_key": "dev", "name": "提及阶段",
        "plan_start": iso(-5), "plan_end": iso(20),
    }, ok=(201,))["data"]
    task = api.req("POST", "/api/v2/records", {"kind": "task", "data": {
        "title": f"提及测试工作项{uuid.uuid4().hex[:6]}", "detail": "初始详情", "status": "doing",
        "owner": "张三", "module_id": mod["id"], "stage_id": stg["id"],
        "due_date": iso(2), "plan_start": iso(-1),
    }}, ok=(201,))["data"]
    return {"api": api, "task_id": task["id"], "title": task["title"]}


@pytest.fixture
def mention_page(browser, server):
    context = browser.new_context(viewport={"width": 1440, "height": 900}, locale="zh-CN")
    page = context.new_page()
    errors: list[str] = []
    page.on("pageerror", lambda e: errors.append(str(e)))
    try:
        yield page
    finally:
        context.close()
        assert errors == [], f"pageerror: {errors}"


def open_mention_task(page, seed):
    page.goto(f"{seed['api'].base}/")
    row = page.locator(f'#keywork-list .mini-row[data-task="{seed["task_id"]}"] .mini-title')
    row.wait_for()
    row.click()
    expect(page.locator("#tk-title")).to_have_value(seed["title"])
    page.locator("#tk-detail").wait_for()


def test_mention_states_keyboard_and_role_filter(mention_seed, mention_page) -> None:
    page = mention_page
    open_mention_task(page, mention_seed)
    detail = page.locator("#tk-detail")
    list_box = page.locator("#tk-detail-mentions")
    url_pattern = "**/api/v2/stakeholders"

    page.route(url_pattern, lambda r: r.fulfill(status=503, body="fail"), times=1)
    detail.fill("")
    detail.click()
    page.keyboard.insert_text("请@")
    expect(list_box).to_contain_text("名单读取失败")
    page.keyboard.press("Escape")
    expect(list_box).to_have_count(0)
    expect(detail).to_be_visible()

    page.route(url_pattern, lambda r: r.fulfill(status=200, json={"data": [], "revision": 0}), times=1)
    detail.fill("")
    detail.click()
    page.keyboard.insert_text("请联系＠")
    expect(list_box).to_contain_text("名单为空")
    page.keyboard.press("Escape")
    expect(list_box).to_have_count(0)

    detail.fill("请@不存在")
    expect(list_box).to_contain_text("没有匹配项")
    page.keyboard.press("Escape")

    detail.fill("")
    detail.click()
    page.keyboard.insert_text("@")
    expect(list_box).to_be_visible()
    active_options = list_box.locator('[role="option"]')
    expect(active_options).to_have_count(3)
    expect(list_box).not_to_contain_text("Old User")

    page.keyboard.type("验收")
    expect(active_options).to_have_count(1)
    expect(active_options.first).to_contain_text("June Wu")
    page.keyboard.press("Enter")
    expect(list_box).to_have_count(0)
    expect(detail).to_contain_text("@June Wu")
    assert detail.inner_text().strip() == "@June Wu"

    page.keyboard.type("复核")
    expect(detail).to_contain_text("@June Wu 复核")

    detail.fill("")
    detail.click()
    page.keyboard.insert_text("a@example.com")
    expect(list_box).to_have_count(0)

    detail.fill("")
    detail.click()
    page.keyboard.insert_text("请@张")
    expect(active_options).to_have_count(1)
    expect(active_options.first).to_contain_text("张三")
    active_options.first.click()
    expect(detail.locator(".stakeholder-mention")).to_have_text("@张三")


def test_mention_button_cursor_suffix_save_and_highlight(mention_seed, mention_page) -> None:
    page = mention_page
    api: MentionApi = mention_seed["api"]
    open_mention_task(page, mention_seed)
    detail = page.locator("#tk-detail")
    field = page.locator('[data-md-field]').filter(has=detail)
    mention_btn = field.locator('[data-mention-add]')
    expect(mention_btn).to_be_visible()
    list_box = page.locator("#tk-detail-mentions")

    detail.fill("请确认，明天反馈")
    detail.click()
    detail.evaluate(
        """(el) => {
            const textNode = el.querySelector('p').firstChild;
            const range = document.createRange();
            range.setStart(textNode, 1);
            range.collapse(true);
            const sel = window.getSelection();
            sel.removeAllRanges();
            sel.addRange(range);
            document.dispatchEvent(new Event('selectionchange'));
        }"""
    )
    page.wait_for_timeout(60)
    page.keyboard.insert_text("@")
    expect(list_box).to_be_visible()
    list_box.locator('[role="option"]').first.click()
    assert detail.inner_text() == "请@Alex Kim 确认，明天反馈"
    expect(detail.locator(".stakeholder-mention")).to_have_text("@Alex Kim")

    page.keyboard.press("End")
    mention_btn.click()
    expect(list_box).to_be_visible()
    expect(list_box.locator('[role="option"]')).to_have_count(3)
    page.keyboard.press("ArrowDown")
    page.keyboard.press("Enter")
    expect(detail).to_contain_text("请@Alex Kim 确认，明天反馈@June Wu ")
    assert "请@Alex Kim" in detail.inner_text()

    progress_field = page.locator('[data-md-field]').filter(has=page.locator("#tk-progress-body"))
    page.locator('[data-rel-add="progress"]').click()
    expect(progress_field.locator('[data-mention-add]')).to_be_visible()

    page.locator("#tk-save").click()
    deadline = time.monotonic() + 10
    saved_detail = ""
    while time.monotonic() < deadline:
        saved_detail = api.detail("task", mention_seed["task_id"])["detail"]
        if saved_detail.count("@") >= 2:
            break
        page.wait_for_timeout(150)
    assert "@" in saved_detail
    assert "@Alex Kim" in saved_detail and "@June Wu" in saved_detail
    assert "<span" not in saved_detail and "<strong" not in saved_detail

    page.reload()
    open_mention_task(page, mention_seed)
    expect(page.locator("#tk-detail .stakeholder-mention")).to_have_count(2)

    detail.fill('@Alex Kim 与 `@Alex Kim`')
    expect(detail.locator(".stakeholder-mention")).to_have_count(1)
    expect(detail.locator("code .stakeholder-mention")).to_have_count(0)
