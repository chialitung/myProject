"""2.0 需求抽屉升级（隐藏编号、Markdown+@ 描述与进展、草稿式关联需求）真实后端 E2E。"""

from __future__ import annotations

import uuid
from datetime import date

import httpx
import pytest
from playwright.sync_api import expect


class DrawerUpgradeApi:
    def __init__(self, base_url: str) -> None:
        self.base = base_url
        self.client = httpx.Client(base_url=base_url, trust_env=False, timeout=20.0)
        sess = self.client.get("/api/v2/session").json()["data"]
        self.csrf = sess["csrf_token"]
        self.rev = int(sess.get("revision") or 0)
        self.client.headers.update({
            "X-CSRF-Token": self.csrf, "X-Requested-With": "XMLHttpRequest", "Origin": self.base,
        })

    def post(self, path: str, body: dict, match: bool = False, ok: tuple[int, ...] = (200, 201)) -> dict:
        headers = {"Idempotency-Key": uuid.uuid4().hex}
        if match:
            headers["If-Match"] = f'"rev-{self.rev}"'
        r = self.client.post(path, json=body, headers=headers)
        payload = r.json()
        if isinstance(payload.get("revision"), int) and payload["revision"] > 0:
            self.rev = payload["revision"]
        assert r.status_code in ok, f"{path} -> {r.status_code}: {payload}"
        return payload["data"]

    def pool(self) -> dict:
        r = self.client.get("/api/v2/requirements")
        assert r.status_code == 200, f"GET /requirements -> {r.status_code}: {r.text[:200]}"
        return r.json()["data"]


@pytest.fixture
def drawer_seed(server):
    api = DrawerUpgradeApi(server["base_url"])
    people = api.client.get("/api/v2/stakeholders").json()["data"]
    active = [p for p in people if p.get("enabled") and p.get("active") is not False]
    created_person_id = None
    if active:
        person_name = active[0]["name"]
    else:
        person_name = f"林测{uuid.uuid4().hex[:4]}"
        created = api.post("/api/v2/stakeholders", {
            "name": person_name, "role": "研发负责人",
            "email": f"{uuid.uuid4().hex[:8]}@example.com", "note": "", "enabled": True,
        }, ok=(200, 201))
        created_person_id = created.get("id")
    mod = api.post("/api/v2/modules", {"name": f"抽屉升级模块{uuid.uuid4().hex[:5]}"})
    items = []
    try:
        for title in (f"移动扫码入口{uuid.uuid4().hex[:4]}", f"报表权限收口{uuid.uuid4().hex[:4]}"):
            item = {
                "id": "R" + uuid.uuid4().hex[:10].upper(), "title": title, "requester": "产品部",
                "proposed_at": date.today().isoformat(), "description": f"{title}的使用场景说明",
                "status": "review", "version": "", "reason": "", "module_id": mod["id"],
            }
            links = list(api.pool()["links"])
            if items:
                links.append({"from": items[0]["id"], "to": item["id"], "type": "depends"})
            api.post("/api/v2/requirements/save", {"item": item, "links": links, "create": True}, match=True)
            items.append(item)
        yield {"api": api, "module": mod, "items": items, "person_name": person_name}
    finally:
        if created_person_id is not None:
            sess = api.client.get("/api/v2/session").json()
            rev = sess.get("revision") or 0
            r = api.client.post(
                f"/api/v2/stakeholders/{created_person_id}/delete",
                headers={"If-Match": f'"rev-{rev}"', "Idempotency-Key": uuid.uuid4().hex},
            )
            assert r.status_code == 200, f"cleanup stakeholder failed: {r.text}"


@pytest.fixture
def drawer_page(browser):
    context = browser.new_context(viewport={"width": 1440, "height": 900}, locale="zh-CN")
    page = context.new_page()
    errors: list[str] = []
    page.on("pageerror", lambda e: errors.append(str(e)))
    try:
        yield page
    finally:
        context.close()
        assert errors == [], f"pageerror: {errors}"


