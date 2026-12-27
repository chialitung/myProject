"""2.0 字段级「AI 优化与审查」对话框 E2E（拦截 AI 接口 mock，不调真实模型）。"""

from __future__ import annotations

import json
import os
import time
import uuid
from datetime import date, timedelta

import httpx
import pytest
from conftest import ensure_v1_edit_mode
from playwright.sync_api import Page, expect


class FieldAiApi:
    def __init__(self, base_url: str) -> None:
        self.base = base_url
        self.client = httpx.Client(base_url=base_url, trust_env=False, timeout=20.0)
        sess = self.client.get("/api/v2/session").json()["data"]
        self.client.headers.update({
            "X-CSRF-Token": sess["csrf_token"],
            "X-Requested-With": "XMLHttpRequest",
            "Origin": base_url,
        })

    def post(self, path: str, body: dict, ok: tuple[int, ...] = (200, 201, 202)) -> dict:
        r = self.client.post(path, json=body, headers={"Idempotency-Key": uuid.uuid4().hex})
        payload = r.json()
        assert r.status_code in ok, f"POST {path} -> {r.status_code}: {payload}"
        return payload["data"]

    def get(self, path: str) -> dict:
        r = self.client.get(path)
        assert r.status_code == 200, f"GET {path} -> {r.status_code}: {r.text[:200]}"
        return r.json()["data"]

    def create_record(self, kind: str, data: dict) -> dict:
        return self.post("/api/v2/records", {"kind": kind, "data": data})


class FieldAiMock:
    def __init__(self, page: Page, is_external: bool = False) -> None:
        self.page = page
        self.is_external = is_external
        self.calls: list[dict] = []
        self.settings_calls = 0
        self.queue: list[dict] = []
        page.route("**/api/v2/settings/ai", self._on_settings)
        page.route("**/api/v2/ai/field-review", self._on_review)

    def push(self, items: list[dict]) -> None:
        self.queue.append({"items": items})

    def push_error(self, status: int, code: str, message: str) -> None:
        self.queue.append({"status": status, "code": code, "message": message})

    def _on_settings(self, route) -> None:
        self.settings_calls += 1
        route.fulfill(status=200, json={
            "data": {
                "provider": "external" if self.is_external else "local",
                "model": "fake",
                "base_url": "https://api.example.com/v1" if self.is_external else "http://127.0.0.1:11434/v1",
                "enabled": True,
                "configured": True,
                "model_configured": True,
                "has_api_key": self.is_external,
                "key_source": "",
                "source": "",
                "allowed_hosts": [],
                "is_external": self.is_external,
                "is_local": not self.is_external,
                "input_price_yuan_per_million": 0,
                "output_price_yuan_per_million": 0,
            },
            "revision": 1,
        })

    def _on_review(self, route) -> None:
        body = json.loads(route.request.post_data or "{}")
        self.calls.append(body)
        item = self.queue.pop(0) if self.queue else {"items": []}
        if "status" in item:
            route.fulfill(status=item["status"], json={
                "error": {"code": item["code"], "message": item["message"], "details": None},
                "revision": 1,
            })
            return
        route.fulfill(status=200, json={
            "data": {"items": item["items"], "model": "fake", "cached": False},
            "revision": 1,
        })


@pytest.fixture(scope="session")
def e2e_base_url(request) -> str:
    override = os.environ.get("FIELD_AI_E2E_BASE_URL")
    if override:
        return override
    return request.getfixturevalue("server")["base_url"]


@pytest.fixture
def field_ai_page(browser):
    context = browser.new_context(viewport={"width": 1440, "height": 900}, locale="zh-CN")
    page = context.new_page()
    errors: list[str] = []
    page.on("pageerror", lambda e: errors.append(str(e)))
    try:
        yield page
    finally:
        context.close()
        assert errors == [], f"pageerror: {errors}"


@pytest.fixture
def ai_mock(field_ai_page) -> FieldAiMock:
    return FieldAiMock(field_ai_page)


