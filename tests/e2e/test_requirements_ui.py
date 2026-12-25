"""2.0 需求管理恢复 1.0 布局与交互的真实后端 E2E。"""

from __future__ import annotations

import uuid

import httpx
import pytest
from playwright.sync_api import expect


class ReqSeedApi:
    def __init__(self, base_url: str) -> None:
        self.base = base_url
        self.client = httpx.Client(base_url=base_url, trust_env=False, timeout=20.0)
        sess = self.client.get("/api/v2/session").json()["data"]
        self.csrf = sess["csrf_token"]
        self.rev = int(sess.get("revision") or 0)
        self.client.headers.update({
            "X-CSRF-Token": self.csrf, "X-Requested-With": "XMLHttpRequest", "Origin": self.base,
        })

    def post(self, path: str, body: dict, match: bool = False) -> dict:
        headers = {"Idempotency-Key": uuid.uuid4().hex}
        if match:
            headers["If-Match"] = f'"rev-{self.rev}"'
        r = self.client.post(path, json=body, headers=headers)
        payload = r.json()
        if isinstance(payload.get("revision"), int):
            self.rev = payload["revision"]
        assert r.status_code in (200, 201), f"{path} -> {r.status_code}: {payload}"
        return payload["data"]


@pytest.fixture
def req_seed(server):
    api = ReqSeedApi(server["base_url"])
    mod = api.post("/api/v2/modules", {"name": f"需求UI模块{uuid.uuid4().hex[:5]}"})
    items = []
    existing_links = api.client.get("/api/v2/requirements").json()["data"]["links"]
    for title, st, ver, person in [
        ("批量导出评审记录", "review", "", "产品部"),
        ("移动审批支持离线", "scheduled", "V3.5", "销售部"),
        ("旧报表入口下线", "discarded", "", "运维部"),
    ]:
        item = {
            "id": "R" + uuid.uuid4().hex[:10].upper(), "title": title, "requester": person,
            "proposed_at": "2026-12-20", "description": "背景与验收说明", "status": st,
            "version": ver, "reason": "功能合并" if st == "discarded" else "", "module_id": mod["id"],
        }
        api.post("/api/v2/requirements/save", {"item": item, "links": existing_links, "create": True}, match=True)
        items.append(item)
    return {"api": api, "module": mod, "items": items}


@pytest.fixture
def req_page(browser, server):
    context = browser.new_context(viewport={"width": 1440, "height": 900}, locale="zh-CN", accept_downloads=True)
    page = context.new_page()
    errors: list[str] = []
    page.on("pageerror", lambda e: errors.append(str(e)))
    try:
        yield page
    finally:
        context.close()
        assert errors == [], f"pageerror: {errors}"


def test_requirements_v1_layout_filters_selection_and_deeplink(req_seed, req_page) -> None:
    page = req_page
    base = req_seed["api"].base
    page.goto(f"{base}/requirements")
    page.locator(".req-v1-page h1").filter(has_text="需求管理").wait_for()
    page.get_by_test_id("req-filter-module").select_option(str(req_seed["module"]["id"]))
    expect(page.locator(".app-shell, .sidebar-nav")).to_have_count(0)
    expect(page.locator("tr.req-item")).to_have_count(3)
    expect(page.get_by_test_id("req-drawer")).to_have_count(0)

    # 状态页签与下拉同步筛选
    tabs = page.locator("#tabs button")
    expect(tabs).to_have_count(5)
    tabs.nth(2).click()
    expect(page.get_by_test_id("req-filter-status")).to_have_value("deferred")
    expect(page.locator("tr.req-item")).to_have_count(0)
    tabs.nth(1).click()
    expect(page.locator("tr.req-item")).to_have_count(1)
    expect(page.locator("tr.req-item .badge")).to_have_text("待评估")
    tabs.nth(0).click()
    expect(page.locator("tr.req-item")).to_have_count(3)

    # 分组与勾选下载
    page.locator("#group").click()
    expect(page.locator("#group")).to_have_attribute("aria-pressed", "true")
    expect(page.locator("h3.group")).to_have_count(1)
    page.locator('input[aria-label="全选当前结果"]').check()
    expect(page.locator("#selectedCount")).to_have_text("已选 3 条")
    with page.expect_download(timeout=10000) as dl_info:
        page.locator("#download").click()
    assert dl_info.value.suggested_filename.endswith(".csv")

    # 行点击打开抽屉，Escape 关闭，深链 item 直接打开对应抽屉
    page.locator("tr.req-item").first.locator("button.req-title-btn").click()
    expect(page.get_by_test_id("req-drawer")).to_be_visible()
    page.keyboard.press("Escape")
    expect(page.get_by_test_id("req-drawer")).to_have_count(0)

    first = req_seed["items"][0]
    page.goto(f"{base}/requirements?item={first['id']}")
    expect(page.get_by_test_id("req-title")).to_have_value(first["title"])
    page.get_by_test_id("req-drawer-close").click()
    expect(page.get_by_test_id("req-drawer")).to_have_count(0)

    page.goto(f"{base}/requirements?req_id={req_seed['items'][1]['id']}")
    expect(page.get_by_test_id("req-title")).to_have_value("移动审批支持离线")