def open_new_drawer(page, base_url: str):
    page.goto(f"{base_url}/requirements")
    expect(page.get_by_test_id("req-new-btn")).to_be_visible()
    expect(page.locator("#results")).not_to_contain_text("正在加载", timeout=15000)
    page.get_by_test_id("req-new-btn").click()
    drawer = page.get_by_test_id("req-drawer")
    expect(drawer).to_be_visible()
    expect(page.locator("#req-description.ProseMirror")).to_be_visible(timeout=15000)
    expect(page.locator("#req-progress-body.ProseMirror")).to_be_visible(timeout=15000)
    return drawer


def test_drawer_hides_requirement_id(drawer_seed, drawer_page) -> None:
    drawer = open_new_drawer(drawer_page, drawer_seed["api"].base)
    expect(drawer.get_by_text("需求编号")).to_have_count(0)
    expect(drawer_page.locator('[data-testid="req-id"]')).to_have_count(0)
    expect(drawer_page.locator("textarea[data-testid='req-description']")).to_have_count(0)


def test_drawer_markdown_mention_and_staged_progress(drawer_seed, drawer_page) -> None:
    page = drawer_page
    api: DrawerUpgradeApi = drawer_seed["api"]
    person_name = drawer_seed["person_name"]
    title = f"抽屉Markdown验收{uuid.uuid4().hex[:5]}"
    drawer = open_new_drawer(page, api.base)

    expect(drawer.get_by_text("需求编号")).to_have_count(0)
    desc = page.locator("#req-description.ProseMirror")
    prog = page.locator("#req-progress-body.ProseMirror")
    desc_box = page.locator("[data-md-field]").filter(has=page.locator("#req-description"))
    prog_box = page.locator("[data-md-field]").filter(has=page.locator("#req-progress-body"))
    expect(desc_box.locator("[data-mention-add]")).to_be_visible()
    expect(prog_box.locator("[data-mention-add]")).to_be_visible()
    expect(desc_box.locator('[data-md="bold"]')).to_be_visible()

    desc.click()
    page.keyboard.insert_text("**加粗场景**")
    expect(desc.locator("strong")).to_have_text("加粗场景")
    page.keyboard.press("Enter")
    desc_box.locator("[data-mention-add]").click()
    list_box = page.locator("#req-description-mentions")
    expect(list_box).to_be_visible()
    option = list_box.locator('[role="option"]').filter(has_text=person_name).first
    expect(option).to_be_visible(timeout=10000)
    option.click()
    expect(desc.locator(".stakeholder-mention")).to_have_text(f"@{person_name}")

    prog.click()
    page.keyboard.insert_text("本周完成 **重点** 验证")
    expect(prog.locator("strong")).to_have_text("重点")
    page.get_by_test_id("req-progress-add").click()
    expect(page.locator("#entries .progress-entry-card")).to_have_count(1)
    expect(page.locator("#entries .progress-entry-card").first).to_contain_text("待保存")
    expect(page.locator("#entries .progress-entry-card .md-content strong")).to_have_text("重点")

    page.get_by_test_id("req-title").fill(title)
    page.get_by_test_id("req-requester").select_option(person_name)
    page.get_by_test_id("req-save-btn").click()
    expect(page.get_by_test_id("req-drawer")).to_have_count(0, timeout=20000)

    pool = api.pool()
    saved = next((it for it in pool["items"] if it["title"] == title), None)
    assert saved is not None, f"未找到已保存需求 {title}"
    assert "**加粗场景**" in saved["description"]
    assert f"@{person_name}" in saved["description"]
    assert "<strong>" not in saved["description"] and "<p>" not in saved["description"]
    assert saved["progress"][0]["id"] == "initial"
    assert saved["progress"][0]["body"] == saved["description"]
    assert any("**重点**" in p["body"] and "<strong>" not in p["body"] for p in saved["progress"])

    page.goto(f"{api.base}/requirements?item={saved['id']}")
    expect(page.get_by_test_id("req-drawer")).to_be_visible()
    cards = page.locator("#entries .progress-entry-card")
    expect(cards).to_have_count(len(saved["progress"]))
    expect(cards.nth(1).locator(".md-content strong")).to_have_text("重点")
    expect(cards.nth(0).locator(".stakeholder-mention")).to_have_text(f"@{person_name}")
    expect(page.locator('[data-testid="req-id"]')).to_have_count(0)


