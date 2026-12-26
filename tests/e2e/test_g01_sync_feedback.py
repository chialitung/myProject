"""S-01 / G-01：三态同步反馈、慢请求持续 busy、保存失败不报成功与错误重试。"""

from __future__ import annotations

import json
import re
from pathlib import Path
import time

import pytest
from playwright.sync_api import Page, expect

AXE_FILE = Path("web/node_modules/axe-core/axe.min.js")


def _fulfill_json(route, data, status: int = 200):
    route.fulfill(status=status, content_type="application/json", body=json.dumps({"data": data, "revision": 7}))


def _fill_valid_requirement(page: Page, title: str = "G01验证需求") -> None:
    page.get_by_test_id("req-new-btn").click()
    drawer = page.get_by_test_id("req-drawer")
    expect(drawer).to_be_visible()
    page.get_by_test_id("req-title").fill(title)
    page.get_by_test_id("req-requester").evaluate(
        """el => {
            if (!Array.from(el.options).some(o => o.value === '测试提出人')) {
                const opt = document.createElement('option');
                opt.value = '测试提出人';
                opt.textContent = '测试提出人';
                el.appendChild(opt);
            }
        }"""
    )
    page.get_by_test_id("req-requester").select_option("测试提出人")
    desc = page.locator("#req-description")
    expect(desc).to_be_visible()
    desc.click()
    page.keyboard.insert_text("用于验证保存失败与重试的描述")


def test_s01c_initial_load_never_shows_synced_or_check(page: Page, server) -> None:
    page.goto(server["base_url"] + "/requirements")
    page.wait_for_timeout(2500)
    pills = page.locator(".ui-sync-status:visible")
    assert pills.count() == 0, f"初始空闲胶囊仍可见: {pills.all_inner_texts()}"
    assert page.locator(".ui-sync-status-check:visible").count() == 0
    assert "已同步" not in page.locator(".ui-sync-status").all_inner_texts()


def test_s01b_slow_load_busy_persists_8s(page: Page, server) -> None:
    held: list = []
    pattern = re.compile(r".*/api/v2/requirements(\?.*)?$")

    def hold_route(route):
        if route.request.method == "GET":
            held.append(route)
        else:
            route.fallback()

    page.route(pattern, hold_route)
    page.goto(server["base_url"] + "/requirements")
    deadline = time.monotonic() + 10
    while not held and time.monotonic() < deadline:
        page.wait_for_timeout(100)
    assert held, "列表请求未发出"
    page.wait_for_timeout(1000)
    pill = page.locator(".ui-sync-status")
    expect(pill).to_be_visible()
    expect(pill.locator(".ui-sync-status-spinner")).to_be_visible()
    assert page.locator(".ui-sync-status-check:visible").count() == 0

    page.wait_for_timeout(4500)
    expect(pill).to_be_visible()
    expect(pill.locator(".ui-sync-status-spinner")).to_be_visible()

    page.wait_for_timeout(2000)
    expect(pill).to_be_visible()
    expect(pill.locator(".ui-sync-status-spinner")).to_be_visible()

    page.unroute(pattern, hold_route)
    for r in held:
        _fulfill_json(r, {"items": [], "links": []})
    expect(pill).to_have_count(0, timeout=2000)