@pytest.fixture(scope="module")
def board_seed(e2e_base_url):
    api = FieldAiApi(e2e_base_url)
    tag = uuid.uuid4().hex[:6]
    today = date.today()
    mod = api.post("/api/v2/modules", {"name": f"字段AI测试模块{tag}"})
    stage = api.post("/api/v2/stages", {
        "module_id": mod["id"], "stage_key": "dev", "name": f"开发阶段{tag}",
        "plan_start": today.isoformat(), "plan_end": (today + timedelta(days=20)).isoformat(),
    })
    return {"api": api, "module": mod, "stage": stage, "tag": tag}


def ai_dialog(page: Page):
    return page.get_by_role("dialog", name="AI 优化与审查")


def apply_current_review(dialog, expected_count: int = 1) -> None:
    expect(dialog.locator("[data-ai-before]")).to_be_visible()
    apply_btn = dialog.get_by_test_id("field-ai-apply")
    expect(apply_btn).to_be_enabled()
    expect(dialog.locator("[data-ai-count]")).to_contain_text(f"已选 {expected_count} / {expected_count} 处")
    apply_btn.click()
    expect(dialog).not_to_be_visible()


def test_requirement_title_desc_progress_ai_apply_and_restore(board_seed, field_ai_page, ai_mock) -> None:
    page = field_ai_page
    api: FieldAiApi = board_seed["api"]
    requester_name = f"AI提出人{board_seed['tag']}"
    api.post("/api/v2/stakeholders", {"name": requester_name, "role": "测试", "enabled": True})
    page.goto(f"{api.base}/requirements")
    page.get_by_test_id("req-new-btn").click()
    drawer = page.get_by_test_id("req-drawer")
    expect(drawer).to_be_visible()
    expect(page.locator("#req-description.ProseMirror")).to_be_visible(timeout=15000)
    expect(page.locator("#req-progress-body.ProseMirror")).to_be_visible(timeout=15000)

    for field in ("title", "description", "progress"):
        expect(drawer.locator(f'[data-ai-field="{field}"]')).to_be_visible()

    drawer.locator('[data-ai-field="progress"]').click()
    assert ai_mock.calls == [], "空进展不应发起 AI 请求"
    expect(page.get_by_test_id("req-error")).to_contain_text("请先填写新增进展内容")

    title_input = page.locator("#title")
    title_input.fill("原始标题")
    title_items = [
        {"issue": "措辞", "quote": "原始标题", "replacement": "优化后标题", "reason": "标题**更凝练**"},
        {"issue": "歧义", "quote": "", "replacement": "", "reason": "权限不明", "question": "谁可以操作？"},
    ]
    ai_mock.push(title_items)
    drawer.locator('[data-ai-field="title"]').click()
    dialog = ai_dialog(page)
    expect(dialog.locator("[data-ai-after]")).to_contain_text("优化后标题")
    last = ai_mock.calls[-1]
    assert last["kind"] == "requirement" and last["field"] == "title" and last["allow_external"] is True
    assert last["text"] == "原始标题"
    expect(dialog.locator("[data-ai-before]")).to_contain_text("原始标题")
    expect(dialog.locator("[data-ai-after]")).to_contain_text("优化后标题")
    expect(dialog.get_by_text("谁可以操作？")).to_be_visible()
    expect(dialog.get_by_text("权限不明")).to_be_visible()

    cb = dialog.locator('input[type="checkbox"][data-change="0"]')
    apply_btn = dialog.get_by_test_id("field-ai-apply")
    cb.uncheck()
    expect(apply_btn).to_be_disabled()
    cb.check()
    expect(apply_btn).to_be_enabled()
    apply_btn.click()
    expect(dialog).not_to_be_visible()

    expect(title_input).to_have_value("优化后标题")
    restore_btn = drawer.locator('[data-ai-restore="title"]')
    expect(restore_btn).to_be_visible()
    restore_btn.click()
    expect(title_input).to_have_value("原始标题")
    expect(restore_btn).not_to_be_visible()

    ai_mock.push(title_items)
    drawer.locator('[data-ai-field="title"]').click()
    apply_current_review(ai_dialog(page))
    expect(title_input).to_have_value("优化后标题")

    desc = page.locator("#req-description.ProseMirror")
    desc.fill("原描述需要优化")
    ai_mock.push([{
        "issue": "措辞", "quote": "原描述需要优化",
        "replacement": "**优化后**描述更清晰", "reason": "突出优化结论",
    }])
    drawer.locator('[data-ai-field="description"]').click()
    apply_current_review(ai_dialog(page))
    expect(desc.locator("strong")).to_have_text("优化后")
    desc_call = ai_mock.calls[-1]
    assert desc_call["field"] == "description" and desc_call["text"] == "原描述需要优化"
    expect(drawer.locator('[data-ai-restore="description"]')).to_be_visible()

    pbody = page.locator("#req-progress-body.ProseMirror")
    pbody.fill("联调已完成")
    ai_mock.push([{
        "issue": "措辞", "quote": "联调已完成",
        "replacement": "联调已完成 **50%**，剩余联调周五前完成", "reason": "补充量化进度",
    }])
    drawer.locator('[data-ai-field="progress"]').click()
    apply_current_review(ai_dialog(page))
    expect(pbody).to_contain_text("50%")
    assert ai_mock.calls[-1]["field"] == "progress"

    add_btn = page.get_by_test_id("req-progress-add")
    expect(add_btn).to_be_enabled()
    add_btn.click()
    expect(page.locator("#entries")).to_contain_text("50%")

    module_select = page.get_by_test_id("req-module")
    expect(module_select).to_be_visible()
    if "请选择模块" in module_select.inner_text():
        module_select.click()
        page.locator('[data-testid^="req-module-formal-option-"]').first.click()
    page.get_by_test_id("req-requester").select_option(requester_name)
    page.get_by_test_id("req-save-btn").click()
    expect(page.get_by_test_id("req-drawer")).to_have_count(0, timeout=15000)

    items = api.get("/api/v2/requirements")["items"]
    matched = [it for it in items if it["title"] == "优化后标题"]
    assert matched, f"未找到已保存需求，现有标题：{[it['title'] for it in items]}"
    saved = matched[0]
    assert "**优化后**描述更清晰" in saved["description"]
    assert "<strong>" not in saved["description"]
    bodies = [p.get("body", "") for p in (saved.get("progress") or [])]
    assert any("联调已完成 **50%**" in b for b in bodies), f"进展未保存：{bodies}"