def test_drawer_draft_links_existing_and_new_child(drawer_seed, drawer_page) -> None:
    page = drawer_page
    api: DrawerUpgradeApi = drawer_seed["api"]
    before = api.pool()
    before_count = len(before["items"])
    before_links = len(before["links"])
    target = drawer_seed["items"][0]
    other = drawer_seed["items"][1]
    person_name = drawer_seed["person_name"]
    parent_title = f"父需求草稿联动{uuid.uuid4().hex[:5]}"
    child_title = f"子功能联动新建{uuid.uuid4().hex[:5]}"

    drawer = open_new_drawer(page, api.base)
    page.get_by_test_id("req-requester").select_option(person_name)

    expect(page.get_by_test_id("req-link-target")).to_have_count(0)
    page.get_by_test_id("req-link-open").click()
    picker = page.get_by_test_id("req-link-picker")
    expect(picker).to_be_visible()
    page.get_by_test_id("req-link-spec").select_option("depends:1")
    page.get_by_test_id("req-link-search").fill(target["title"])
    checkbox = picker.locator(f'input[data-pk-req="{target["id"]}"]')
    expect(checkbox).to_be_visible()
    checkbox.check()
    expect(picker).to_contain_text("已选 1 条")
    page.get_by_test_id("req-link-apply").click()
    expect(page.get_by_test_id("req-link-picker")).to_have_count(0)
    expect(page.locator("#links .req-link-row")).to_have_count(1)
    expect(page.locator("#links .req-link-row").first).to_contain_text("被依赖")
    expect(page.locator("#links .req-link-row").first).to_contain_text(target["title"])

    page.get_by_test_id("req-link-open").click()
    expect(checkbox).to_be_disabled()
    expect(picker.locator(".req-link-check-row").filter(has_text=target["title"])).to_contain_text("已关联")
    page.get_by_test_id("req-link-search").fill(child_title)
    page.get_by_test_id("req-link-open").click()
    expect(page.get_by_test_id("req-link-picker")).to_have_count(0)

    page.get_by_test_id("req-link-new-open").click()
    child_inline = page.get_by_test_id("req-link-new-inline")
    expect(child_inline).to_be_visible()
    assert child_inline.get_attribute("role") == "region"
    assert child_inline.get_attribute("aria-modal") is None
    assert child_inline.evaluate("el => Boolean(el.closest('#edit'))") is True
    assert page.locator('[aria-modal="true"]:visible').count() == 1
    assert page.locator('dialog[open]').count() == 0
    assert page.locator('.ui-dialog-panel:visible').count() == 0
    expect(page.get_by_test_id("req-new-link-title")).to_have_value(child_title)
    expect(page.get_by_test_id("req-new-link-requester")).to_have_value(person_name)
    expect(page.locator("#req-link-child-desc.ProseMirror")).to_be_visible(timeout=15000)
    page.get_by_test_id("req-new-link-spec").select_option("contains:0")
    page.locator("#req-link-child-desc").click()
    page.keyboard.insert_text("子需求 Markdown 描述")
    page.get_by_test_id("req-link-new-confirm").click()
    expect(child_inline).to_have_count(0)
    expect(page.get_by_test_id("req-link-new-open")).to_be_focused()
    expect(page.get_by_test_id("req-drawer")).to_be_visible()

    expect(page.locator("#links .req-link-row")).to_have_count(2)
    pending_row = page.locator("#links .req-link-row").filter(has_text=child_title)
    expect(pending_row).to_contain_text("待新建")
    expect(pending_row).to_contain_text("包含子功能")

    page.get_by_test_id("req-title").fill(parent_title)
    page.locator("#req-description").click()
    page.keyboard.insert_text("父需求场景描述")
    expect(page.locator('[data-testid="req-id"]')).to_have_count(0)
    page.get_by_test_id("req-save-btn").click()
    expect(page.get_by_test_id("req-drawer")).to_have_count(0, timeout=20000)

    pool = api.pool()
    assert len(pool["items"]) == before_count + 2
    parent = next(it for it in pool["items"] if it["title"] == parent_title)
    child = next(it for it in pool["items"] if it["title"] == child_title)
    assert child["description"] == "子需求 Markdown 描述"
    assert child["module_id"] == parent["module_id"]

    links = pool["links"]
    assert len(links) == before_links + 2
    assert any(l["from"] == target["id"] and l["to"] == parent["id"] and l["type"] == "depends" for l in links)
    assert any(l["from"] == parent["id"] and l["to"] == child["id"] and l["type"] == "contains" for l in links)
    assert any(l["from"] == target["id"] and l["to"] == other["id"] and l["type"] == "depends" for l in links)

    page.goto(f"{api.base}/requirements?item={parent['id']}")
    drawer = page.get_by_test_id("req-drawer")
    expect(drawer).to_be_visible()
    expect(drawer.locator("#dt")).to_have_text(parent_title)
    expect(drawer.get_by_text("需求编号")).to_have_count(0)
    expect(drawer.locator('[data-testid="req-pending-badge"]')).to_have_count(0)