def test_s01a_and_s01d_save_500_retry_200(page: Page, server) -> None:
    save_calls: list = []

    def handle_save(route):
        save_calls.append(route.request.post_data)
        if len(save_calls) == 1:
            route.fulfill(
                status=500,
                content_type="application/json",
                body=json.dumps({"detail": "模拟保存失败"}, ensure_ascii=False),
            )
        else:
            body = json.loads(route.request.post_data or "{}")
            item = body.get("item") or {}
            item["progress"] = item.get("progress") or []
            route.fulfill(
                status=200,
                content_type="application/json",
                body=json.dumps({"data": {"item": item, "links": []}, "revision": 8}, ensure_ascii=False),
            )

    page.route("**/api/v2/requirements/save", handle_save)
    page.goto(server["base_url"] + "/requirements")
    expect(page.get_by_test_id("req-new-btn")).to_be_visible()
    page.wait_for_timeout(300)

    _fill_valid_requirement(page, "保存重试验证")
    page.get_by_test_id("req-save-btn").click()

    err_block = page.get_by_test_id("req-error")
    expect(err_block).to_be_visible()
    expect(err_block).to_contain_text("失败")
    expect(page.get_by_test_id("req-drawer")).to_be_visible()
    expect(page.get_by_test_id("req-title")).to_have_value("保存重试验证")
    assert page.locator(".ui-sync-status-check:visible").count() == 0
    assert page.get_by_test_id("req-saved-notice").count() == 0 or not page.get_by_test_id("req-saved-notice").is_visible()

    retry_btn = page.get_by_test_id("req-retry-btn")
    expect(retry_btn).to_be_visible()
    expect(retry_btn).to_be_enabled()
    assert page.locator(".ui-sync-status").evaluate("el => getComputedStyle(el).pointerEvents") == "none"
    assert page.locator(".ui-sync-status-retry").evaluate("el => getComputedStyle(el).pointerEvents") == "auto"
    retry_btn.focus()
    assert page.evaluate("document.activeElement && document.activeElement.getAttribute('data-testid')") == "req-retry-btn"

    page.wait_for_timeout(10000)
    expect(err_block).to_be_visible()
    expect(retry_btn).to_be_visible()
    assert page.locator(".ui-sync-status-check:visible").count() == 0

    retry_btn.click()
    expect(err_block).to_have_count(0, timeout=5000)
    expect(page.get_by_test_id("req-drawer")).to_have_count(0, timeout=5000)
    assert len(save_calls) == 2, f"保存请求次数应为 2，实际 {len(save_calls)}"


def test_s01e_toast_error_persistent_and_home_err_role(page: Page, server) -> None:
    def handle_runs(route):
        _fulfill_json(route, {"items": [{
            "id": "run-1", "report_date": "2026-12-25", "status": "finalized",
            "artifact_count": 1, "title": "测试周报", "created_at": "2026-12-25T10:00:00",
        }]})

    page.route(re.compile(r".*/api/v2/reports/runs(\?.*)?$"), handle_runs)
    page.route(
        "**/api/v2/reports/runs/run-1",
        lambda route: _fulfill_json(route, {"id": "run-1", "report_date": "2026-12-25", "artifacts": []}),
    )
    page.goto(server["base_url"] + "/reports")
    dl = page.locator('[data-testid="download-run-run-1"]')
    if dl.count() == 0:
        page.wait_for_timeout(1000)
    expect(dl.first).to_be_visible(timeout=10000)
    dl.first.click()

    toast = page.locator('.ui-toast[data-kind="danger"]')
    expect(toast).to_be_visible()
    assert toast.get_attribute("role") == "alert"
    page.wait_for_timeout(6000)
    expect(toast).to_be_visible()
    toast.locator(".ui-close-btn").focus()
    page.keyboard.press("Enter")
    expect(toast).to_have_count(0)


def test_s01e_home_toast_err_role_alert_and_no_2_8s_auto_hide(page: Page, server) -> None:
    def fail_module(route):
        if route.request.method == "POST":
            route.fulfill(status=500, content_type="application/json", body=json.dumps({"detail": "模块创建失败"}, ensure_ascii=False))
        else:
            route.fallback()

    page.route("**/api/v2/modules", fail_module)
    page.goto(server["base_url"] + "/")
    page.wait_for_selector("#toast", state="attached", timeout=15000)
    page.evaluate(
        """() => {
            const dlg = document.querySelector('#module-manager-dialog');
            if (dlg && !dlg.open) dlg.showModal();
        }"""
    )
    page.locator("#module-name").fill("重名冲突测试模块")
    page.locator('#module-add-form button[type="submit"]').click()
    toast = page.locator("#toast")
    expect(toast).to_contain_text("模块创建失败")
    assert toast.get_attribute("role") == "alert"
    expect(toast).to_have_class(re.compile(r".*\berr\b.*"))
    page.wait_for_timeout(3200)
    assert "show" in (toast.get_attribute("class") or "")