def test_ai_sends_directly_without_confirmation(board_seed, field_ai_page) -> None:
    page = field_ai_page
    mock = FieldAiMock(page, is_external=True)
    api: FieldAiApi = board_seed["api"]
    page.goto(f"{api.base}/requirements")
    page.get_by_test_id("req-new-btn").click()
    desc = page.locator("#req-description.ProseMirror")
    expect(desc).to_be_visible(timeout=15000)
    desc.fill("外部模型直接发送原文")

    drawer = page.get_by_test_id("req-drawer")
    mock.push([{
        "issue": "措辞", "quote": "外部模型直接发送原文",
        "replacement": "外部模型直接优化原文", "reason": "更简洁",
    }])
    settings_before = mock.settings_calls
    drawer.locator('[data-ai-field="description"]').click()
    dialog = ai_dialog(page)
    expect(dialog.locator("[data-ai-after]")).to_contain_text("外部模型直接优化原文")
    assert len(mock.calls) == 1, "点击按钮后应立即直接调用 field-review，无需确认"
    assert mock.calls[0]["allow_external"] is True
    assert mock.settings_calls == settings_before, "对话框不应做 AI 设置预检或外发预检"
    expect(dialog.get_by_test_id("field-ai-consent-btn")).to_have_count(0)
    apply_current_review(dialog)
    expect(desc).to_contain_text("外部模型直接优化原文")

    mock.push_error(409, "ai_not_configured", "未配置模型 API Key，请在 AI 设置中配置")
    drawer.locator('[data-ai-field="description"]').click()
    expect(dialog.get_by_test_id("field-ai-disabled")).to_be_visible()
    expect(dialog.get_by_test_id("field-ai-disabled")).to_contain_text("未配置模型 API Key")
    dialog.get_by_test_id("field-ai-cancel").click()
    expect(dialog).not_to_be_visible()

    mock.push_error(502, "ai_upstream_error", "模型服务暂时不可用")
    drawer.locator('[data-ai-field="description"]').click()
    expect(dialog.get_by_test_id("field-ai-error")).to_be_visible()
    expect(dialog.get_by_test_id("field-ai-error")).to_contain_text("模型服务暂时不可用")
    mock.push([{
        "issue": "措辞", "quote": "外部模型直接优化原文",
        "replacement": "重试后优化原文", "reason": "重试成功",
    }])
    dialog.get_by_test_id("field-ai-retry").click()
    expect(dialog.locator("[data-ai-after]")).to_contain_text("重试后优化原文")
    assert mock.calls[-1]["allow_external"] is True
    apply_current_review(dialog)
    expect(desc).to_contain_text("重试后优化原文")