def test_drawer_direct_save_flushes_unstaged_progress(drawer_seed, drawer_page) -> None:
    page = drawer_page
    api: DrawerUpgradeApi = drawer_seed["api"]
    target = drawer_seed["items"][0]
    body = f"未点新增直接保存的进展{uuid.uuid4().hex[:6]}"

    page.goto(f"{api.base}/requirements?item={target['id']}")
    drawer = page.get_by_test_id("req-drawer")
    expect(drawer).to_be_visible()
    prog = page.locator("#req-progress-body.ProseMirror")
    expect(prog).to_be_visible(timeout=15000)
    prog.click()
    page.keyboard.insert_text(body)

    page.get_by_test_id("req-save-btn").click()
    expect(page.get_by_test_id("req-drawer")).to_have_count(0, timeout=20000)

    saved = next((it for it in api.pool()["items"] if it["id"] == target["id"]), None)
    assert saved is not None
    bodies = [p["body"] for p in saved["progress"]]
    assert body in bodies, f"进展未保存到后端: {bodies}"
    page.goto(f"{api.base}/requirements?item={target['id']}")
    expect(drawer).to_be_visible()
    expect(page.locator("#entries .progress-entry-card")).to_have_count(len(saved["progress"]))
    expect(page.locator("#entries")).to_contain_text(body)
    expect(prog).to_be_empty()


