from __future__ import annotations

import uuid
from datetime import date, timedelta

import httpx
import pytest
from playwright.sync_api import expect

TODAY = date.today()


def iso(offset: int) -> str:
    return (TODAY + timedelta(days=offset)).isoformat()


class ReadModeApi:
    def __init__(self, base_url: str) -> None:
        self.base = base_url
        self.client = httpx.Client(base_url=base_url, trust_env=False, timeout=20.0)
        sess = self.client.get("/api/v2/session").json()
        self.rev = int(sess.get("revision") or 0)
        self.client.headers.update({
            "X-Requested-With": "XMLHttpRequest",
            "X-CSRF-Token": sess["data"]["csrf_token"],
            "Origin": base_url,
        })

    def post(self, path: str, body: dict) -> dict:
        resp = self.client.post(
            path,
            json=body,
            headers={"Idempotency-Key": uuid.uuid4().hex, "If-Match": f'"rev-{self.rev}"'},
        )
        payload = resp.json()
        if isinstance(payload, dict) and isinstance(payload.get("revision"), int):
            self.rev = payload["revision"]
        assert resp.status_code in (200, 201), f"POST {path} -> {resp.status_code}: {payload}"
        return payload["data"]


@pytest.fixture(scope="module")
def read_seed(isolated_server) -> dict:
    server = isolated_server
    api = ReadModeApi(server["base_url"])
    tag = uuid.uuid4().hex[:6]
    mod = api.post("/api/v2/modules", {"name": f"阅读态模块{tag}"})
    stg = api.post("/api/v2/stages", {
        "module_id": mod["id"], "stage_key": "dev", "name": f"开发阶段{tag}",
        "plan_start": iso(-2), "plan_end": iso(20),
    })
    task = api.post("/api/v2/records", {"kind": "task", "data": {
        "title": f"阅读态工作项{tag}",
        "detail": "**加粗重点**说明文字\n\n- 列表甲\n- 列表乙\n\n[参考链接](https://example.com)",
        "status": "doing", "owner": "林工",
        "module_id": mod["id"], "stage_id": stg["id"],
        "plan_start": iso(-1), "due_date": iso(7),
    }})
    risk = api.post("/api/v2/records", {"kind": "risk", "data": {
        "title": f"阅读态风险{tag}", "desc": "**风险重点**描述内容",
        "action": "- 应对措施一", "status": "open", "owner": "王工",
        "module_id": mod["id"], "stage_id": stg["id"], "due": iso(9), "due_date": iso(9),
    }})
    agenda = api.post("/api/v2/records", {"kind": "agenda", "data": {
        "title": f"阅读态事项{tag}", "agenda_type": "report", "type": "report",
        "detail": "**事项背景**与结论", "status": "open", "owner": "陈工",
        "module_id": mod["id"], "stage_id": stg["id"], "due_date": iso(5),
    }})
    return {"api": api, "base": server["base_url"], "module": mod, "stage": stg, "task": task, "risk": risk, "agenda": agenda}


@pytest.fixture
def live_page(browser):
    context = browser.new_context(viewport={"width": 1440, "height": 900}, locale="zh-CN")
    page = context.new_page()
    errors: list[str] = []
    page.on("pageerror", lambda e: errors.append(str(e)))
    try:
        yield page
    finally:
        context.close()
        assert errors == [], f"pageerror: {errors}"