def test_empty_title_generates_from_params_without_confirm(board_seed, field_ai_page, ai_mock) -> None:
    page = field_ai_page
    api: FieldAiApi = board_seed["api"]
    page.goto(f"{api.base}/requirements")
    page.get_by_test_id("req-new-btn").click()
    drawer = page.get_by_test_id("req-drawer")
    desc = page.locator("#req-description.ProseMirror")
    expect(desc).to_be_visible(timeout=15000)

    title_input = page.locator("#title")
    expect(title_input).to_have_value("")
    drawer.locator('[data-ai-field="title"]').click()
    assert ai_mock.calls == [], "标题和其他内容全空时不应调用 AI"
    expect(page.get_by_test_id("req-error")).to_contain_text("请先填写需求描述或相关进展")

    desc.fill("支持供应商扫码填报冷链温度并自动预警")
    ai_mock.push([{
        "issue": "措辞", "quote": "", "replacement": "供应商冷链温度填报", "reason": "**生成**：概括场景",
    }])
    drawer.locator('[data-ai-field="title"]').click()
    dialog = ai_dialog(page)
    expect(dialog.locator("[data-ai-after]")).to_contain_text("供应商冷链温度填报")
    last = ai_mock.calls[-1]
    assert last["field"] == "title" and last["text"] == "" and last["allow_external"] is True
    assert "扫码填报冷链温度" in last["context"]["description"]
    expect(dialog.get_by_test_id("field-ai-consent-btn")).to_have_count(0)
    apply_current_review(dialog)
    expect(title_input).to_have_value("供应商冷链温度填报")

    restore_btn = drawer.locator('[data-ai-restore="title"]')
    expect(restore_btn).to_be_visible()
    restore_btn.click()
    expect(title_input).to_have_value("")

    desc.fill("")
    calls_before = len(ai_mock.calls)
    drawer.locator('[data-ai-field="title"]').click()
    page.wait_for_timeout(150)
    assert len(ai_mock.calls) == calls_before, "清空描述且标题为空后不应调用 AI"

    page.goto(f"{api.base}/")
    page.locator("#kw-add").click()
    expect(page.locator("#tk-title")).to_be_visible(timeout=15000)
    title_box = page.locator(".md-field", has=page.locator("#tk-title"))
    task_wand = title_box.locator('[data-ai-field="title"]')

    task_wand.click()
    assert len(ai_mock.calls) == calls_before, "工作项标题与描述都为空时不应调用 AI"
    expect(page.locator("#toast")).to_contain_text("请先填写标题、描述或相关内容")

    page.locator("#tk-detail").fill("完成供应商门户权限审批流开发")
    ai_mock.push([{
        "issue": "措辞", "quote": "", "replacement": "供应商门户权限审批流", "reason": "**生成**：概括交付物",
    }])
    task_wand.click()
    expect(dialog.locator("[data-ai-after]")).to_contain_text("供应商门户权限审批流")
    task_call = ai_mock.calls[-1]
    assert task_call["kind"] == "task" and task_call["field"] == "title" and task_call["text"] == ""
    assert "权限审批流开发" in task_call["context"]["detail"]
    apply_current_review(dialog)
    expect(page.locator("#tk-title")).to_have_value("供应商门户权限审批流")