def test_s01_412_conflict_retry_never_bypasses(page: Page, server) -> None:
    save_posts: list = []
    get_lists: list = []

    def handle_save(route):
        if route.request.method != "POST":
            route.fallback()
            return
        save_posts.append(route.request.post_data)
        if len(save_posts) == 1:
            route.fulfill(
                status=412,
                content_type="application/json",
                body=json.dumps({"detail": "版本冲突：他人已修改"}, ensure_ascii=False),
            )
        else:
            body = json.loads(route.request.post_data or "{}")
            item = body.get("item") or {}
            route.fulfill(
                status=200,
                content_type="application/json",
                body=json.dumps({"data": {"item": item, "links": []}, "revision": 9}, ensure_ascii=False),
            )

    page.route("**/api/v2/requirements/save", handle_save)
    page.on("request", lambda req: get_lists.append(req.url) if re.search(r"/api/v2/requirements(\?.*)?$", req.url) and req.method == "GET" else None)

    page.goto(server["base_url"] + "/requirements")
    page.wait_for_timeout(400)
    _fill_valid_requirement(page, "412并发保护验证")
    page.get_by_test_id("req-save-btn").click()

    expect(page.get_by_test_id("req-error")).to_be_visible()
    expect(page.get_by_test_id("req-reload-btn")).to_be_visible()
    expect(page.get_by_test_id("req-drawer")).to_be_visible()
    assert len(save_posts) == 1
    assert page.locator(".ui-sync-status-check:visible").count() == 0

    # 普通保存重试按钮在 412 时必须隐藏
    assert page.get_by_test_id("req-retry-btn").count() == 0

    # 1) 未显式解决冲突前保存按钮禁用，且直接触发表单提交处理器也不发第二次保存
    expect(page.get_by_test_id("req-save-btn")).to_be_disabled()
    page.locator("#edit").evaluate("f => f.requestSubmit()")
    page.wait_for_timeout(500)
    assert len(save_posts) == 1, f"412 后直接点击保存绕过冲突保护发出了第 {len(save_posts)} 次请求"
    expect(page.get_by_test_id("req-title")).to_have_value("412并发保护验证")

    # 2) 点击错误胶囊重试入口：必须进入重新加载/冲突解决流程而不是再次保存
    before_gets = len(get_lists)
    cap_retry = page.locator(".ui-sync-status-retry")
    expect(cap_retry).to_be_visible()
    cap_retry.click()
    expect(page.get_by_test_id("req-error")).to_be_hidden(timeout=8000)
    assert len(save_posts) == 1, f"胶囊重试触发了未确认保存，共 {len(save_posts)} 次 POST"
    assert len(get_lists) > before_gets, "胶囊重试未触发重新加载流程"
    expect(page.get_by_test_id("req-drawer")).to_be_visible()