def test_existing_task_risk_agenda_open_in_read_mode(live_page, read_seed) -> None:
    page = live_page
    base = read_seed["base"]
    task = read_seed["task"]
    risk = read_seed["risk"]
    agenda = read_seed["agenda"]

    page.goto(base + "/")
    page.locator(f'#keywork-list .mini-row[data-task="{task["id"]}"] .mini-title').click()
    task_base = page.locator("#workspace section.record-base:visible")
    expect(task_base).to_have_attribute("data-mode", "read", timeout=20000)
    assert task_base.locator(".ProseMirror, .rich-tools, [data-ai-field], select, input, textarea, b.req, .seg-btn").count() == 0
    expect(task_base.locator(".ai-disclosure:visible")).to_have_count(0)
    expect(task_base.locator('[data-read-field="title"] .read-value')).to_have_text(task["title"])
    expect(task_base.locator('[data-read-field="status"] .read-pill')).to_have_text("进行中")
    expect(task_base.locator('[data-read-field="detail"] .read-md strong')).to_have_text("加粗重点")
    expect(task_base.locator('[data-read-field="detail"] .read-md li')).to_have_count(2)
    expect(page.locator("#workspace [data-ws-save]")).to_have_count(0)
    expect(page.locator("#workspace [data-ws-edit]")).to_be_visible()

    page.goto(f"{base}/?rec=risk:{risk['id']}")
    risk_base = page.locator("#workspace section.record-base:visible")
    expect(risk_base).to_have_attribute("data-mode", "read", timeout=20000)
    assert risk_base.locator(".ProseMirror, .rich-tools, [data-ai-field], select, input, textarea, b.req, .seg-btn").count() == 0
    expect(risk_base.locator(".ai-disclosure:visible")).to_have_count(0)
    expect(risk_base.locator('[data-read-field="status"] .read-pill')).to_have_text("待解决")
    expect(risk_base.locator('[data-read-field="desc"] .read-md strong')).to_have_text("风险重点")

    page.goto(f"{base}/?rec=agenda:{agenda['id']}")
    agenda_base = page.locator("#workspace section.record-base:visible")
    expect(agenda_base).to_have_attribute("data-mode", "read", timeout=20000)
    assert agenda_base.locator(".ProseMirror, .rich-tools, [data-ai-field], select, input, textarea, b.req, .seg-btn").count() == 0
    expect(agenda_base.locator(".ai-disclosure:visible")).to_have_count(0)
    expect(agenda_base.locator('[data-read-field="type"] .read-pill')).to_have_text("汇报")
    expect(agenda_base.locator('[data-read-field="status"] .read-pill')).to_have_text("待处理")
    expect(agenda_base.locator('[data-read-field="detail"] .read-md strong')).to_have_text("事项背景")


def test_record_category_geometry_stable_between_read_and_edit(live_page, read_seed) -> None:
    page = live_page
    page.goto(f"{read_seed['base']}/?rec=task:{read_seed['task']['id']}")
    task_base = page.locator("#workspace section.record-base:visible")
    expect(task_base).to_have_attribute("data-mode", "read", timeout=20000)
    page.evaluate("() => document.fonts && document.fonts.ready")
    page.wait_for_function(
        "() => document.getAnimations().filter(a => !a.effect || a.effect.getComputedTiming().iterations !== Infinity).every(a => a.playState === 'finished' || a.playState === 'idle')"
    )
    category = task_base.locator(".record-category")
    read_box = category.bounding_box()
    assert read_box and read_box["height"] > 0
    panel_read = page.locator("#workspace .ws-panel").bounding_box()
    cols_read = category.locator("> .field").evaluate_all("els => els.map(e => e.getBoundingClientRect().x)")
    assert len(cols_read) == 2

    page.locator("#workspace [data-ws-edit]:visible").click()
    expect(task_base).to_have_attribute("data-mode", "edit")
    expect(task_base.locator("#tk-module")).to_be_visible()
    edit_box = category.bounding_box()
    panel_edit = page.locator("#workspace .ws-panel").bounding_box()
    cols_edit = category.locator("> .field").evaluate_all("els => els.map(e => e.getBoundingClientRect().x)")
    assert edit_box and panel_read and panel_edit and len(cols_edit) == 2

    for key in ("x", "y", "width", "height"):
        assert abs(read_box[key] - edit_box[key]) <= 2, {"read": read_box, "edit": edit_box}
    assert abs(panel_read["x"] - panel_edit["x"]) <= 2
    assert abs(panel_read["width"] - panel_edit["width"]) <= 2
    for col_read, col_edit in zip(cols_read, cols_edit):
        assert abs(col_read - col_edit) <= 2, (cols_read, cols_edit)