def test_workitem_progress_and_title_detail_ai_review(board_seed, field_ai_page, ai_mock) -> None:
    page = field_ai_page
    api: FieldAiApi = board_seed["api"]
    mod = board_seed["module"]
    stage = board_seed["stage"]
    today = date.today().isoformat()
    task = api.create_record("task", {
        "title": f"AI工作项原始标题{board_seed['tag']}",
        "detail": "工作项原始描述内容",
        "status": "todo",
        "owner": "张三",
        "module_id": mod["id"],
        "stage_id": stage["id"],
        "plan_start": today,
        "due_date": (date.today() + timedelta(days=3)).isoformat(),
    })

    page.goto(f"{api.base}/?rec=task:{task['id']}")
    ensure_v1_edit_mode(page)
    expect(page.locator("#tk-detail")).to_be_visible(timeout=15000)
    page.locator('[data-rel-add="progress"]').click()
    expect(page.locator("#tk-progress-body.ProseMirror")).to_be_visible(timeout=15000)
    prog_box = page.locator("[data-md-field]", has=page.locator("#tk-progress-body"))
    expect(prog_box.locator('[data-ai-field="progress"]')).to_be_visible()

    new_title = f"优化后工作项标题{board_seed['tag'][:4]}"
    ai_mock.push([{
        "issue": "措辞", "quote": task["title"], "replacement": new_title, "reason": "精简标题",
    }])
    title_box = page.locator(".md-field", has=page.locator("#tk-title"))
    title_box.locator('[data-ai-field="title"]').click()
    apply_current_review(ai_dialog(page))
    expect(page.locator("#tk-title")).to_have_value(new_title)
    assert page.locator("#toast").inner_text() != "字段 AI 优化请前往表格视图使用"
    assert page.get_by_text("字段 AI 优化请前往表格视图使用").count() == 0

    ai_mock.push([{
        "issue": "措辞", "quote": "工作项原始描述内容",
        "replacement": "优化后的工作项描述详情", "reason": "补充交付物",
    }])
    detail_box = page.locator("[data-md-field]", has=page.locator("#tk-detail"))
    detail_box.locator('[data-ai-field="detail"]').click()
    apply_current_review(ai_dialog(page))
    expect(page.locator("#tk-detail")).to_contain_text("优化后的工作项描述详情")
    assert ai_mock.calls[-1]["kind"] == "task" and ai_mock.calls[-1]["field"] == "detail"

    prog_input = page.locator("#tk-progress-body")
    prog_input.fill("进展原始文本")
    ai_mock.push([{
        "issue": "措辞", "quote": "进展原始文本", "replacement": "进展优化后文本", "reason": "表达更清晰",
    }])
    prog_box.locator('[data-ai-field="progress"]').click()
    dialog = ai_dialog(page)
    expect(dialog.locator("[data-ai-before]")).to_be_visible()
    assert ai_mock.calls[-1]["kind"] == "task" and ai_mock.calls[-1]["field"] == "progress"
    apply_current_review(dialog)
    expect(prog_input).to_contain_text("进展优化后文本")

    page.get_by_test_id("progress-add").click()
    expect(page.locator(".progress-entry.rel-draft").last).to_contain_text("进展优化后文本")

    page.locator("[data-ws-save]:visible").last.click()

    deadline = time.monotonic() + 15
    saved = None
    while time.monotonic() < deadline:
        detail = api.get(f"/api/v2/records/task/{task['id']}")
        bodies = [p.get("body", "") for p in (detail.get("progress") or [])]
        if any("进展优化后文本" in b for b in bodies):
            saved = detail
            break
        time.sleep(0.4)
    assert saved is not None, "保存后未在 API 进展中读到 AI 优化后的进展文本"
    assert saved["title"] == new_title
    assert "优化后的工作项描述详情" in saved["detail"]