def test_s01_toast_retry_real_request_count_and_no_fake_button(page: Page, server) -> None:
    detail_calls: list = []
    state = {"fail_next": True, "empty": False}

    page.route(
        re.compile(r".*/api/v2/reports/runs(\?.*)?$"),
        lambda route: _fulfill_json(route, {"items": [{
            "id": "run-1", "report_date": "2026-12-25", "status": "finalized",
            "artifact_count": 1, "title": "测试周报", "created_at": "2026-12-25T10:00:00",
        }]}),
    )

    def handle_detail(route):
        detail_calls.append(route.request.url)
        if state["fail_next"]:
            state["fail_next"] = False
            route.fulfill(status=500, content_type="application/json", body=json.dumps({"detail": "模拟读取失败"}, ensure_ascii=False))
            return
        artifacts = [] if state["empty"] else [{"id": "art-1", "recipient_snapshot": []}]
        _fulfill_json(route, {"id": "run-1", "report_date": "2026-12-25", "artifacts": artifacts})

    page.route("**/api/v2/reports/runs/run-1", handle_detail)
    page.goto(server["base_url"] + "/reports")
    mail_btn = page.locator('button[aria-label="邮件"]').first
    expect(mail_btn).to_be_visible(timeout=10000)
    mail_btn.click()

    fail_toast = page.locator('.ui-toast[data-kind="danger"]', has_text="模拟读取失败")
    expect(fail_toast).to_be_visible()
    retry = fail_toast.locator(".ui-toast-retry")
    expect(retry).to_be_visible()
    before = len(detail_calls)
    retry.click()
    expect(page.get_by_role("dialog", name="发送周报邮件")).to_be_visible(timeout=8000)
    assert len(detail_calls) == before + 1, f"点击 Toast 重试后详情请求数应从 {before} 变为 {before + 1}，实际 {len(detail_calls)}"
    expect(fail_toast).to_have_count(0)

    page.keyboard.press("Escape")
    expect(page.get_by_role("dialog", name="发送周报邮件")).to_have_count(0, timeout=5000)

    # 下载失败的异步错误同样可通过 Toast 重试闭环（请求计数 +1）
    state["fail_next"] = True
    dl_btn = page.locator('[data-testid="download-run-run-1"]').first
    dl_btn.click()
    dl_toast = page.locator('.ui-toast[data-kind="danger"]', has_text="模拟读取失败")
    expect(dl_toast).to_be_visible()
    before_dl = len(detail_calls)
    dl_toast.locator(".ui-toast-retry").click()
    page.wait_for_timeout(1200)
    assert len(detail_calls) == before_dl + 1, "下载 Toast 重试未重新发起详情请求"

    # 非重试性提示（无产物/校验提示）不得渲染假重试按钮，但保留 alert 与关闭
    state["empty"] = True
    mail_btn.click()
    notice = page.locator('.ui-toast[data-kind="danger"]', has_text="暂无邮件产物")
    expect(notice).to_be_visible()
    assert notice.get_attribute("role") == "alert"
    expect(notice.locator(".ui-toast-retry")).to_have_count(0)
    expect(notice.locator(".ui-close-btn")).to_have_count(1)


def test_s01_gantt_shift_failure_toast_retry_request_count(browser, server) -> None:
    import httpx
    import uuid

    base = server["base_url"]
    client = httpx.Client(base_url=base, trust_env=False, timeout=20.0)
    sess = client.get("/api/v2/session").json()["data"]
    rev = int(sess.get("revision") or 0)
    client.headers.update({
        "X-CSRF-Token": sess["csrf_token"], "X-Requested-With": "XMLHttpRequest", "Origin": base,
    })

    def post(path: str, body: dict) -> dict:
        nonlocal rev
        r = client.post(path, json=body, headers={"Idempotency-Key": uuid.uuid4().hex, "If-Match": f'"rev-{rev}"'})
        payload = r.json()
        if isinstance(payload.get("revision"), int):
            rev = payload["revision"]
        assert r.status_code in (200, 201), f"{path} -> {r.status_code}: {payload}"
        return payload["data"]

    mod = post("/api/v2/modules", {"name": f"甘特重试模块{uuid.uuid4().hex[:5]}"})
    stage = post("/api/v2/stages", {
        "module_id": mod["id"], "stage_key": "dev", "name": "开发实施",
        "plan_start": "2026-12-01", "plan_end": "2026-12-31",
    })
    task = post("/api/v2/records", {
        "kind": "task",
        "data": {
            "module_id": mod["id"], "stage_id": stage["id"], "title": "甘特排期重试任务",
            "owner": "林工", "detail": "甘特排期重试详情", "plan_start": "2026-12-10", "due_date": "2026-12-20", "status": "doing",
        },
    })
    client.close()

    context = browser.new_context(viewport={"width": 1440, "height": 900}, locale="zh-CN")
    page = context.new_page()
    patch_attempts: list = []

    def handle_patch(route):
        if route.request.method == "PATCH" and f"/records/task/{task['id']}" in route.request.url:
            patch_attempts.append(route.request.url)
            if len(patch_attempts) == 1:
                route.fulfill(status=500, content_type="application/json", body=json.dumps({"detail": "模拟排期保存失败"}, ensure_ascii=False))
            else:
                route.continue_()
        else:
            route.fallback()

    page.route("**/api/v2/records/task/*", handle_patch)
    page.goto(base + "/gantt")
    expand_btn = page.get_by_role("button", name="展开").first
    expect(expand_btn).to_be_visible(timeout=15000)
    expand_btn.click()
    bar = page.locator(".gantt-bar--task").first
    expect(bar).to_be_visible(timeout=15000)
    bar.evaluate("el => el.click()")
    shift_btn = page.get_by_test_id("gantt-shift-next")
    expect(shift_btn).to_be_visible()
    shift_btn.click()
    expect(page.get_by_test_id("gantt-confirm-bar")).to_be_visible()
    page.get_by_test_id("gantt-confirm-btn").click()

    fail_toast = page.locator('.ui-toast[data-kind="danger"]', has_text="模拟排期保存失败")
    expect(fail_toast).to_be_visible(timeout=8000)
    assert len(patch_attempts) == 1
    retry = fail_toast.locator(".ui-toast-retry")
    expect(retry).to_be_visible()
    retry.click()
    expect(fail_toast).to_have_count(0, timeout=8000)
    expect(page.locator('.ui-toast[data-kind="ok"]', has_text="排期已更新")).to_be_visible(timeout=8000)
    assert len(patch_attempts) == 2, f"排期 Toast 重试应恰好发出第 2 次 PATCH，实际 {len(patch_attempts)}"
    context.close()


