"""工作项、风险项、事项的进展卡片编辑/删除与草稿并入 E2E（真实后端 + 独立临时库）。"""

from __future__ import annotations

import uuid
from datetime import date

import httpx
import pytest
from playwright.sync_api import expect


class ProgressApi:
    def __init__(self, base_url: str) -> None:
        self.base = base_url
        self.client = httpx.Client(base_url=base_url, trust_env=False, timeout=20.0)
        sess = self.client.get("/api/v2/session").json()["data"]
        self.csrf = sess["csrf_token"]
        self.rev = 0
        self.client.headers.update({
            "X-CSRF-Token": self.csrf,
            "X-Requested-With": "XMLHttpRequest",
            "Origin": base_url,
        })

    def req(self, method: str, path: str, body: dict | None = None) -> dict:
        headers = {"Idempotency-Key": uuid.uuid4().hex}
        if method != "GET":
            headers["If-Match"] = f'"rev-{self.rev}"'
        r = self.client.request(method, path, json=body, headers=headers)
        payload = r.json()
        if isinstance(payload.get("revision"), int):
            self.rev = payload["revision"]
        assert r.status_code in (200, 201), f"{method} {path} -> {r.status_code}: {payload}"
        return payload

    def detail(self, kind: str, rid: int) -> dict:
        return self.req("GET", f"/api/v2/records/{kind}/{rid}")["data"]

    def seed_record(self, kind: str, progress_body: str) -> dict:
        tag = uuid.uuid4().hex[:6]
        mod = self.req("POST", "/api/v2/modules", {"name": f"进展验收模块{tag}"})["data"]
        stage = self.req("POST", "/api/v2/stages", {
            "module_id": mod["id"], "stage_key": "dev", "name": f"开发阶段{tag}",
            "plan_start": date.today().isoformat(), "plan_end": date.today().isoformat(),
        })["data"]
        data: dict
        if kind == "task":
            data = {
                "title": f"工作项进展验收{tag}", "module_id": mod["id"], "stage_id": stage["id"],
                "owner": "张三", "detail": "工作项详情", "status": "todo",
                "plan_start": date.today().isoformat(), "due_date": date.today().isoformat(),
            }
        elif kind == "risk":
            data = {
                "title": f"风险项进展验收{tag}", "desc": "风险描述内容", "module_id": mod["id"],
                "stage_id": stage["id"], "owner": "李四", "status": "open", "due": date.today().isoformat(),
            }
        else:
            data = {
                "title": f"事项进展验收{tag}", "type": "report", "detail": "事项描述内容",
                "module_id": mod["id"], "owner": "王五", "status": "open",
            }
        created = self.req("POST", "/api/v2/records", {"kind": kind, "data": data})["data"]
        rid = int(created.get("id") or created.get("item", {}).get("id"))
        self.req("PATCH", f"/api/v2/records/{kind}/{rid}", {
            "changes": {},
            "progress_add": [{"id": f"seed-{tag}", "date": date.today().isoformat(), "body": progress_body}],
        })
        return self.detail(kind, rid)


@pytest.fixture
def live_page(browser, server):
    context = browser.new_context(viewport={"width": 1440, "height": 900}, locale="zh-CN")
    page = context.new_page()
    errors: list[str] = []
    page.on("pageerror", lambda e: errors.append(str(e)))
    try:
        yield page
    finally:
        context.close()
        assert errors == [], f"pageerror: {errors}"