def test_drawer_edit_and_delete_saved_progress(drawer_seed, drawer_page) -> None:
    page = drawer_page
    api: DrawerUpgradeApi = drawer_seed["api"]
    target = drawer_seed["items"][1]
    added_body = f"待编辑删除进展{uuid.uuid4().hex[:6]}"
    edited_body = f"已修改进展内容{uuid.uuid4().hex[:6]}"

    page.goto(f"{api.base}/requirements?item={target['id']}")
    drawer = page.get_by_test_id("req-drawer")
    expect(drawer).to_be_visible()
    prog = page.locator("#req-progress-body.ProseMirror")
    expect(prog).to_be_visible(timeout=15000)

    expect(page.locator('.progress-entry-card[data-progress-id="initial"]')).to_be_visible()
    initial_card = page.locator('.progress-entry-card[data-progress-id="initial"]')
    expect(initial_card.get_by_test_id("req-progress-edit")).to_be_visible()
    expect(initial_card.get_by_test_id("req-progress-delete")).to_have_count(0)

    prog.click()
    page.keyboard.insert_text(added_body)
    page.get_by_test_id("req-progress-add").click()
    page.get_by_test_id("req-save-btn").click()
    expect(page.get_by_test_id("req-drawer")).to_have_count(0, timeout=20000)

    saved = next(it for it in api.pool()["items"] if it["id"] == target["id"])
    entry = next((p for p in saved["progress"] if p["body"] == added_body), None)
    assert entry is not None, f"准备数据未入库: {saved['progress']}"
    page.goto(f"{api.base}/requirements?item={target['id']}")
    expect(drawer).to_be_visible()
    expect(prog).to_be_visible()
    card = page.locator(f'.progress-entry-card[data-progress-id="{entry["id"]}"]')

    prog.click()
    page.keyboard.insert_text("删除后仍需保留的输入框草稿")

    card.get_by_test_id("req-progress-edit").click()
    edit_editor = card.locator(".ProseMirror")
    expect(edit_editor).to_be_visible()
    expect(edit_editor).to_contain_text(added_body)
    edit_editor.click()
    page.keyboard.press("ControlOrMeta+A")
    page.keyboard.insert_text(edited_body)
    card.get_by_test_id("req-progress-edit-save").click()
    expect(card.get_by_test_id("req-progress-edit")).to_be_visible(timeout=15000)
    expect(card).to_contain_text(edited_body)

    saved_after_edit = next(it for it in api.pool()["items"] if it["id"] == target["id"])
    assert any(p["id"] == entry["id"] and p["body"] == edited_body for p in saved_after_edit["progress"])
    expect(prog).to_contain_text("删除后仍需保留的输入框草稿")

    card.get_by_test_id("req-progress-delete").click()
    expect(page.get_by_text("确认删除这条进展？删除后不可直接恢复。")).to_be_visible()
    page.get_by_role("button", name="取消", exact=True).last.click()
    expect(card).to_be_visible()
    saved_after_cancel = next(it for it in api.pool()["items"] if it["id"] == target["id"])
    assert any(p["id"] == entry["id"] for p in saved_after_cancel["progress"])

    card.get_by_test_id("req-progress-delete").click()
    alert_dialog = page.get_by_role("alertdialog", name="删除进展")
    expect(alert_dialog).to_be_visible()
    assert alert_dialog.locator(".ui-close-btn").count() == 0
    assert abs(alert_dialog.bounding_box()["width"] - 400) <= 1
    page.mouse.click(8, 400)
    expect(alert_dialog).to_be_visible()
    page.keyboard.press("Escape")
    expect(alert_dialog).to_have_count(0)
    expect(card).to_be_visible()
    expect(page.get_by_test_id("req-drawer")).to_be_visible()

    card.get_by_test_id("req-progress-delete").click()
    page.get_by_test_id("req-progress-delete-confirm").click()
    expect(page.get_by_text("确认删除这条进展？删除后不可直接恢复。")).to_be_hidden(timeout=15000)
    expect(card).to_have_count(0)
    expect(page.locator("#entries .progress-entry-card")).to_have_count(1)

    saved_after_del = next(it for it in api.pool()["items"] if it["id"] == target["id"])
    assert [p["id"] for p in saved_after_del["progress"]] == ["initial"]
    expect(prog).to_contain_text("删除后仍需保留的输入框草稿")