def test_s01_412_delayed_reload_blocks_save(page: Page, server) -> None:
    save_posts: list = []
    held_gets: list = []
    hold_once = {"flag": False}

    def handle_save(route):
        save_posts.append(route.request.post_data)
        route.fulfill(
            status=412,
            content_type="application/json",
            body=json.dumps({"detail": "版本冲突：他人已修改"}, ensure_ascii=False),
        )

    pattern = re.compile(r".*/api/v2/requirements(\?.*)?$")

    def handle_get(route):
        if route.request.method == "GET" and hold_once["flag"]:
            hold_once["flag"] = False
            held_gets.append(route)
        else:
            route.fallback()

    page.route("**/api/v2/requirements/save", handle_save)
    page.route(pattern, handle_get)
    page.goto(server["base_url"] + "/requirements")
    page.wait_for_timeout(500)
    _fill_valid_requirement(page, "延迟重载竞态验证")
    page.get_by_test_id("req-save-btn").click()
    expect(page.get_by_test_id("req-reload-btn")).to_be_visible()
    assert len(save_posts) == 1

    hold_once["flag"] = True
    page.locator(".ui-sync-status-retry").click()
    deadline = time.monotonic() + 5
    while not held_gets and time.monotonic() < deadline:
        page.wait_for_timeout(50)
    assert held_gets, "重载 GET 未被挂起"
    page.wait_for_timeout(300)

    save_btn = page.get_by_test_id("req-save-btn")
    # 延迟重载期间直接触发表单提交处理器，并断言 POST 不增加
    page.locator("#edit").evaluate("f => f.requestSubmit()")
    page.wait_for_timeout(1000)
    assert len(save_posts) == 1, f"延迟重载期间保存发出了额外 POST，共 {len(save_posts)} 次"
    assert save_btn.is_disabled(), "延迟重载期间保存按钮未禁用"

    for r in held_gets:
        try:
            _fulfill_json(r, {"items": [], "links": []})
        except Exception:
            pass
    expect(save_btn).to_be_enabled(timeout=5000)
    assert len(save_posts) == 1, "重载完成后仍发出了额外 POST"
    expect(page.get_by_test_id("req-title")).to_have_value("延迟重载竞态验证")