@pytest.mark.parametrize("kind", ["task", "risk", "agenda"])
def test_home_editor_progress_actions(server, live_page, kind: str) -> None:
    page = live_page
    api = ProgressApi(server["base_url"])
    rec = api.seed_record(kind, "初始已保存进展")
    rid = rec["id"]
    pid = rec["progress"][0]["id"]
    prefix = {"task": "tk", "risk": "rk", "agenda": "ag"}[kind]

    page.goto(f"{api.base}/?rec={kind}:{rid}")
    card = page.locator(f'.progress-entry[data-progress-id="{pid}"]')
    expect(card).to_be_visible(timeout=20000)

    # 卡片编辑立即入库
    card.get_by_test_id("progress-edit").click()
    edit_box = card.locator(".ProseMirror")
    expect(edit_box).to_be_visible()
    edit_box.click()
    page.keyboard.press("ControlOrMeta+A")
    page.keyboard.insert_text("修改后的卡片进展")
    card.get_by_test_id("progress-edit-save").click()
    expect(card.get_by_test_id("progress-edit")).to_be_visible(timeout=10000)
    expect(card).to_contain_text("修改后的卡片进展")
    bodies = [p["body"] for p in api.detail(kind, rid)["progress"]]
    assert "修改后的卡片进展" in bodies

    # 新增输入框未点暂存的草稿，点主保存直接保存
    page.locator('[data-rel-add="progress"]').click()
    page.locator(f"#{prefix}-progress-body").fill("未点暂存直接主保存的进展")
    page.locator(f"#{prefix}-save").click()
    expect(page.locator("#workspace")).to_be_hidden(timeout=15000)
    prog2 = next(p for p in api.detail(kind, rid)["progress"] if p["body"] == "未点暂存直接主保存的进展")
    page.goto(f"{api.base}/?rec={kind}:{rid}")
    expect(page.locator(f".progress-entry[data-progress-id]")).to_have_count(2, timeout=15000)
    card2 = page.locator(f'.progress-entry[data-progress-id="{prog2["id"]}"]')

    # X 二次确认：先取消，再确认删除
    card2.get_by_test_id("progress-delete").click()
    expect(page.get_by_test_id("progress-delete-confirm")).to_be_visible()
    page.get_by_test_id("progress-delete-cancel").click()
    expect(page.get_by_test_id("progress-delete-confirm")).to_be_hidden()
    assert any(p["body"] == "未点暂存直接主保存的进展" for p in api.detail(kind, rid)["progress"])

    card2.get_by_test_id("progress-delete").click()
    page.get_by_test_id("progress-delete-confirm").click()
    expect(card2).to_have_count(0, timeout=10000)
    bodies_after = [p["body"] for p in api.detail(kind, rid)["progress"]]
    assert bodies_after == ["修改后的卡片进展"]


def test_global_drawer_progress_actions(server, live_page) -> None:
    page = live_page
    api = ProgressApi(server["base_url"])
    rec = api.seed_record("task", "全局抽屉原始进展")
    rid = rec["id"]
    pid = rec["progress"][0]["id"]
    orig_title = rec["title"]

    page.goto(f"{api.base}/board?rec=task:{rid}")
    drawer = page.locator(".record-drawer").first
    expect(drawer).to_be_visible(timeout=20000)
    drawer.get_by_test_id("drawer-edit-btn").click()
    form = drawer.get_by_test_id("record-form")
    expect(form).to_be_visible(timeout=10000)

    # 修改标题但不点保存，卡片单独保存不应覆盖表单草稿也不应提前提交标题
    unsaved_title = orig_title + "-未保存修改"
    form.get_by_test_id("form-title").locator("input").fill(unsaved_title)
    card = form.locator(f'.progress-item[data-progress-id="{pid}"]')
    card.get_by_test_id("progress-edit").click()
    edit_box = card.locator(".ProseMirror").first
    expect(edit_box).to_be_visible(timeout=10000)
    edit_box.click()
    page.keyboard.press("ControlOrMeta+A")
    page.keyboard.insert_text("全局抽屉修改后进展")
    card.get_by_test_id("progress-edit-save").click()
    expect(form.locator(f'.progress-item[data-progress-id="{pid}"]')).to_contain_text("全局抽屉修改后进展", timeout=10000)
    detail_mid = api.detail("task", rid)
    assert detail_mid["title"] == orig_title
    assert detail_mid["progress"][0]["body"] == "全局抽屉修改后进展"
    expect(form.get_by_test_id("form-title").locator("input")).to_have_value(unsaved_title)

    # 输入框草稿不点添加，直接点主保存一并保存
    form.get_by_test_id("progress-body").fill("全局未点添加的草稿进展")
    drawer.get_by_test_id("form-save-btn").click()
    expect(drawer).to_have_count(0, timeout=15000)
    detail_saved = api.detail("task", rid)
    assert detail_saved["title"] == unsaved_title
    saved_bodies = [p["body"] for p in detail_saved["progress"]]
    assert "全局抽屉修改后进展" in saved_bodies and "全局未点添加的草稿进展" in saved_bodies

    # 删除确认
    page.goto(f"{api.base}/board?rec=task:{rid}")
    expect(drawer).to_be_visible(timeout=15000)
    drawer.get_by_test_id("drawer-edit-btn").click()
    form2 = drawer.get_by_test_id("record-form")
    expect(form2).to_be_visible(timeout=10000)
    del_card = form2.locator(f'.progress-item[data-progress-id="{pid}"]')
    del_card.get_by_test_id("progress-delete").click()
    expect(page.get_by_test_id("progress-delete-confirm")).to_be_visible()
    page.get_by_test_id("progress-delete-confirm").click()
    expect(del_card).to_have_count(0, timeout=10000)
    assert all(p["id"] != pid for p in api.detail("task", rid)["progress"])