def test_drawer_requester_select_options_and_keyboard(drawer_seed, drawer_page) -> None:
    page = drawer_page
    api: DrawerUpgradeApi = drawer_seed["api"]
    person_name = f"未提过需求干系人{uuid.uuid4().hex[:5]}"
    kb_name = f"Zq{uuid.uuid4().hex[:6]}"
    disabled_name = f"停用干系人{uuid.uuid4().hex[:5]}"
    api.post("/api/v2/stakeholders", {
        "name": person_name, "role": "业务方", "email": "", "note": "", "enabled": True,
    })
    api.post("/api/v2/stakeholders", {
        "name": kb_name, "role": "测试", "email": "", "note": "", "enabled": True,
    })
    api.post("/api/v2/stakeholders", {
        "name": disabled_name, "role": "停用", "email": "", "note": "", "enabled": False,
    })

    drawer = open_new_drawer(page, api.base)
    requester = drawer.get_by_test_id("req-requester")
    assert requester.evaluate("el => el.tagName") == "SELECT"
    expect(requester).not_to_have_attribute("list", "req-people")
    expect(page.locator("#req-people")).to_have_count(0)
    expect(requester.locator('option[value=""]')).to_have_text("待补充")
    expect(requester).to_have_value("")

    expect(requester.locator(f'option[value="{person_name}"]')).to_have_count(1)
    expect(requester.locator(f'option[value="{kb_name}"]')).to_have_count(1)
    expect(requester.locator(f'option[value="{disabled_name}"]')).to_have_count(0)

    requester.select_option(person_name)
    expect(requester).to_have_value(person_name)

    requester.focus()
    page.keyboard.press("z")
    expect(requester).to_have_value(kb_name)

    page.get_by_test_id("req-drawer-close").click()
    guard = page.get_by_role("alertdialog", name="保存对当前需求的修改？")
    expect(guard).to_be_visible()
    guard.locator('[data-dirty-action="stay"]').click()
    expect(page.get_by_test_id("req-drawer")).to_be_visible()
    page.get_by_test_id("req-drawer-close").click()
    expect(guard).to_be_visible()
    guard.locator('[data-dirty-action="discard"]').click()
    expect(page.get_by_test_id("req-drawer")).to_have_count(0)


def test_drawer_create_validation_and_api_failure_stay_open(drawer_seed, drawer_page) -> None:
    page = drawer_page
    api: DrawerUpgradeApi = drawer_seed["api"]
    title = f"失败后重试需求{uuid.uuid4().hex[:5]}"
    drawer = open_new_drawer(page, api.base)

    page.get_by_test_id("req-save-btn").click()
    expect(drawer).to_be_visible()
    expect(page.get_by_test_id("req-error")).to_contain_text("请填写需求标题")

    page.get_by_test_id("req-title").fill(title)
    page.get_by_test_id("req-requester").select_option("产品部")
    page.locator("#req-description").click()
    page.keyboard.insert_text("失败后抽屉应保留输入")

    failed_once = {"done": False}

    def fail_once_route(route):
        if not failed_once["done"]:
            failed_once["done"] = True
            route.fulfill(
                status=503,
                content_type="application/json",
                body='{"error":{"code":"service_unavailable","message":"模拟接口保存失败"}}',
            )
        else:
            route.continue_()

    page.route("**/api/v2/requirements/save", fail_once_route)
    page.get_by_test_id("req-save-btn").click()
    expect(page.get_by_test_id("req-error")).to_contain_text("模拟接口保存失败", timeout=15000)
    expect(drawer).to_be_visible()
    expect(page.get_by_test_id("req-title")).to_have_value(title)

    page.get_by_test_id("req-save-btn").click()
    expect(page.get_by_test_id("req-drawer")).to_have_count(0, timeout=20000)
    pool = api.pool()
    matched = [it for it in pool["items"] if it["title"] == title]
    assert len(matched) == 1