def test_s01_412_failed_reload_keeps_save_blocked(page: Page, server) -> None:
    save_posts: list = []
    fail_next_get = {"flag": False}

    def handle_save(route):
        save_posts.append(route.request.post_data)
        route.fulfill(
            status=412,
            content_type="application/json",
            body=json.dumps({"detail": "版本冲突：他人已修改"}, ensure_ascii=False),
        )

    pattern = re.compile(r".*/api/v2/requirements(\?.*)?$")

    def handle_get(route):
        if route.request.method == "GET" and fail_next_get["flag"]:
            fail_next_get["flag"] = False
            route.fulfill(status=500, content_type="application/json", body=json.dumps({"detail": "重载列表失败"}, ensure_ascii=False))
        else:
            route.fallback()

    page.route("**/api/v2/requirements/save", handle_save)
    page.route(pattern, handle_get)
    page.goto(server["base_url"] + "/requirements")
    page.wait_for_timeout(500)
    _fill_valid_requirement(page, "重载失败守卫验证")
    page.get_by_test_id("req-save-btn").click()
    expect(page.get_by_test_id("req-reload-btn")).to_be_visible()
    assert len(save_posts) == 1

    fail_next_get["flag"] = True
    page.locator(".ui-sync-status-retry").click()
    expect(page.get_by_test_id("req-error")).to_contain_text("重载列表失败", timeout=8000)
    expect(page.get_by_test_id("req-reload-btn")).to_be_visible()
    save_btn = page.get_by_test_id("req-save-btn")
    assert save_btn.is_disabled(), "重载失败后 lastWas412 未保留导致保存按钮可用"
    page.locator("#edit").evaluate("f => f.requestSubmit()")
    page.wait_for_timeout(800)
    assert len(save_posts) == 1, f"重载失败后点击保存发出了 POST，共 {len(save_posts)} 次"
    expect(page.get_by_test_id("req-title")).to_have_value("重载失败守卫验证")

    # 再次通过胶囊重试（这次重载放行）恢复，全程无新增保存 POST
    page.locator(".ui-sync-status-retry").click()
    expect(page.get_by_test_id("req-error")).to_be_hidden(timeout=8000)
    assert len(save_posts) == 1


def test_s01_saved_view_delete_toast_never_deletes_newly_selected_view(page: Page, server) -> None:
    delete_targets: list[str] = []
    views = [
        {"id": "view-a", "name": "视图甲", "view_kind": "gantt", "config": {"route": "/gantt", "query": {}}, "is_default": False},
        {"id": "view-b", "name": "视图乙", "view_kind": "gantt", "config": {"route": "/gantt", "query": {}}, "is_default": False},
    ]

    page.route(
        re.compile(r".*/api/v2/views(\?.*)?$"),
        lambda route: route.fulfill(status=200, content_type="application/json", body=json.dumps({"data": views, "revision": 7})),
    )

    def handle_delete(route):
        m = re.search(r"/api/v2/views/([^/]+)/delete", route.request.url)
        if m and route.request.method == "POST":
            delete_targets.append(m.group(1))
            route.fulfill(status=500, content_type="application/json", body=json.dumps({"detail": "模拟删除视图失败"}, ensure_ascii=False))
        else:
            route.fallback()

    page.route("**/api/v2/views/*/delete", handle_delete)
    page.goto(server["base_url"] + "/gantt")
    sel = page.locator('[data-testid="saved-view-select"]')
    expect(sel).to_be_visible(timeout=15000)
    expect(page.locator('[data-testid="saved-view-select"] option[value="view-a"]')).to_have_count(1, timeout=10000)
    sel.select_option("view-a")
    expect(sel).to_have_value("view-a")

    page.locator('[aria-label="删除所选视图"]').click()
    toast = page.locator('.ui-toast[data-kind="danger"]', has_text="模拟删除视图失败")
    expect(toast).to_be_visible()
    assert delete_targets == ["view-a"], f"首次删除请求目标错误: {delete_targets}"

    # 破坏性删除 Toast 不渲染重试按钮；即使遗留旧 Toast 也不会删除后来选中的 B
    assert toast.locator(".ui-toast-retry").count() == 0

    sel.select_option("view-b")
    expect(sel).to_have_value("view-b")
    if toast.locator(".ui-toast-retry").count() > 0:
        toast.locator(".ui-toast-retry").first.click()
    page.wait_for_timeout(600)
    assert delete_targets == ["view-a"], f"切换视图后旧 Toast 删除了新目标: {delete_targets}"
    expect(sel).to_have_value("view-b")