def test_risk_and_agenda_progress_ai_button_and_context_guard(board_seed, field_ai_page, ai_mock) -> None:
    page = field_ai_page
    api: FieldAiApi = board_seed["api"]
    mod = board_seed["module"]
    stage = board_seed["stage"]
    today = date.today().isoformat()
    risk = api.create_record("risk", {
        "title": f"AI风险项{board_seed['tag']}",
        "desc": "供应链交付可能延迟",
        "status": "open",
        "owner": "王工",
        "module_id": mod["id"],
        "stage_id": stage["id"],
        "due": (date.today() + timedelta(days=5)).isoformat(),
        "due_date": (date.today() + timedelta(days=5)).isoformat(),
    })
    agenda = api.create_record("agenda", {
        "title": f"AI事项{board_seed['tag']}",
        "type": "report",
        "detail": "协调跨部门资源",
        "status": "open",
        "owner": "陈工",
        "module_id": mod["id"],
        "stage_id": stage["id"],
        "due_date": (date.today() + timedelta(days=5)).isoformat(),
    })
    assert risk["id"] > 0 and agenda["id"] > 0

    page.goto(f"{api.base}/?rec=risk:{risk['id']}")
    ensure_v1_edit_mode(page)
    expect(page.locator("#rk-desc")).to_be_visible(timeout=15000)
    page.locator('[data-rel-add="progress"]').click()
    expect(page.locator("#rk-progress-body.ProseMirror")).to_be_visible(timeout=15000)
    prog_box = page.locator("[data-md-field]", has=page.locator("#rk-progress-body"))
    wand = prog_box.locator('[data-ai-field="progress"]')
    expect(wand).to_be_visible()

    wand.click()
    assert ai_mock.calls == [], "风险进展为空时不应发请求"
    expect(page.locator("#toast")).to_contain_text("请先填写进展内容")

    page.locator("#rk-progress-body").fill("风险应对进展")
    ai_mock.push([{
        "issue": "措辞", "quote": "风险应对进展", "replacement": "风险应对措施已推进", "reason": "更明确",
    }])
    wand.click()
    dialog = ai_dialog(page)
    expect(dialog.locator("[data-ai-before]")).to_be_visible()
    assert ai_mock.calls[-1]["kind"] == "risk" and ai_mock.calls[-1]["field"] == "progress"
    dialog.get_by_test_id("field-ai-cancel").click()
    expect(dialog).not_to_be_visible()
    expect(page.locator("#rk-progress-body")).to_contain_text("风险应对进展")

    page.goto(f"{api.base}/?rec=agenda:{agenda['id']}")
    ensure_v1_edit_mode(page)
    expect(page.locator("#ag-detail")).to_be_visible(timeout=15000)
    page.locator('[data-rel-add="progress"]').click()
    expect(page.locator("#ag-progress-body.ProseMirror")).to_be_visible(timeout=15000)
    page.locator("#ag-progress-body").fill("事项跟进进展")
    ai_mock.push([{
        "issue": "措辞", "quote": "事项跟进进展", "replacement": "事项跟进已有结论", "reason": "更准确",
    }])
    ag_prog_box = page.locator("[data-md-field]", has=page.locator("#ag-progress-body"))
    ag_prog_box.locator('[data-ai-field="progress"]').click()
    dialog = ai_dialog(page)
    expect(dialog.locator("[data-ai-before]")).to_be_visible()
    assert ai_mock.calls[-1]["kind"] == "agenda" and ai_mock.calls[-1]["field"] == "progress"
    apply_current_review(dialog)
    expect(page.locator("#ag-progress-body")).to_contain_text("事项跟进已有结论")