def test_read_field_focus_and_cancel_restores_draft_and_focus(live_page, read_seed) -> None:
    page = live_page
    task = read_seed["task"]
    page.goto(f"{read_seed['base']}/?rec=task:{task['id']}")
    task_base = page.locator("#workspace section.record-base:visible")
    expect(task_base).to_have_attribute("data-mode", "read", timeout=20000)

    task_base.locator('[data-read-field="detail"]').click(position={"x": 30, "y": 15})
    expect(task_base).to_have_attribute("data-mode", "edit")
    expect(page.locator("#tk-detail.ProseMirror")).to_be_visible(timeout=5000)
    page.wait_for_function("() => document.activeElement && document.activeElement.id === 'tk-detail'", timeout=5000)

    page.locator("#workspace [data-form-cancel]:visible").click()
    expect(task_base).to_have_attribute("data-mode", "read")
    expect(task_base.locator('[data-read-field="detail"] .read-md strong')).to_have_text("加粗重点")

    task_base.locator('[data-read-field="due"]').click(position={"x": 30, "y": 15})
    expect(task_base).to_have_attribute("data-mode", "edit")
    page.wait_for_function("() => document.activeElement && document.activeElement.id === 'tk-due'", timeout=5000)

    draft_title = task["title"] + "-未保存草稿"
    page.locator("#tk-title").fill(draft_title)
    page.locator("#workspace [data-form-cancel]:visible").click()
    expect(task_base).to_have_attribute("data-mode", "read")
    expect(task_base.locator('[data-read-field="title"] .read-value')).to_have_text(task["title"])
    expect(task_base.locator("#tk-title")).to_have_count(0)
    expect(page.locator("#workspace [data-ws-edit]:visible")).to_be_focused()

    page.keyboard.press("Escape")
    expect(page.locator("#workspace")).to_be_hidden()


def test_read_mode_link_click_stays_in_read_mode(live_page, read_seed) -> None:
    page = live_page
    external_urls: list[str] = []

    def handle_external(route):
        external_urls.append(route.request.url)
        route.fulfill(status=200, content_type="text/html", body="<html><body>external</body></html>")

    page.context.route("https://example.com/**", handle_external)
    page.goto(f"{read_seed['base']}/?rec=task:{read_seed['task']['id']}")
    task_base = page.locator("#workspace section.record-base:visible")
    expect(task_base).to_have_attribute("data-mode", "read", timeout=20000)
    link = task_base.locator('[data-read-field="detail"] .read-md a[href^="https://example.com"]')
    expect(link).to_be_visible()
    before_url = page.url
    link.click()
    page.wait_for_timeout(400)
    expect(task_base).to_have_attribute("data-mode", "read")
    assert page.url == before_url
    assert external_urls and all(u.startswith("https://example.com") for u in external_urls)


def test_new_record_button_opens_edit_mode_directly(live_page, read_seed) -> None:
    page = live_page
    page.goto(read_seed["base"] + "/")
    page.locator("#kw-add").click()
    task_base = page.locator("#workspace section.record-base:visible")
    expect(task_base).to_have_attribute("data-mode", "edit", timeout=20000)
    expect(task_base.locator("#tk-title")).to_be_visible(timeout=10000)
    expect(page.locator("#workspace [data-ws-save]:visible")).to_be_visible()
    expect(page.locator("#workspace [data-ws-edit]")).to_have_count(0)


def test_mouse_close_drawer_leaves_no_selected_row_or_outline(live_page, read_seed) -> None:
    page = live_page
    page.goto(f"{read_seed['base']}/?rec=risk:{read_seed['risk']['id']}")
    expect(page.locator("#workspace section.record-base:visible")).to_have_attribute("data-mode", "read")
    page.locator("#workspace .dr-footer [data-form-back]").click()
    expect(page.locator("#workspace")).to_be_hidden()

    page.goto(read_seed["base"] + "/")
    row = page.locator(f'#keywork-list .mini-row[data-task="{read_seed["task"]["id"]}"]')
    title_btn = row.locator(".entry-heading").first
    title_btn.click()
    expect(page.locator("#workspace section.record-base:visible")).to_have_attribute("data-mode", "read")
    page.locator('[data-read-field="detail"]').click()
    expect(page.locator("#workspace section.record-base:visible")).to_have_attribute("data-mode", "edit")
    page.locator("#workspace [data-form-cancel]").click()
    expect(page.locator("#workspace section.record-base:visible")).to_have_attribute("data-mode", "read")

    base_bg = row.evaluate("el => getComputedStyle(el).backgroundColor")
    page.locator("#workspace .dr-footer [data-form-back]").click()
    expect(page.locator("#workspace")).to_be_hidden()
    page.mouse.move(5, 5)
    page.wait_for_timeout(150)

    expect(title_btn).to_be_focused()
    after = row.evaluate("""el => {
      const cs = getComputedStyle(el);
      const b = el.querySelector('.entry-heading');
      const bs = getComputedStyle(b);
      return {cls: el.className, bg: cs.backgroundColor, shadow: cs.boxShadow, outline: bs.outlineStyle + ' ' + bs.outlineWidth};
    }""")
    assert "is-selected" not in after["cls"]
    assert after["bg"] == base_bg, after
    assert after["shadow"] == "none", after
    assert after["outline"].endswith("0px") or after["outline"].startswith("none"), after