def test_drawer_new_module_defaults_to_last_created_and_survives_reload(drawer_seed, drawer_page) -> None:
    page = drawer_page
    api: DrawerUpgradeApi = drawer_seed["api"]
    mod2 = api.post("/api/v2/modules", {"name": f"记忆目标模块{uuid.uuid4().hex[:5]}"})
    fm = api.post("/api/v2/future-modules", {"name": f"未来记忆模块{uuid.uuid4().hex[:4]}"}, match=True)
    fid = fm["id"]

    open_new_drawer(page, api.base)
    trigger = page.get_by_test_id("req-module")
    trigger.click()
    page.get_by_test_id(f"req-module-formal-option-{mod2['id']}").click()
    expect(trigger).to_contain_text(mod2["name"])

    first_title = f"模块记忆来源{uuid.uuid4().hex[:4]}"
    page.get_by_test_id("req-title").fill(first_title)
    page.get_by_test_id("req-requester").select_option("产品部")
    page.locator("#req-description").click()
    page.keyboard.insert_text("验证上一次新建模块被记忆")
    page.get_by_test_id("req-save-btn").click()
    expect(page.get_by_test_id("req-drawer")).to_have_count(0, timeout=20000)
    saved = next(it for it in api.pool()["items"] if it["title"] == first_title)
    assert int(saved["module_id"]) == int(mod2["id"])

    page.get_by_test_id("req-new-btn").click()
    expect(page.get_by_test_id("req-drawer")).to_be_visible()
    expect(trigger).to_contain_text(mod2["name"])
    page.get_by_test_id("req-drawer-close").click()

    page.reload()
    expect(page.get_by_test_id("req-new-btn")).to_be_visible()
    expect(page.locator("#results")).not_to_contain_text("正在加载", timeout=15000)
    page.get_by_test_id("req-new-btn").click()
    expect(page.get_by_test_id("req-drawer")).to_be_visible()
    expect(trigger).to_contain_text(mod2["name"])

    trigger.click()
    page.get_by_test_id(f"req-module-future-option-{fid}").click()
    expect(trigger).to_contain_text(fm["name"])
    second_title = f"未来模块记忆{uuid.uuid4().hex[:4]}"
    page.get_by_test_id("req-title").fill(second_title)
    page.get_by_test_id("req-requester").select_option("产品部")
    page.locator("#req-description").click()
    page.keyboard.insert_text("绑定未来模块并记忆")
    page.get_by_test_id("req-save-btn").click()
    expect(page.get_by_test_id("req-drawer")).to_have_count(0, timeout=20000)
    saved2 = next(it for it in api.pool()["items"] if it["title"] == second_title)
    assert int(saved2["module_id"]) == int(fid)

    page.get_by_test_id("req-new-btn").click()
    expect(trigger).to_contain_text(fm["name"])
    page.get_by_test_id("req-drawer-close").click()

    api.rev = int(api.client.get("/api/v2/future-modules").json()["revision"])
    api.post(f"/api/v2/future-modules/{fid}/delete", {}, match=True)
    page.reload()
    expect(page.get_by_test_id("req-new-btn")).to_be_visible()
    expect(page.locator("#results")).not_to_contain_text("正在加载", timeout=15000)
    page.get_by_test_id("req-new-btn").click()
    expect(page.get_by_test_id("req-drawer")).to_be_visible()
    first_formal_name = page.get_by_test_id("req-filter-module").locator('optgroup[label="正式模块"] option').first.inner_text()
    expect(trigger).to_contain_text(first_formal_name)
    expect(trigger).not_to_contain_text(fm["name"])
    page.get_by_test_id("req-drawer-close").click()


def test_unassigned_requirements_batch_assignment(drawer_seed, drawer_page):
    api = drawer_seed["api"]
    item = {**drawer_seed["items"][0], "id": uuid.uuid4().hex, "title": "待分类导入需求", "module_id": None, "requester": ""}
    api.post("/api/v2/requirements/save", {"item": item, "links": api.pool()["links"], "create": True}, match=True)
    page = drawer_page
    page.goto(api.base + "/requirements")
    page.get_by_test_id("req-filter-module").select_option("unassigned")
    page.get_by_test_id("req-search").fill(item["title"])
    expect(page.locator("#results")).to_contain_text(item["title"])
    page.get_by_label("全选当前结果").check()
    page.get_by_label("待归类需求的目标模块").select_option(str(drawer_seed["module"]["id"]))
    page.get_by_role("button", name="归类 1 条").click()
    expect(page.locator("#results")).not_to_contain_text(item["title"])
    saved = next(row for row in api.pool()["items"] if row["id"] == item["id"])
    assert saved["module_id"] == drawer_seed["module"]["id"] and saved["requester"] == ""
