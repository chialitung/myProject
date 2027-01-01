"""M6 real-backend E2E tests (no page.route mocks on business APIs)."""

from __future__ import annotations

import json
import re
import sqlite3
import subprocess
import sys
import tempfile
import urllib.parse
import uuid
from datetime import date, timedelta

import httpx
import pytest
from playwright.sync_api import expect

TODAY = date.today()


def iso(offset: int) -> str:
    return (TODAY + timedelta(days=offset)).isoformat()


def yesterday() -> str:
    return (TODAY - timedelta(days=1)).isoformat()


class RealApi:
    def __init__(self, base_url: str) -> None:
        self.base = base_url
        self.client = httpx.Client(base_url=base_url, trust_env=False, timeout=20.0)
        sess = self.get("/api/v2/session")
        self.csrf = sess["data"]["csrf_token"]
        self.rev = int(sess.get("revision") or 0)
        self.client.headers.update(
            {
                "X-Requested-With": "XMLHttpRequest",
                "X-CSRF-Token": self.csrf,
                "Origin": self.base,
            }
        )

    def req(self, method: str, path: str, body=None, if_match: bool = False, ok=(200, 201)) -> dict:
        headers = {}
        if method not in ("GET", "HEAD", "OPTIONS"):
            headers["Idempotency-Key"] = uuid.uuid4().hex
        if if_match or method == "PATCH" or path == "/api/v2/commands" or path == "/api/v2/links":
            headers["If-Match"] = f'"rev-{self.rev}"'
        resp = self.client.request(method, path, json=body, headers=headers)
        payload = resp.json()
        if isinstance(payload, dict) and isinstance(payload.get("revision"), int):
            self.rev = payload["revision"]
        assert resp.status_code in ok, f"{method} {path} -> {resp.status_code}: {payload}"
        return payload

    def get(self, path: str) -> dict:
        resp = self.client.get(path)
        payload = resp.json()
        assert resp.status_code == 200, f"GET {path}: {payload}"
        if isinstance(payload.get("revision"), int):
            self.rev = payload["revision"]
        return payload

    def create_module(self, name: str | None = None) -> dict:
        name = name or f"模块{uuid.uuid4().hex[:6]}"
        return self.req("POST", "/api/v2/modules", {"name": name}, ok=(201,))["data"]

    def create_stage(self, module_id: int, name: str | None = None, stage_key: str = "dev") -> dict:
        return self.req(
            "POST",
            "/api/v2/stages",
            {
                "module_id": module_id,
                "stage_key": stage_key,
                "name": name or f"阶段{uuid.uuid4().hex[:5]}",
                "plan_start": iso(-10),
                "plan_end": iso(20),
            },
            ok=(201,),
        )["data"]

    def create_record(self, kind: str, data: dict) -> dict:
        return self.req("POST", "/api/v2/records", {"kind": kind, "data": data}, ok=(201,))["data"]

    def create_task(self, module_id: int, stage_id: int, title: str, **kw) -> dict:
        data = {
            "module_id": module_id,
            "stage_id": stage_id,
            "title": title,
            "owner": kw.pop("owner", "张三"),
            "detail": kw.pop("detail", "详细说明内容"),
            "due_date": kw.pop("due_date", iso(7)),
            "plan_start": kw.pop("plan_start", iso(-2)),
            "status": kw.pop("status", "todo"),
        }
        if data["status"] == "done":
            data["actual_date"] = kw.pop("actual_date", data["due_date"])
            data["result"] = kw.pop("result", "已完成交付")
        data.update(kw)
        return self.create_record("task", data)

    def detail(self, kind: str, rid: int) -> dict:
        return self.get(f"/api/v2/records/{kind}/{rid}")["data"]

    def patch_record(self, kind: str, rid: int, changes: dict, extra: dict | None = None) -> dict:
        body = {"changes": changes}
        if extra:
            body.update(extra)
        return self.req("PATCH", f"/api/v2/records/{kind}/{rid}", body, if_match=True)["data"]

    def link(self, src: str, dst: str, ltype: str = "depends") -> dict:
        return self.req("POST", "/api/v2/links", {"from": src, "to": dst, "type": ltype}, if_match=True)["data"]


@pytest.fixture
def api(server) -> RealApi:
    return RealApi(server["base_url"])


@pytest.fixture
def live_page(browser, server):
    context = browser.new_context(viewport={"width": 1440, "height": 900}, locale="zh-CN")
    page = context.new_page()
    errors: list[str] = []
    console_errors: list[str] = []
    page.on("pageerror", lambda err: errors.append(str(err)))
    page.on("console", lambda msg: console_errors.append(msg.text) if msg.type == "error" else None)
    page._m6_console_errors = console_errors  # type: ignore[attr-defined]
    try:
        yield page
    finally:
        context.close()
        assert errors == [], f"pageerror: {errors}"


def q_of(url: str) -> dict[str, list[str]]:
    return urllib.parse.parse_qs(urllib.parse.urlparse(url).query)


def bulk_insert_tasks(db_path, module_id: int, stage_id: int, count: int) -> int:
    now = iso(0)
    conn = sqlite3.connect(str(db_path), timeout=30)
    try:
        conn.execute("PRAGMA busy_timeout=30000")
        cur = conn.execute("SELECT COALESCE(MAX(id), 0) FROM records").fetchone()
        start_id = int(cur[0]) + 1
        next_alloc = int(conn.execute("SELECT next_id FROM id_alloc WHERE kind='record'").fetchone()[0])
        start_id = max(start_id, next_alloc)
        conn.execute("BEGIN IMMEDIATE")
        rows, details, fts = [], [], []
        for i in range(count):
            rid = start_id + i
            status = "todo" if i % 3 else "doing"
            title = f"虚拟滚动合成任务{rid}"
            due = iso((i % 20) - 5)
            rows.append((rid, "task", title, status, module_id, stage_id, "压测员", i + 1, due, due, now, now, i % 500, now, 1))
            details.append((rid, "合成详情", "", None, None, None, None))
            fts.append((rid, title, "合成详情", "压测员", "task"))
        conn.executemany(
            "INSERT INTO records (id, kind, title, status, module_id, stage_id, owner, order_no, plan_start, due_date, created_at, updated_at, source_progress, revision, need_info) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, NULL, 1, 0)",
            [(r[0], r[1], r[2], r[3], r[4], r[5], r[6], r[7], r[8], r[9], r[10], r[11]) for r in rows],
        )
        conn.executemany(
            "INSERT INTO task_details (record_id, detail, result) VALUES (?, ?, ?)",
            [(d[0], d[1], d[2]) for d in details],
        )
        conn.executemany(
            "INSERT INTO record_fts (rowid, title, body, owner, kind) VALUES (?, ?, ?, ?, ?)",
            fts,
        )
        conn.execute(
            "UPDATE id_alloc SET next_id = ? WHERE kind = 'record'",
            (start_id + count + 10,),
        )
        conn.execute("UPDATE workspace_meta SET revision = revision + 1, updated_at = ? WHERE id = 1", (now,))
        conn.commit()
        return start_id
    finally:
        conn.close()


def test_a_workbench_kpi_drilldown_and_queues(live_page, api, server) -> None:
    mod = api.create_module("工作台验收模块")
    stg = api.create_stage(mod["id"], "工作台开发")
    api.create_task(mod["id"], stg["id"], "工作台逾期任务1", due_date=iso(-3), plan_start=iso(-6))
    api.create_task(mod["id"], stg["id"], "工作台进行中任务1", status="doing", due_date=iso(5))
    for i in range(22):
        api.create_task(mod["id"], stg["id"], f"队列分页任务{i:02d}", due_date=iso((i % 12) + 1))
    api.create_record("risk", {"title": "工作台开放风险", "desc": "风险描述", "status": "open", "owner": "王工", "due": iso(4), "due_date": iso(4), "module_id": mod["id"]})
    api.create_record("agenda", {"title": "工作台开放事项", "agenda_type": "communicate", "status": "open", "owner": "陈工", "due_date": iso(3), "module_id": mod["id"]})

    base = server["base_url"]
    hb = api.get("/api/v2/home-board")["data"]
    today = hb["today"]
    active_mod_ids = {m["id"] for m in hb["modules"] if not m["archived"]}
    planned = [st for st in hb["stages"] if st.get("planEnd") and st["status"] != "na" and st.get("moduleId") in active_mod_ids]
    done_n = sum(1 for st in planned if st["status"] == "done")
    overdue_n = sum(1 for st in planned if st["status"] != "done" and st["planEnd"] < today)
    api.req("POST", "/api/v2/stages", {
        "module_id": mod["id"], "stage_key": "uat", "name": "工作台逾期阶段",
        "plan_start": iso(-8), "plan_end": iso(-2),
    }, ok=(201,))
    overdue_n += 1

    live_page.goto(f"{base}/")
    live_page.locator("section.gantt-wrap").wait_for()
    expect(live_page.locator("button.stat")).to_have_count(5)
    expect(live_page.locator(".sidebar-nav")).to_have_count(0)
    # 首页恢复 1.0 阶段指标卡，按 1.0 口径断言（阶段完成与逾期阶段数，下钻为指标明细弹窗）。
    expect(live_page.locator('button.stat[data-metric="1"] .v')).to_contain_text(f"{done_n}")
    expect(live_page.locator('button.stat[data-metric="2"] .v')).to_contain_text(str(overdue_n))

    live_page.locator('button.stat[data-metric="2"]').click()
    expect(live_page.locator("#metric-details[open]")).to_be_visible()
    expect(live_page.locator("#metric-title")).to_have_text("逾期阶段")
    expect(live_page.locator("#metric-count")).to_contain_text(f"共 {overdue_n} 条")
    live_page.locator("#metric-details .dr-x").click()
    expect(live_page.locator("#metric-details")).not_to_have_attribute("open", "")

    live_page.goto(f"{base}/")
    live_page.locator("#keywork-list .mini-row").first.wait_for()
    assert live_page.locator("#kw-period").count() == 0
    first_count = live_page.locator("#keywork-list .mini-row").count()
    assert 1 <= first_count <= 12
    more_btn = live_page.locator("#keywork-list .show-more")
    if more_btn.count() and more_btn.is_visible():
        more_btn.click()
        live_page.wait_for_function(
            "(n) => document.querySelectorAll('#keywork-list .mini-row').length > n",
            arg=first_count,
        )
    keys = live_page.locator("#keywork-list .mini-row").evaluate_all("els => els.map(e => e.dataset.task)")
    assert len(keys) == len(set(keys)), f"三栏加载更多出现重复项: {keys}"


def test_b_drawer_form_required_precheck_progress_and_reopen(live_page, api, server) -> None:
    mod = api.create_module("抽屉表单模块")
    stg = api.create_stage(mod["id"], "抽屉开发")
    dup_title = f"预检验收相似任务{uuid.uuid4().hex[:5]}专项"
    api.create_task(mod["id"], stg["id"], dup_title)
    task = api.create_task(mod["id"], stg["id"], "抽屉原始标题ABC", owner="张三")
    orig_rev = int(task["revision"])

    patch_count = {"n": 0}
    ai_requests: list[str] = []

    def on_req(req):
        if req.method == "PATCH" and "/api/v2/records/" in req.url:
            patch_count["n"] += 1
        if "/api/" in req.url and ("/ai/" in req.url or "/precheck?ai" in req.url):
            ai_requests.append(req.url)

    live_page.on("request", on_req)
    base = server["base_url"]
    live_page.goto(f"{base}/board?rec=task:{task['id']}")
    drawer = live_page.locator(f'[data-endpoint="task:{task["id"]}"]')
    drawer.wait_for()
    expect(drawer.locator(".drawer-title")).to_have_text("抽屉原始标题ABC")
    rec_chrome = drawer.evaluate(
        """el => {
          const header = el.querySelector('.ui-drawer-header');
          const body = el.querySelector('.drawer-body');
          const footer = el.querySelector('.ui-drawer-footer');
          const closeBtn = header.querySelector('.ui-close-btn');
          const title = header.querySelector('h2.drawer-title');
          const del = footer.querySelector('[data-testid="drawer-delete-btn"]');
          const edit = footer.querySelector('[data-testid="drawer-edit-btn"]');
          const fcs = getComputedStyle(footer);
          return {
            width: el.getBoundingClientRect().width,
            closeFirst: header.firstElementChild === closeBtn,
            closeLeftOfTitle: closeBtn.getBoundingClientRect().x < title.getBoundingClientRect().x,
            titleLine: getComputedStyle(title).lineHeight,
            headerMinH: parseFloat(getComputedStyle(header).minHeight),
            footerFixed: footer.parentElement === el && !body.contains(footer),
            footerSingleLine: fcs.flexWrap === 'nowrap',
            footerMinH: parseFloat(fcs.minHeight),
            footerPad: fcs.paddingTop + '/' + fcs.paddingLeft,
            bodyAboveFooter: body.getBoundingClientRect().bottom <= footer.getBoundingClientRect().top + 1,
            delLeftOfEdit: (del.compareDocumentPosition(edit) & Node.DOCUMENT_POSITION_FOLLOWING) !== 0,
            editLast: footer.lastElementChild === edit,
          };
        }"""
    )
    assert abs(rec_chrome["width"] - 560) <= 1, rec_chrome
    assert rec_chrome["closeFirst"] and rec_chrome["closeLeftOfTitle"], rec_chrome
    assert rec_chrome["titleLine"] == "24px" and rec_chrome["headerMinH"] >= 60, rec_chrome
    assert rec_chrome["footerFixed"] and rec_chrome["footerSingleLine"] and rec_chrome["bodyAboveFooter"], rec_chrome
    assert rec_chrome["footerMinH"] >= 64 and rec_chrome["footerPad"] == "12px/20px", rec_chrome
    assert rec_chrome["delLeftOfEdit"] and rec_chrome["editLast"], rec_chrome

    drawer.get_by_test_id("drawer-edit-btn").click()
    form = drawer.get_by_test_id("record-form")
    form.wait_for()
    # Untouched form must not report dirty
    expect(drawer.locator(".save-dirty")).to_have_count(0)

    # Required title validation must not send PATCH
    before_patches = patch_count["n"]
    drawer.get_by_test_id("form-title").locator("input").fill("")
    drawer.get_by_test_id("form-save-btn").click()
    expect(drawer.get_by_test_id("form-error-banner")).to_contain_text("标题")
    assert patch_count["n"] == before_patches

    # Local precheck surfaces similar duplicate card and never calls AI
    drawer.get_by_test_id("form-title").locator("input").fill(dup_title)
    dups = drawer.get_by_test_id("precheck-duplicates")
    dups.wait_for(timeout=6000)
    expect(dups.locator(".precheck-dup-card").first).to_be_visible()
    assert ai_requests == []

    # Clicking duplicate card pushes a new drawer layer without losing current draft
    dups.locator(".precheck-dup-card").first.click()
    expect(live_page.locator(".record-drawer")).to_have_count(2)
    live_page.keyboard.press("Escape")
    expect(live_page.locator(".record-drawer")).to_have_count(1)
    expect(drawer.get_by_test_id("form-title").locator("input")).to_have_value(dup_title)

    # Fill owner & add progress then save
    new_title = f"抽屉修改后新标题{uuid.uuid4().hex[:4]}"
    drawer.get_by_test_id("form-title").locator("input").fill(new_title)
    drawer.get_by_test_id("form-owner").locator("input").fill("李四")
    drawer.get_by_test_id("progress-body").fill("完成表单联调进展")
    drawer.get_by_test_id("progress-add").click()
    drawer.locator(".progress-item.is-pending").first.wait_for()

    drawer.get_by_test_id("form-save-btn").click()
    expect(drawer).to_have_count(0, timeout=8000)

    saved = api.detail("task", task["id"])
    assert saved["title"] == new_title
    assert saved["owner"] == "李四"
    assert int(saved["revision"]) > orig_rev
    assert any(p.get("body") == "完成表单联调进展" for p in saved.get("progress", []))

    # Reopen fresh to verify detail persistence
    live_page.goto(f"{base}/board?rec=task:{task['id']}", wait_until="domcontentloaded")
    fresh = live_page.locator(f'[data-endpoint="task:{task["id"]}"]')
    expect(fresh.locator(".drawer-title")).to_have_text(new_title)
    expect(fresh.get_by_test_id("drawer-summary")).to_contain_text("李四")
    assert ai_requests == []


def test_b2_draft_kept_on_close_and_multi_drawer_deeplink(live_page, api, server) -> None:
    mod = api.create_module("草稿深链模块")
    stg = api.create_stage(mod["id"], "草稿阶段")
    t1 = api.create_task(mod["id"], stg["id"], "草稿保留任务一")
    t2 = api.create_task(mod["id"], stg["id"], "草稿深链任务二")
    r1 = api.create_record("risk", {"title": "深链风险三", "desc": "风险描述", "status": "open", "owner": "王", "module_id": mod["id"]})

    base = server["base_url"]
    live_page.goto(f"{base}/board?rec=task:{t1['id']}")
    drawer = live_page.locator(f'[data-endpoint="task:{t1["id"]}"]')
    drawer.get_by_test_id("drawer-edit-btn").wait_for()
    drawer.get_by_test_id("drawer-edit-btn").click()
    drawer.get_by_test_id("form-title").locator("input").fill("未保存本地草稿标题")
    expect(drawer.locator(".save-dirty")).to_have_text("未保存")
    drawer.locator('button[aria-label="关闭抽屉"]').click()
    guard = live_page.get_by_role("alertdialog", name="保存对当前记录的修改？")
    expect(guard).to_be_visible()
    expect(live_page.locator(f'[data-endpoint="task:{t1["id"]}"]')).to_be_visible()
    stored = live_page.evaluate(f"() => localStorage.getItem('tm2.draft.task:{t1['id']}')")
    assert stored and "未保存本地草稿标题" in stored

    guard.locator('[data-dirty-action="stay"]').click()
    expect(guard).to_have_count(0)
    expect(drawer.get_by_test_id("form-title").locator("input")).to_have_value("未保存本地草稿标题")
    stored = live_page.evaluate(f"() => localStorage.getItem('tm2.draft.task:{t1['id']}')")
    assert stored and "未保存本地草稿标题" in stored

    drawer.locator('button[aria-label="关闭抽屉"]').click()
    expect(guard).to_be_visible()
    guard.locator('[data-dirty-action="discard"]').click()
    live_page.locator(f'[data-endpoint="task:{t1["id"]}"]').wait_for(state="detached")

    # Reopen and restore draft into form, then Ctrl+S saves via tm2:save
    live_page.goto(f"{base}/board?rec=task:{t1['id']}")
    d2 = live_page.locator(f'[data-endpoint="task:{t1["id"]}"]')
    d2.get_by_test_id("drawer-edit-btn").wait_for()
    d2.get_by_test_id("drawer-edit-btn").click()
    d2.get_by_test_id("draft-restored-banner").wait_for()
    expect(d2.get_by_test_id("form-title").locator("input")).to_have_value("未保存本地草稿标题")
    live_page.keyboard.press("Control+s")
    expect(d2).to_have_count(0, timeout=8000)
    assert api.detail("task", t1["id"])["title"] == "未保存本地草稿标题"

    live_page.goto(f"{base}/board?rec=task:{t1['id']},risk:{r1['id']},task:{t2['id']}")
    expect(live_page.locator(".record-drawer")).to_have_count(3)
    live_page.reload()
    expect(live_page.locator(".record-drawer")).to_have_count(3)
    live_page.keyboard.press("Escape")
    live_page.wait_for_function("() => new URLSearchParams(location.search).get('rec').split(',').length === 2")
    expect(live_page.locator(".record-drawer")).to_have_count(2)


def test_c_conflict_412_merge_keeps_server_and_mine(live_page, api, server) -> None:
    mod = api.create_module("冲突合并模块")
    stg = api.create_stage(mod["id"], "冲突阶段")
    t = api.create_task(mod["id"], stg["id"], "冲突初始标题", owner="张三")

    base = server["base_url"]
    live_page.goto(f"{base}/board?rec=task:{t['id']}")
    drawer = live_page.locator(f'[data-endpoint="task:{t["id"]}"]')
    drawer.get_by_test_id("drawer-edit-btn").wait_for()
    drawer.get_by_test_id("drawer-edit-btn").click()
    drawer.get_by_test_id("form-owner").locator("input").fill("我的负责人赵六")
    drawer.get_by_test_id("form-title").locator("input").fill("我的标题版本")

    # External write advances workspace revision
    api.patch_record("task", t["id"], {"title": "服务器外部标题", "owner": "服务器外部人"})

    drawer.get_by_test_id("form-save-btn").click()
    live_page.get_by_test_id("conflict-dialog").wait_for(timeout=8000)
    row = live_page.locator('[data-conflict-field="owner"]')
    expect(row).to_contain_text("我的负责人赵六")

    # Choose mine for title, keep server owner via radio
    live_page.locator('input[name="conflict-title"][value="mine"]').check()
    live_page.locator('input[name="conflict-owner"][value="server"]').check()
    live_page.get_by_test_id("conflict-merge-save").click()

    expect(live_page.get_by_test_id("conflict-dialog")).to_have_count(0, timeout=8000)
    expect(drawer).to_have_count(0, timeout=8000)
    live_page.goto(f"{base}/board?rec=task:{t['id']}")
    expect(drawer.locator(".drawer-title")).to_have_text("我的标题版本", timeout=8000)
    detail = api.detail("task", t["id"])
    assert detail["title"] == "我的标题版本"
    assert detail["owner"] == "服务器外部人"


def test_c2_unfinished_dependencies_409_confirm(live_page, api, server) -> None:
    mod = api.create_module("依赖确认模块")
    stg = api.create_stage(mod["id"], "依赖阶段")
    pre = api.create_task(mod["id"], stg["id"], "前置未完成依赖项", status="todo")
    main = api.create_task(mod["id"], stg["id"], "需要完成的主工作项", status="doing")
    api.link(f"task:{main['id']}", f"task:{pre['id']}", "depends")

    base = server["base_url"]
    live_page.goto(f"{base}/board?rec=task:{main['id']}")
    drawer = live_page.locator(f'[data-endpoint="task:{main["id"]}"]')
    drawer.get_by_test_id("drawer-edit-btn").wait_for()
    drawer.get_by_test_id("drawer-edit-btn").click()
    drawer.get_by_test_id("form-status").select_option("done")
    drawer.get_by_test_id("form-actual-date").locator("input").fill(iso(0))
    drawer.get_by_test_id("form-result").locator(".ProseMirror").fill("主项已完成结果")
    drawer.get_by_test_id("form-save-btn").click()

    bar = drawer.get_by_test_id("form-dep-confirm")
    bar.wait_for(timeout=8000)
    expect(bar).to_contain_text(f"task:{pre['id']}")
    assert api.detail("task", main["id"])["status"] == "doing"

    drawer.get_by_test_id("form-ack-deps").click()
    expect(drawer).to_have_count(0, timeout=8000)
    done = api.detail("task", main["id"])
    assert done["status"] == "done" and done["result"] == "主项已完成结果"


def test_d_delete_name_confirmation(live_page, api, server) -> None:
    mod = api.create_module("删除确认模块")
    stg = api.create_stage(mod["id"], "删除阶段")
    name = f"待删除确认工作项{uuid.uuid4().hex[:5]}"
    t = api.create_task(mod["id"], stg["id"], name)

    base = server["base_url"]
    live_page.goto(f"{base}/board?rec=task:{t['id']}")
    drawer = live_page.locator(f'[data-endpoint="task:{t["id"]}"]')
    drawer.get_by_test_id("drawer-delete-btn").wait_for()
    drawer.get_by_test_id("drawer-delete-btn").click()

    dlg = live_page.get_by_test_id("delete-preview-dialog")
    dlg.wait_for()
    confirm_btn = live_page.get_by_test_id("delete-confirm-btn")
    expect(confirm_btn).to_be_disabled()
    input_loc = dlg.locator("input").first
    input_loc.fill(name[:4])
    expect(confirm_btn).to_be_disabled()
    input_loc.fill(name + "X")
    expect(confirm_btn).to_be_disabled()
    input_loc.fill(name)
    expect(confirm_btn).to_be_enabled()
    confirm_btn.click()

    live_page.locator(".record-drawer").wait_for(state="detached", timeout=8000)
    resp = api.client.get(f"/api/v2/records/task/{t['id']}")
    assert resp.status_code == 404


def test_e_kanban_drag_to_doing_and_done_completion(live_page, api, server) -> None:
    mod = api.create_module("看板拖拽模块")
    stg = api.create_stage(mod["id"], "看板阶段")
    ta = api.create_task(mod["id"], stg["id"], "看板拖拽Alpha项")
    tb = api.create_task(mod["id"], stg["id"], "看板拖拽Beta项")

    base = server["base_url"]
    live_page.goto(f"{base}/board?group=status")
    card_a = live_page.locator(f'[data-card-key="task:{ta["id"]}"]').first
    card_a.wait_for(timeout=10000)
    live_page.locator('[data-drop-key="doing"]').first.wait_for()

    card_a.drag_to(live_page.locator('[data-drop-key="doing"]').first)
    live_page.locator(f'[data-testid="kanban-col-doing"] [data-card-key="task:{ta["id"]}"]').wait_for(timeout=5000)
    live_page.wait_for_function(
        "(id) => fetch('/api/v2/records/task/' + id, {headers: {'X-Requested-With': 'XMLHttpRequest'}}).then(r => r.json()).then(b => b.data.status === 'doing')",
        arg=ta["id"],
    )

    card_b = live_page.locator(f'[data-card-key="task:{tb["id"]}"]').first
    card_b.drag_to(live_page.locator('[data-drop-key="done"]').first)
    live_page.get_by_test_id("completion-submit").wait_for()
    # DB must not be changed before confirming completion dialog
    assert api.detail("task", tb["id"])["status"] == "todo"
    live_page.get_by_test_id("completion-result").locator(".ProseMirror").fill("拖拽完成结果说明")
    live_page.get_by_test_id("completion-submit").click()
    live_page.get_by_test_id("completion-submit").wait_for(state="hidden", timeout=8000)
    live_page.wait_for_function(
        "(id) => fetch('/api/v2/records/task/' + id, {headers: {'X-Requested-With': 'XMLHttpRequest'}}).then(r => r.json()).then(b => b.data.status === 'done')",
        arg=tb["id"],
    )
    assert api.detail("task", tb["id"])["result"] == "拖拽完成结果说明"


def test_e2_kanban_three_columns_risk_choices_and_rich_completion(live_page, api, server) -> None:
    mod = api.create_module("三列看板验收模块")
    stg = api.create_stage(mod["id"], "三列看板阶段")
    t_escape = api.create_task(mod["id"], stg["id"], "三列取消完成工作项", status="todo")
    pre = api.create_task(mod["id"], stg["id"], "三列看板前置任务", status="todo")
    main = api.create_task(mod["id"], stg["id"], "三列看板依赖主任务", status="doing")
    api.link(f"task:{main['id']}", f"task:{pre['id']}", "depends")
    r_open = api.create_record("risk", {
        "title": "三列待办风险", "desc": "风险描述A", "status": "open", "owner": "王工", "module_id": mod["id"],
        "due_date": iso(0),
    })
    r_doing = api.create_record("risk", {
        "title": "三列进行风险", "desc": "风险描述B", "status": "doing", "owner": "李工", "module_id": mod["id"],
        "due_date": iso(1),
    })
    r_done = api.create_record("risk", {
        "title": "三列已解决风险", "desc": "风险描述C", "status": "resolved", "owner": "赵工",
        "resolved_at": iso(-1), "note": "既有解决说明", "module_id": mod["id"], "due_date": iso(-1),
    })
    a_open = api.create_record("agenda", {
        "title": "三列待办事项", "agenda_type": "communicate", "status": "open", "owner": "陈工", "module_id": mod["id"],
        "due_date": iso(2),
    })

    base = server["base_url"]
    live_page.goto(f"{base}/board?group=status")
    r_open_card = live_page.locator(f'[data-card-key="risk:{r_open["id"]}"]').first
    r_doing_card = live_page.locator(f'[data-card-key="risk:{r_doing["id"]}"]').first
    r_done_card = live_page.locator(f'[data-card-key="risk:{r_done["id"]}"]').first
    a_open_card = live_page.locator(f'[data-card-key="agenda:{a_open["id"]}"]').first
    live_page.locator(f'[data-card-key="task:{t_escape["id"]}"]').first.wait_for(timeout=10000)

    headers = live_page.locator(".kanban-column .col-title")
    expect(headers).to_have_text(["待办", "进行中", "已完成"])
    assert live_page.locator(".kanban-column").count() == 3
    expect(live_page.get_by_text("紧凑", exact=True)).to_have_count(0)
    expect(live_page.locator(".is-compact")).to_have_count(0)

    live_page.locator('button.kind-chip[data-tab="risk"]').click()
    r_open_card.wait_for(timeout=10000)
    r_doing_card.wait_for(timeout=10000)
    r_done_card.wait_for(timeout=10000)
    live_page.locator(f'[data-testid="kanban-col-todo"] [data-card-key="risk:{r_open["id"]}"]').wait_for()
    live_page.locator(f'[data-testid="kanban-col-doing"] [data-card-key="risk:{r_doing["id"]}"]').wait_for()
    live_page.locator(f'[data-testid="kanban-col-done"] [data-card-key="risk:{r_done["id"]}"]').wait_for()
    live_page.locator(f'[data-testid="kanban-col-done"] [data-card-key="risk:{r_done["id"]}"]').wait_for()
    expect(live_page.locator(f'[data-card-key="risk:{r_done["id"]}"] .status-glyph')).to_have_attribute("aria-label", "已完成")
    expect(live_page.locator(f'[data-card-key="risk:{r_doing["id"]}"] .status-glyph')).to_have_attribute("aria-label", "进行中")
    expect(r_open_card.locator(".status-glyph")).to_have_attribute("aria-label", "待办")

    expect(live_page.locator("button.group-btn")).to_have_text(["状态", "模块"])
    live_page.locator('button.group-btn[data-group="module"]').click()
    live_page.locator(f'[data-testid="kanban-col-{mod["id"]}"]').wait_for(timeout=8000)
    live_page.locator(f'[data-testid="kanban-col-{mod["id"]}"] [data-card-key="risk:{r_open["id"]}"]').wait_for(timeout=8000)
    live_page.locator('button.group-btn[data-group="status"]').click()
    live_page.locator(f'[data-testid="kanban-col-todo"] [data-card-key="risk:{r_open["id"]}"]').wait_for(timeout=8000)

    contrast_js = """(key) => {
      const lum = (rgb) => {
        const scale = rgb.startsWith('color(srgb') ? 1 : 255;
        const vals = rgb.match(/[0-9.]+/g).slice(0, 3).map(Number).map((v) => {
          const c = v / scale;
          return c <= 0.03928 ? c / 12.92 : Math.pow((c + 0.055) / 1.055, 2.4);
        });
        return 0.2126 * vals[0] + 0.7152 * vals[1] + 0.0722 * vals[2];
      };
      const ratio = (fg, bg) => {
        const a = lum(fg), b = lum(bg);
        return (Math.max(a, b) + 0.05) / (Math.min(a, b) + 0.05);
      };
      const out = [];
      const card = document.querySelector(`[data-card-key="${key}"]`);
      const bg = getComputedStyle(card).backgroundColor;
      out.push(ratio(getComputedStyle(card.querySelector('.card-title')).color, bg));
      out.push(ratio(getComputedStyle(card.querySelector('.kind-badge')).color, getComputedStyle(card.querySelector('.kind-badge')).backgroundColor));
      out.push(ratio(getComputedStyle(card.querySelector('.card-meta')).color, bg));
      return out;
    }"""
    assert min(live_page.evaluate(contrast_js, f"risk:{r_open['id']}")) >= 4.5

    live_page.locator('button.kind-chip[data-tab="communicate"]').click()
    a_open_card.wait_for(timeout=10000)
    assert min(live_page.evaluate(contrast_js, f"agenda:{a_open['id']}")) >= 4.5

    live_page.locator('button.kind-chip[data-tab="task"]').click()
    t_escape_card = live_page.locator(f'[data-card-key="task:{t_escape["id"]}"]').first
    t_escape_card.wait_for(timeout=10000)
    assert min(live_page.evaluate(contrast_js, f"task:{t_escape['id']}")) >= 4.5

    live_page.locator('button.kind-chip[data-tab="risk"]').click()
    r_open_card.wait_for(timeout=10000)
    r_open_card.drag_to(live_page.locator('[data-drop-key="doing"]').first)
    live_page.wait_for_function(
        "(id) => fetch('/api/v2/records/risk/' + id, {headers: {'X-Requested-With': 'XMLHttpRequest'}}).then(r => r.json()).then(b => b.data.status === 'doing')",
        arg=r_open["id"],
    )
    expect(live_page.get_by_test_id("completion-submit")).to_have_count(0)

    r_doing_card.drag_to(live_page.locator('[data-drop-key="done"]').first)
    live_page.get_by_test_id("completion-submit").wait_for()
    panel_width = live_page.locator(".ui-dialog-panel").bounding_box()["width"]
    assert abs(panel_width - 720) <= 1, panel_width
    dialog_chrome = live_page.evaluate(
        """() => {
          const panel = document.querySelector('.ui-dialog-panel');
          const header = panel.querySelector('.ui-dialog-header');
          const body = panel.querySelector('.ui-dialog-body');
          const footer = panel.querySelector('.ui-dialog-footer');
          const cs = getComputedStyle(panel);
          return {
            closeLast: header.lastElementChild === header.querySelector('.ui-close-btn'),
            maxHOk: Math.abs(parseFloat(cs.maxHeight) - (window.innerHeight - 48)) <= 1,
            footerOutsideBody: !body.contains(footer),
            footerMinH: getComputedStyle(footer).minHeight,
          };
        }"""
    )
    assert dialog_chrome["closeLast"], dialog_chrome
    assert dialog_chrome["maxHOk"], dialog_chrome
    assert dialog_chrome["footerOutsideBody"] and dialog_chrome["footerMinH"] == "64px", dialog_chrome
    live_page.get_by_test_id("completion-submit").click()
    expect(live_page.locator('[data-testid="completion-risk-mode"]')).to_be_visible()
    assert api.detail("risk", r_doing["id"])["status"] == "doing"
    live_page.get_by_test_id("completion-risk-ignored").click()
    expect(live_page.locator(".ui-field-label", has_text="判定日期")).to_be_visible()
    live_page.locator(".ui-dialog-footer button", has_text="取消").click()
    live_page.get_by_test_id("completion-submit").wait_for(state="hidden")
    assert api.detail("risk", r_doing["id"])["status"] == "doing"
    expect(live_page.locator(f'[data-testid="kanban-col-doing"] [data-card-key="risk:{r_doing["id"]}"]')).to_be_visible()

    live_page.locator(f'[data-card-key="risk:{r_doing["id"]}"]').first.drag_to(live_page.locator('[data-drop-key="done"]').first)
    live_page.get_by_test_id("completion-risk-ignored").click()
    live_page.get_by_test_id("completion-note").locator(".ProseMirror").fill("确认暂缓，忽略原因已归档")
    live_page.get_by_test_id("completion-submit").click()
    live_page.get_by_test_id("completion-submit").wait_for(state="hidden", timeout=8000)
    saved_ignored = api.detail("risk", r_doing["id"])
    assert saved_ignored["status"] == "ignored" and saved_ignored["note"] == "确认暂缓，忽略原因已归档"
    live_page.locator(f'[data-testid="kanban-col-done"] [data-card-key="risk:{r_doing["id"]}"]').wait_for()

    live_page.locator(f'[data-card-key="risk:{r_open["id"]}"]').first.drag_to(live_page.locator('[data-drop-key="done"]').first)
    live_page.get_by_test_id("completion-risk-resolved").click()
    live_page.get_by_test_id("completion-note").locator(".ProseMirror").fill("已通过合同条款消除风险")
    live_page.get_by_test_id("completion-submit").click()
    live_page.get_by_test_id("completion-submit").wait_for(state="hidden", timeout=8000)
    saved_resolved = api.detail("risk", r_open["id"])
    assert saved_resolved["status"] == "resolved" and saved_resolved["note"] == "已通过合同条款消除风险"

    live_page.locator('button.kind-chip[data-tab="communicate"]').click()
    live_page.locator(f'[data-card-key="agenda:{a_open["id"]}"]').first.wait_for(timeout=10000)
    live_page.locator(f'[data-card-key="agenda:{a_open["id"]}"]').first.drag_to(live_page.locator('[data-drop-key="done"]').first)
    live_page.get_by_test_id("completion-conclusion").locator(".ProseMirror").wait_for()
    live_page.get_by_test_id("completion-conclusion").locator(".ProseMirror").fill("已与各方确认里程碑口径")
    live_page.get_by_test_id("completion-submit").click()
    live_page.get_by_test_id("completion-submit").wait_for(state="hidden", timeout=8000)
    saved_agenda = api.detail("agenda", a_open["id"])
    assert saved_agenda["status"] == "done" and saved_agenda["conclusion"] == "已与各方确认里程碑口径"

    live_page.locator('button.kind-chip[data-tab="task"]').click()
    live_page.locator(f'[data-card-key="task:{t_escape["id"]}"]').first.wait_for(timeout=10000)
    live_page.locator(f'[data-card-key="task:{t_escape["id"]}"]').first.drag_to(live_page.locator('[data-drop-key="done"]').first)
    live_page.get_by_test_id("completion-result").locator(".ProseMirror").fill("先写草稿但不保存")
    live_page.set_viewport_size({"width": 390, "height": 844})
    box = live_page.locator(".ui-dialog-panel").bounding_box()
    assert box["x"] >= 0 and box["x"] + box["width"] <= 390.5, box
    assert live_page.evaluate("() => document.documentElement.scrollWidth <= 390")
    live_page.keyboard.press("Escape")
    live_page.get_by_test_id("completion-submit").wait_for(state="hidden")
    assert api.detail("task", t_escape["id"])["status"] == "todo"
    live_page.set_viewport_size({"width": 1440, "height": 900})

    live_page.locator(f'[data-card-key="task:{main["id"]}"]').first.drag_to(live_page.locator('[data-drop-key="done"]').first)
    live_page.get_by_test_id("completion-result").locator(".ProseMirror").fill("主任务已完成并等待依赖确认")
    live_page.get_by_test_id("completion-submit").click()
    live_page.get_by_test_id("unfinished-dep-list").wait_for()
    expect(live_page.get_by_test_id("unfinished-dep-list")).to_contain_text(f"task:{pre['id']}")
    assert api.detail("task", main["id"])["status"] == "doing"
    live_page.get_by_test_id("completion-ack-deps").click()
    live_page.get_by_test_id("completion-body").wait_for(state="hidden", timeout=8000)
    assert api.detail("task", main["id"])["status"] == "done"


def test_g_gantt_scale_drag_confirm_and_alignment(live_page, api, server) -> None:
    mod = api.create_module("甘特验收模块")
    stg = api.create_stage(mod["id"], "甘特开发阶段")
    ps, due = iso(2), iso(6)
    t = api.create_task(mod["id"], stg["id"], "甘特改期任务条", plan_start=ps, due_date=due)

    gantt_reqs: list[str] = []
    live_page.on("request", lambda r: gantt_reqs.append(r.url) if "/api/v2/gantt" in r.url else None)

    base = server["base_url"]
    live_page.goto(f"{base}/gantt")
    live_page.get_by_test_id("gantt-module-filter").wait_for()
    live_page.get_by_test_id("gantt-module-filter").select_option(str(mod["id"]))
    live_page.wait_for_function("() => document.querySelector('[data-testid=\"gantt-view\"]').dataset.loading === 'false'")
    live_page.get_by_test_id("gantt-expand-all").click()
    bar = live_page.locator(f'[data-bar-key="task:{t["id"]}"]')
    bar.wait_for()

    reqs_before_zoom = len(gantt_reqs)
    w_day = bar.bounding_box()["width"]
    live_page.locator('[data-scale="week"]').click()
    w_week = bar.bounding_box()["width"]
    live_page.locator('[data-scale="month"]').click()
    w_month = bar.bounding_box()["width"]
    assert w_day > w_week > w_month, (w_day, w_week, w_month)
    assert len(gantt_reqs) == reqs_before_zoom, f"缩放切换不应重新拉取甘特接口: {len(gantt_reqs)}"
    live_page.locator('[data-scale="day"]').click()

    # Alignment check after vertical scroll
    live_page.get_by_test_id("gantt-scroll").evaluate("el => { el.scrollTop = 20; }")
    diffs = live_page.evaluate(
        """() => Array.from(document.querySelectorAll('.gantt-row')).map(r => {
            const tree = r.querySelector('.gantt-tree-cell').getBoundingClientRect();
            const lane = r.querySelector('.gantt-lane').getBoundingClientRect();
            return Math.abs(tree.top - lane.top);
        })"""
    )
    assert diffs and max(diffs) < 2, f"左右行未对齐: {diffs}"

    # Drag reschedule -> cancel keeps DB unchanged
    box = bar.bounding_box()
    cx, cy = box["x"] + min(10, box["width"] / 2), box["y"] + box["height"] / 2
    live_page.mouse.move(cx, cy)
    live_page.mouse.down()
    live_page.mouse.move(cx + 72, cy, steps=8)
    live_page.mouse.up()
    live_page.get_by_test_id("gantt-confirm-bar").wait_for()
    before_db = api.detail("task", t["id"])
    assert before_db["plan_start"] == ps and before_db["due_date"] == due
    live_page.get_by_test_id("gantt-cancel-btn").click()
    live_page.get_by_test_id("gantt-confirm-bar").wait_for(state="hidden")
    assert api.detail("task", t["id"])["due_date"] == due

    # Drag again -> confirm writes PATCH
    box = bar.bounding_box()
    cx, cy = box["x"] + min(10, box["width"] / 2), box["y"] + box["height"] / 2
    live_page.mouse.move(cx, cy)
    live_page.mouse.down()
    live_page.mouse.move(cx + 72, cy, steps=8)
    live_page.mouse.up()
    live_page.get_by_test_id("gantt-confirm-bar").wait_for()
    live_page.get_by_test_id("gantt-confirm-btn").click()
    live_page.get_by_test_id("gantt-confirm-bar").wait_for(state="hidden", timeout=8000)
    after_db = api.detail("task", t["id"])
    assert after_db["plan_start"] == iso(4) and after_db["due_date"] == iso(8), after_db


def test_create_dialog_and_risk_form(live_page, api, server) -> None:
    mod = api.create_module("新建与风险表单模块")
    stg = api.create_stage(mod["id"], "新建阶段")
    base = server["base_url"]

    live_page.goto(f"{base}/board?create=task")
    live_page.get_by_test_id("v1-workspace").wait_for(state="visible", timeout=10000)
    live_page.locator("#tk-title").wait_for(timeout=10000)
    title = f"V1抽屉新建工作项{uuid.uuid4().hex[:4]}"
    live_page.locator("#tk-title").fill(title)
    live_page.locator("#tk-module").select_option(str(mod["id"]))
    live_page.locator("#tk-stage").select_option(str(stg["id"]))
    live_page.locator("#tk-owner").fill("赵七")
    live_page.locator("#tk-due").fill(iso(6))
    live_page.locator("#tk-detail").fill("新建详情内容")
    live_page.locator("#tk-save").click()
    live_page.get_by_test_id("v1-workspace").wait_for(state="hidden", timeout=10000)
    live_page.locator(".kanban-card", has_text=title).first.wait_for(timeout=10000)
    items = api.get(f"/api/v2/records?kind=task&q={urllib.parse.quote(title)}")["data"]["items"]
    tid = next(i["id"] for i in items if i["title"] == title)
    detail = api.detail("task", tid)
    assert detail["title"] == title and detail["module_id"] == mod["id"]

    risk = api.create_record("risk", {"title": "风险编辑样本", "desc": "原始风险描述", "status": "open", "owner": "孙八", "due": iso(5), "due_date": iso(5), "module_id": mod["id"]})
    live_page.goto(f"{base}/board?rec=risk:{risk['id']}")
    drawer = live_page.locator(f'[data-endpoint="risk:{risk["id"]}"]')
    drawer.get_by_test_id("drawer-edit-btn").wait_for()
    drawer.get_by_test_id("drawer-edit-btn").click()
    drawer.get_by_test_id("form-risk-desc").locator(".ProseMirror").fill("更新后的风险描述")
    drawer.get_by_test_id("form-status").select_option("resolved")
    drawer.get_by_test_id("form-save-btn").click()
    expect(drawer).to_have_count(0, timeout=8000)
    r_after = api.detail("risk", risk["id"])
    assert r_after["desc"] == "更新后的风险描述" and r_after["status"] == "resolved"


def test_kanban_menu_badges_white_cards_equal_height_and_compact_topbar(live_page, api, server) -> None:
    mod = api.create_module("看板视觉验收模块")
    stg = api.create_stage(mod["id"], "看板视觉阶段")
    t_main = api.create_task(mod["id"], stg["id"], "看板白底工作项")
    for i in range(6):
        api.create_task(mod["id"], stg["id"], f"看板高度撑开项{i}")
    r = api.create_record("risk", {"title": "看板风险徽标样本", "desc": "风险描述", "module_id": mod["id"], "due": iso(4), "due_date": iso(4)})
    a = api.create_record("agenda", {
        "title": "看板事项徽标样本", "agenda_type": "decide", "status": "open", "module_id": mod["id"], "due_date": iso(4),
    })

    base = server["base_url"]
    live_page.set_viewport_size({"width": 1440, "height": 900})
    live_page.goto(f"{base}/board?group=status")
    for tab_key, key, badge in (
        ("task", f"task:{t_main['id']}", "工作"),
        ("risk", f"risk:{r['id']}", "风险项"),
        ("decide", f"agenda:{a['id']}", "决策"),
    ):
        live_page.locator(f'button.kind-chip[data-tab="{tab_key}"]').click()
        card = live_page.locator(f'[data-card-key="{key}"]').first
        card.wait_for(timeout=10000)
        expect(card.locator(".kind-badge")).to_have_text(badge)
        item = live_page.evaluate(
            """(key) => {
              const probe = document.createElement('div');
              probe.style.backgroundColor = 'var(--surface)';
              probe.style.borderColor = 'var(--line)';
              document.body.appendChild(probe);
              const expectedBg = getComputedStyle(probe).backgroundColor;
              const expectedBorder = getComputedStyle(probe).borderTopColor;
              probe.remove();
              const cs = getComputedStyle(document.querySelector(`[data-card-key="${key}"]`));
              return { bg: cs.backgroundColor, border: cs.borderTopColor, expectedBg, expectedBorder };
            }""",
            key,
        )
        assert item["bg"] == item["expectedBg"], item
        assert item["border"] == item["expectedBorder"], item
    live_page.locator('button.kind-chip[data-tab="task"]').click()
    live_page.locator(f'[data-card-key="task:{t_main["id"]}"]').first.wait_for(timeout=10000)

    expect(live_page.locator(".board-standalone-bar")).to_have_count(0)
    back_box = live_page.locator(".kanban-title-row .board-back").bounding_box()
    title_box = live_page.locator(".kanban-topbar .view-title").bounding_box()
    assert abs(back_box["y"] - title_box["y"]) < 10, (back_box, title_box)
    topbar_h = live_page.locator(".kanban-topbar").bounding_box()["height"]
    assert topbar_h < 90, f"顶部工具条过高: {topbar_h}"

    btn = live_page.get_by_test_id("kanban-new-btn")
    menu = live_page.get_by_test_id("kanban-create-menu-list")
    btn.hover()
    menu.wait_for(state="visible")
    expect(menu.locator('[role="menuitem"]')).to_have_text(["新建工作", "新建风险项", "新建事项"])
    mbox = menu.bounding_box()
    assert mbox["y"] >= 0 and mbox["x"] + mbox["width"] <= 1440, mbox

    live_page.mouse.move(4, 300)
    menu.wait_for(state="hidden", timeout=3000)

    btn.click()
    menu.wait_for(state="visible")
    live_page.locator("h1.view-title").click()
    menu.wait_for(state="hidden", timeout=3000)

    btn.focus()
    live_page.keyboard.press("Enter")
    menu.wait_for(state="visible")
    live_page.keyboard.press("Escape")
    menu.wait_for(state="hidden")
    expect(btn).to_be_focused()

    live_page.keyboard.press("ArrowDown")
    menu.wait_for(state="visible")
    expect(live_page.get_by_test_id("kanban-create-task")).to_be_focused()
    live_page.keyboard.press("Escape")
    menu.wait_for(state="hidden")
    expect(btn).to_be_focused()

    live_page.set_viewport_size({"width": 1440, "height": 520})
    live_page.wait_for_timeout(200)
    heights = live_page.eval_on_selector_all(".kanban-column", "els => els.map(e => e.getBoundingClientRect().height)")
    assert len(heights) == 3 and max(heights) - min(heights) <= 2, heights
    drop_info = live_page.eval_on_selector_all(
        ".kanban-drop-zone",
        "els => els.map(e => ({ oy: getComputedStyle(e).overflowY, sh: e.scrollHeight, ch: e.clientHeight }))",
    )
    assert all(d["oy"] == "visible" and d["sh"] <= d["ch"] + 1 for d in drop_info), drop_info
    assert live_page.evaluate("() => document.documentElement.scrollHeight > window.innerHeight")
    assert live_page.evaluate("() => document.documentElement.scrollWidth <= 1440")

    live_page.set_viewport_size({"width": 390, "height": 844})
    live_page.wait_for_timeout(200)
    assert live_page.evaluate("() => document.documentElement.scrollWidth <= 390")
    board_scrollable = live_page.locator(".kanban-board-scroll").evaluate("el => el.scrollWidth > el.clientWidth")
    assert not board_scrollable
    assert live_page.locator(".kanban-board-scroll").evaluate("el => getComputedStyle(el).flexDirection") == "column"
    btn.scroll_into_view_if_needed()
    btn.click()
    menu.wait_for(state="visible")
    mbox_mobile = menu.bounding_box()
    assert mbox_mobile["x"] >= 0 and mbox_mobile["x"] + mbox_mobile["width"] <= 390.5, mbox_mobile
    live_page.keyboard.press("Escape")
    menu.wait_for(state="hidden")
    assert live_page.evaluate("() => document.documentElement.scrollWidth <= 390")


def test_kanban_notebook_type_tabs_and_right_aligned_filters(live_page, api, server) -> None:
    mod = api.create_module("看板五标签模块")
    stg = api.create_stage(mod["id"], "看板五标签阶段")
    t = api.create_task(mod["id"], stg["id"], "五标签工作样本", due_date=iso(2))
    r = api.create_record("risk", {
        "title": "五标签风险样本", "desc": "风险描述", "module_id": mod["id"], "due_date": iso(2),
    })
    agendas = {}
    for atype, title in (("report", "五标签汇报样本"), ("communicate", "五标签沟通样本"), ("decide", "五标签决策样本")):
        agendas[atype] = api.create_record("agenda", {
            "title": title, "agenda_type": atype, "status": "open", "module_id": mod["id"], "due_date": iso(2),
        })

    base = server["base_url"]
    live_page.set_viewport_size({"width": 1440, "height": 900})
    live_page.goto(f"{base}/board?group=status&module_id={mod['id']}")

    tablist = live_page.locator('.kanban-filters [role="tablist"]')
    expect(tablist.get_by_role("tab")).to_have_text(["工作", "风险", "汇报", "沟通", "决策"])
    expect(tablist.get_by_role("tab", selected=True)).to_have_text("工作")
    t_card = live_page.locator(f'[data-card-key="task:{t["id"]}"]').first
    t_card.wait_for(timeout=10000)
    expect(t_card.locator(".kind-badge")).to_have_text("工作")

    style = live_page.locator('[data-tab="task"]').evaluate(
        """el => {
          const cs = getComputedStyle(el);
          const left = getComputedStyle(el.parentElement.querySelector('.tab-left'));
          const right = getComputedStyle(el.parentElement.querySelector('.tab-right'));
          return { tl: cs.borderTopLeftRadius, bl: cs.borderBottomLeftRadius,
                   left: left.borderBottomRightRadius, right: right.borderBottomLeftRadius,
                   strip: getComputedStyle(el.closest('.kanban-filters'), '::before').backgroundColor,
                   panels: [left.backgroundColor, right.backgroundColor],
                   paper: getComputedStyle(el.parentElement).backgroundColor,
                   board: getComputedStyle(el.closest('.kanban-view')).backgroundColor,
                   transitions: [left.transitionProperty, right.transitionProperty] };
        }"""
    )
    assert style["tl"] != "0px" and style["bl"] == "0px", style
    assert style["left"] == style["right"] == style["tl"], style
    assert style["panels"] == [style["strip"], style["strip"]], style
    assert style["paper"] == style["board"] != style["strip"], style
    assert style["transitions"] == ["width", "width"], style
    gutter = live_page.evaluate("() => getComputedStyle(document.documentElement).scrollbarGutter")
    assert "stable" in gutter, gutter

    col_geom_before = live_page.eval_on_selector_all(
        ".kanban-column", "els => els.map(e => [e.getBoundingClientRect().x, e.getBoundingClientRect().width])"
    )

    align = live_page.evaluate(
        """() => {
          const r = (sel) => document.querySelector(sel).getBoundingClientRect().toJSON();
          return { filters: r('.kanban-filters'), tabs: r('.kind-toggles'), search: r('.board-search'), create: r('.create-menu') };
        }"""
    )
    assert abs(align["tabs"]["left"] - align["filters"]["left"]) <= 1, align
    assert abs(align["create"]["right"] - align["filters"]["right"]) <= 1, align
    assert align["search"]["left"] - align["tabs"]["right"] > 40, align

    tab_positions = "els => els.map(el => el.getBoundingClientRect().left)"
    initial_positions = tablist.get_by_role("tab").evaluate_all(tab_positions)
    cases = [
        ("risk", "risk", None, f'risk:{r["id"]}'),
        ("report", "agenda", "report", f'agenda:{agendas["report"]["id"]}'),
        ("communicate", "agenda", "communicate", f'agenda:{agendas["communicate"]["id"]}'),
        ("decide", "agenda", "decide", f'agenda:{agendas["decide"]["id"]}'),
    ]
    all_keys = [f'task:{t["id"]}', f'risk:{r["id"]}'] + [f'agenda:{a["id"]}' for a in agendas.values()]
    for tab_key, kind, atype, visible_key in cases:
        with live_page.expect_request(
            lambda req: "/api/v2/records?" in req.url
            and f"kind={kind}" in req.url
            and (f"agenda_type={atype}" in req.url if atype else "agenda_type=" not in req.url)
        ):
            live_page.locator(f'button.kind-chip[data-tab="{tab_key}"]').click()
        assert tablist.get_by_role("tab").evaluate_all(tab_positions) == initial_positions
        assert tablist.locator(".tab-left, .tab-right").evaluate_all(
            "els => els.map(el => getComputedStyle(el).transitionDuration)"
        ) == ["0.42s", "0.24s"]
        live_page.locator(f'[data-card-key="{visible_key}"]').first.wait_for(timeout=10000)
        expect(live_page.locator(f'[data-card-key="{visible_key}"] .kind-badge')).to_have_text(
            {"risk": "风险项", "report": "汇报", "communicate": "沟通", "decide": "决策"}[tab_key]
        )
        for key in all_keys:
            if key != visible_key:
                expect(live_page.locator(f'[data-card-key="{key}"]')).to_have_count(0)
        col_geom_now = live_page.eval_on_selector_all(
            ".kanban-column", "els => els.map(e => [e.getBoundingClientRect().x, e.getBoundingClientRect().width])"
        )
        assert all(abs(a - b) <= 1 for p, q in zip(col_geom_before, col_geom_now) for a, b in zip(p, q)), (col_geom_before, col_geom_now)

    live_page.set_viewport_size({"width": 390, "height": 844})
    live_page.wait_for_timeout(200)
    expect(live_page.locator('[data-tab="decide"]')).to_be_visible()
    expect(live_page.get_by_test_id("kanban-new-btn")).to_be_visible()
    assert live_page.evaluate("() => document.documentElement.scrollWidth <= 390")


def test_kanban_group_column_width_and_scroll_rules(live_page, isolated_server) -> None:
    server = isolated_server
    api = RealApi(server["base_url"])
    seed_module = api.create_module("列宽状态卡片模块")
    seed_stage = api.create_stage(seed_module["id"], "列宽测量阶段")
    api.create_task(seed_module["id"], seed_stage["id"], "列宽测量卡片")
    for i in range(4):
        api.create_module(f"模块列宽测量{i + 1}")

    def metrics():
        board = live_page.locator(".kanban-board-scroll")
        card = live_page.locator(".kanban-card").first
        header = live_page.locator(".kanban-col-header").first
        fixed = live_page.get_by_test_id("kanban-horizontal-scrollbar")
        fixed_metrics = fixed.evaluate(
            """el => {
              const track = el.querySelector('.kanban-horizontal-scrollbar-track');
              return {
                visible: true,
                position: getComputedStyle(el).position,
                bottom: el.getBoundingClientRect().bottom,
                viewport: window.innerHeight,
                trackHeight: track.getBoundingClientRect().height,
                thumbHeight: track.querySelector('.kanban-horizontal-scrollbar-thumb').getBoundingClientRect().height,
                thumbMinHeight: getComputedStyle(track.querySelector('.kanban-horizontal-scrollbar-thumb')).minHeight,
                thumbBorderWidth: getComputedStyle(track.querySelector('.kanban-horizontal-scrollbar-thumb')).borderTopWidth,
              };
            }"""
        ) if fixed.count() else {"visible": False}
        return {
            "cardWidth": card.evaluate("el => el.getBoundingClientRect().width"),
            **board.evaluate(
                """el => {
                  const columns = Array.from(document.querySelectorAll('.kanban-column'));
                  const heights = columns.map(c => c.getBoundingClientRect().height);
                  const bottoms = columns.map(c => c.getBoundingClientRect().bottom);
                  return {
                    scrollable: el.scrollWidth > el.clientWidth + 1,
                    direction: getComputedStyle(el).flexDirection,
                    pageScrollable: document.documentElement.scrollWidth > window.innerWidth,
                    availableHeight: window.innerHeight - el.getBoundingClientRect().top - 32,
                    minColumnHeight: Math.min(...heights),
                    maxColumnHeight: Math.max(...heights),
                    maxColumnBottom: Math.max(...bottoms),
                    verticalPageScrollable: document.documentElement.scrollHeight > window.innerHeight + 1,
                  };
                }"""
            ),
            "headerOffset": header.evaluate(
                "el => el.getBoundingClientRect().top - el.closest('.kanban-column').getBoundingClientRect().top"
            ),
            **fixed_metrics,
        }

    live_page.set_viewport_size({"width": 1440, "height": 900})
    live_page.goto(server["base_url"] + "/board?group=status")
    live_page.locator(".kanban-card").first.wait_for()
    live_page.locator(".kanban-col-header").first.wait_for()
    live_page.wait_for_function("() => document.querySelector('.kanban-card')?.getBoundingClientRect().width > 0")
    status_desktop = metrics()
    assert not status_desktop["scrollable"] and not status_desktop["pageScrollable"], status_desktop
    assert not status_desktop["visible"], status_desktop

    live_page.set_viewport_size({"width": 390, "height": 844})
    live_page.wait_for_timeout(150)
    status_mobile = metrics()
    assert status_mobile["direction"] == "column", status_mobile
    assert not status_mobile["scrollable"] and not status_mobile["pageScrollable"], status_mobile

    live_page.set_viewport_size({"width": 1440, "height": 900})
    live_page.goto(server["base_url"] + "/board?group=module")
    live_page.locator(".kanban-card").first.wait_for()
    live_page.locator(".kanban-col-header").first.wait_for()
    live_page.wait_for_function("() => document.querySelector('.kanban-card')?.getBoundingClientRect().width > 0")
    expect(live_page.locator(".kanban-column")).to_have_count(5)
    module_desktop = metrics()
    assert abs(module_desktop["cardWidth"] - status_desktop["cardWidth"] * 0.6) <= 2, (status_desktop, module_desktop)
    assert module_desktop["scrollable"] and not module_desktop["pageScrollable"], module_desktop
    assert abs(module_desktop["headerOffset"]) <= 1, module_desktop
    assert module_desktop["visible"] and module_desktop["position"] == "fixed", module_desktop
    assert abs(module_desktop["bottom"] - module_desktop["viewport"]) <= 1, module_desktop
    assert module_desktop["trackHeight"] == 8, module_desktop
    assert module_desktop["thumbHeight"] == 8, module_desktop
    assert module_desktop["thumbMinHeight"] == "8px", module_desktop
    assert module_desktop["thumbBorderWidth"] == "0px", module_desktop
    for value in (module_desktop["minColumnHeight"], module_desktop["maxColumnHeight"]):
        assert abs(value - module_desktop["availableHeight"]) <= 2, module_desktop
    assert abs(module_desktop["maxColumnBottom"] - (module_desktop["viewport"] - 32)) <= 2, module_desktop
    assert not module_desktop["verticalPageScrollable"], module_desktop

    thumb = live_page.get_by_role("scrollbar", name="横向浏览模块")
    board = live_page.locator(".kanban-board-scroll")
    thumb_box = thumb.bounding_box()
    start_x = thumb_box["x"] + thumb_box["width"] / 2
    center_y = thumb_box["y"] + thumb_box["height"] / 2
    live_page.mouse.move(start_x, center_y)
    live_page.mouse.down()
    live_page.mouse.move(start_x + 80, center_y, steps=6)
    live_page.mouse.up()
    live_page.wait_for_timeout(150)
    sync_state = {
        "thumb": float(thumb.get_attribute("aria-valuenow") or "0"),
        "board": board.evaluate("el => el.scrollLeft"),
    }
    assert sync_state["thumb"] > 0 and abs(sync_state["thumb"] - sync_state["board"]) <= 1, sync_state
    board.evaluate("el => { el.scrollLeft = 0; el.dispatchEvent(new Event('scroll')); }")
    live_page.wait_for_timeout(150)
    reverse_state = {
        "thumb": float(thumb.get_attribute("aria-valuenow") or "0"),
        "board": board.evaluate("el => el.scrollLeft"),
    }
    assert abs(reverse_state["thumb"] - reverse_state["board"]) <= 1, reverse_state
    assert reverse_state["thumb"] < sync_state["thumb"], (sync_state, reverse_state)

    first_column = live_page.locator(".kanban-column").first
    first_card = first_column.locator(".kanban-card").first
    column_box = first_column.bounding_box()
    card_box = first_card.bounding_box()
    blank_x = column_box["x"] + column_box["width"] / 2
    blank_y = card_box["y"] + card_box["height"] + 8
    blank_target = live_page.evaluate(
        """([x, y]) => {
          const el = document.elementFromPoint(x, y);
          return { tag: el?.tagName, classes: el?.className, card: !!el?.closest('.kanban-card'), column: !!el?.closest('.kanban-column') };
        }""",
        [blank_x, blank_y],
    )
    assert blank_target["column"] and not blank_target["card"], blank_target
    live_page.mouse.move(blank_x, blank_y)
    live_page.mouse.down()
    live_page.mouse.move(blank_x - 80, blank_y, steps=6)
    live_page.mouse.up()
    live_page.wait_for_timeout(150)
    blank_pan_left = board.evaluate("el => el.scrollLeft")
    assert blank_pan_left > 0, blank_pan_left
    expect(first_column.locator(".kanban-card").first).to_be_visible()

    live_page.set_viewport_size({"width": 390, "height": 844})
    live_page.wait_for_timeout(150)
    module_mobile = metrics()
    assert abs(module_mobile["cardWidth"] - status_mobile["cardWidth"] * 0.6) <= 2, (status_mobile, module_mobile)
    assert module_mobile["scrollable"] and not module_mobile["pageScrollable"], module_mobile
    assert module_mobile["visible"] and module_mobile["position"] == "fixed", module_mobile
    assert abs(module_mobile["bottom"] - module_mobile["viewport"]) <= 1, module_mobile
    assert module_mobile["trackHeight"] == 8, module_mobile
    assert module_mobile["thumbHeight"] == 8, module_mobile


def test_kanban_due_date_range_defaults_custom_invalid_deeplink_and_mobile(live_page, api, server) -> None:
    mod = api.create_module("看板日期筛选模块")
    stg = api.create_stage(mod["id"], "看板日期筛选阶段")
    monday = TODAY - timedelta(days=TODAY.weekday())
    def_from = monday - timedelta(days=7)
    def_to = monday + timedelta(days=13)

    t_def_start = api.create_task(
        mod["id"], stg["id"], "默认起点工作项",
        due_date=def_from.isoformat(), plan_start=(def_from - timedelta(days=2)).isoformat(),
    )
    r_def_mid = api.create_record("risk", {
        "title": "默认中间风险", "desc": "风险描述", "status": "open", "module_id": mod["id"],
        "due": iso(0), "due_date": iso(0),
    })
    a_def_end = api.create_record("agenda", {
        "title": "默认终点事项", "agenda_type": "communicate", "status": "open",
        "module_id": mod["id"], "due_date": def_to.isoformat(),
    })
    t_before = api.create_task(
        mod["id"], stg["id"], "区间前工作项",
        due_date=(def_from - timedelta(days=1)).isoformat(),
        plan_start=(def_from - timedelta(days=3)).isoformat(),
    )
    r_after = api.create_record("risk", {
        "title": "区间后风险", "desc": "风险描述", "status": "open", "module_id": mod["id"],
        "due": (def_to + timedelta(days=1)).isoformat(), "due_date": (def_to + timedelta(days=1)).isoformat(),
    })
    r_nodate = api.create_record("risk", {
        "title": "无截止日期风险", "desc": "风险描述", "status": "open", "module_id": mod["id"],
    })
    c_start = api.create_task(mod["id"], stg["id"], "自定义起点工作项", due_date=iso(-2))
    c_end = api.create_task(mod["id"], stg["id"], "自定义终点工作项", due_date=iso(4))
    t_after_custom = api.create_task(mod["id"], stg["id"], "自定义区间后工作项", due_date=iso(6))

    base = server["base_url"]
    date_from = live_page.get_by_test_id("kanban-date-from")
    date_to = live_page.get_by_test_id("kanban-date-to")

    live_page.goto(f"{base}/board?group=status&module_id={mod['id']}")
    expect(date_from).to_have_value(def_from.isoformat())
    expect(date_to).to_have_value(def_to.isoformat())
    live_page.locator(f'[data-card-key="task:{t_def_start["id"]}"]').first.wait_for(timeout=10000)
    expect(live_page.locator(f'[data-card-key="task:{t_before["id"]}"]')).to_have_count(0)

    live_page.locator('button.kind-chip[data-tab="risk"]').click()
    live_page.locator(f'[data-card-key="risk:{r_def_mid["id"]}"]').first.wait_for(timeout=10000)
    for item in (r_after, r_nodate):
        expect(live_page.locator(f'[data-card-key="risk:{item["id"]}"]')).to_have_count(0)
    expect(live_page.locator(f'[data-card-key="task:{t_def_start["id"]}"]')).to_have_count(0)

    live_page.locator('button.kind-chip[data-tab="communicate"]').click()
    live_page.locator(f'[data-card-key="agenda:{a_def_end["id"]}"]').first.wait_for(timeout=10000)
    live_page.locator('button.kind-chip[data-tab="task"]').click()
    live_page.locator(f'[data-card-key="task:{t_def_start["id"]}"]').first.wait_for(timeout=10000)
    topbar_h = live_page.locator(".kanban-topbar").bounding_box()["height"]
    assert topbar_h < 90, f"顶部工具条过高: {topbar_h}"

    record_reqs: list[str] = []

    def on_req(req):
        if req.url.split("?")[0].endswith("/api/v2/records"):
            record_reqs.append(req.url)

    live_page.on("request", on_req)
    date_from.fill(iso(-2))
    live_page.wait_for_function("() => new URLSearchParams(location.search).get('date_from')")
    date_to.fill(iso(4))
    live_page.wait_for_function("() => new URLSearchParams(location.search).get('date_to')")
    for item in (c_start, c_end):
        live_page.locator(f'[data-card-key="task:{item["id"]}"]').first.wait_for(timeout=10000)
    expect(live_page.locator(f'[data-card-key="task:{c_start["id"]}"]')).to_have_count(1)
    expect(live_page.locator(f'[data-card-key="task:{c_end["id"]}"]')).to_have_count(1)
    expect(live_page.locator(f'[data-card-key="task:{t_after_custom["id"]}"]')).to_have_count(0)
    expect(live_page.locator(f'[data-card-key="task:{t_before["id"]}"]')).to_have_count(0)
    assert any(f"date_from={iso(-2)}" in u and f"date_to={iso(4)}" in u for u in record_reqs), record_reqs

    live_page.wait_for_function("() => document.querySelector('[data-testid=\"kanban-view\"]').dataset.loading === 'false'")
    live_page.wait_for_timeout(300)
    before_invalid = len(record_reqs)
    invalid_from = iso(10)
    date_from.fill(invalid_from)
    expect(live_page.get_by_test_id("kanban-date-error")).to_be_visible()
    expect(date_from).to_have_value(invalid_from)
    live_page.wait_for_function("(v) => new URLSearchParams(location.search).get('date_from') === v", arg=invalid_from)
    live_page.wait_for_timeout(600)
    assert len(record_reqs) == before_invalid, f"非法区间不应触发记录查询: {record_reqs[before_invalid:]}"
    expect(date_from).to_have_value(invalid_from)
    live_page.remove_listener("request", on_req)

    custom_from, custom_to = iso(-3), iso(5)
    with live_page.expect_response(
        lambda r: "/api/v2/records?" in r.url and f"date_from={custom_from}" in r.url and r.status == 200
    ):
        live_page.goto(
            f"{base}/board?date_from={custom_from}&date_to={custom_to}&group=status&module_id={mod['id']}&view=custom"
        )
    expect(date_from).to_have_value(custom_from)
    expect(date_to).to_have_value(custom_to)
    live_page.wait_for_function("() => document.querySelector('[data-testid=\"kanban-view\"]')?.dataset.loading === 'false'")
    live_page.locator(f'[data-card-key="task:{c_start["id"]}"]').first.wait_for(timeout=10000)
    live_page.locator(f'[data-card-key="task:{c_end["id"]}"]').first.wait_for(timeout=10000)
    expect(live_page.locator(f'[data-card-key="task:{t_after_custom["id"]}"]')).to_have_count(0)
    expect(live_page.locator(f'[data-card-key="task:{t_before["id"]}"]')).to_have_count(0)

    date_to.fill(iso(6))
    live_page.wait_for_function(
        "(v) => new URLSearchParams(location.search).get('date_to') === v",
        arg=iso(6),
    )
    params = urllib.parse.parse_qs(urllib.parse.urlparse(live_page.url).query)
    assert params["view"] == ["custom"] and params["group"] == ["status"] and params["module_id"] == [str(mod["id"])]
    live_page.locator(f'[data-card-key="task:{t_after_custom["id"]}"]').first.wait_for(timeout=10000)

    live_page.goto(f"{base}/board?date_from=&date_to=&group=status&module_id={mod['id']}")
    expect(date_from).to_have_value("")
    expect(date_to).to_have_value("")
    live_page.locator(f'[data-card-key="task:{t_before["id"]}"]').first.wait_for(timeout=10000)
    live_page.locator('button.kind-chip[data-tab="risk"]').click()
    live_page.locator(f'[data-card-key="risk:{r_nodate["id"]}"]').first.wait_for(timeout=10000)

    live_page.set_viewport_size({"width": 390, "height": 844})
    live_page.goto(f"{base}/board?group=status&module_id={mod['id']}")
    live_page.get_by_test_id("kanban-filter-btn").click()
    popover = live_page.locator(".ui-popover-panel")
    popover.wait_for(state="visible")
    expect(popover.get_by_test_id("kanban-date-from")).to_have_value(def_from.isoformat())
    expect(popover.get_by_test_id("kanban-date-to")).to_have_value(def_to.isoformat())
    live_page.locator(f'[data-card-key="task:{t_def_start["id"]}"]').first.wait_for(timeout=10000)
    live_page.wait_for_function("() => document.documentElement.scrollWidth <= 390")
    assert live_page.evaluate("() => document.body.scrollWidth <= 390")
    for loc in (popover.get_by_test_id("kanban-date-from"), popover.get_by_test_id("kanban-date-to")):
        box = loc.bounding_box()
        assert box["x"] >= 0 and box["x"] + box["width"] <= 390.5, box


def test_kanban_create_menu_opens_v1_drawer_for_all_kinds(live_page, api, server) -> None:
    mod = api.create_module("看板三类新建模块")
    stg = api.create_stage(mod["id"], "三类新建阶段")
    base = server["base_url"]
    live_page.set_viewport_size({"width": 1440, "height": 900})
    live_page.goto(f"{base}/board?group=status")
    live_page.locator(".kanban-column").first.wait_for(timeout=10000)

    btn = live_page.get_by_test_id("kanban-new-btn")

    btn.click()
    live_page.get_by_test_id("kanban-create-task").click()
    live_page.get_by_test_id("v1-workspace").wait_for(state="visible")
    t_title = f"菜单新建工作项{uuid.uuid4().hex[:4]}"
    live_page.locator("#tk-title").fill(t_title)
    live_page.locator("#tk-module").select_option(str(mod["id"]))
    live_page.locator("#tk-stage").select_option(str(stg["id"]))
    live_page.locator("#tk-due").fill(iso(5))
    live_page.locator("#tk-owner").fill("周工")
    live_page.locator("#tk-detail").fill("工作项描述正文")
    live_page.locator("#tk-save").click()
    live_page.get_by_test_id("v1-workspace").wait_for(state="hidden", timeout=10000)
    t_card = live_page.locator(".kanban-card", has_text=t_title).first
    t_card.wait_for(timeout=10000)
    expect(t_card.locator(".kind-badge")).to_have_text("工作")
    t_id = int(t_card.get_attribute("data-card-key").split(":")[1])
    t_card.drag_to(live_page.locator('[data-drop-key="doing"]'))
    live_page.locator('[data-testid="kanban-col-doing"] .kanban-card', has_text=t_title).wait_for(timeout=8000)
    assert api.detail("task", t_id)["status"] == "doing"

    live_page.locator('button.kind-chip[data-tab="risk"]').click()
    btn.click()
    live_page.get_by_test_id("kanban-create-risk").click()
    live_page.get_by_test_id("v1-workspace").wait_for(state="visible")
    r_title = f"菜单新建风险{uuid.uuid4().hex[:4]}"
    live_page.locator("#rk-title").fill(r_title)
    live_page.locator("#rk-module").select_option(str(mod["id"]))
    live_page.locator("#rk-due").fill(iso(6))
    live_page.locator("#rk-desc").fill("风险描述正文")
    live_page.locator("#rk-save").click()
    live_page.get_by_test_id("v1-workspace").wait_for(state="hidden", timeout=10000)
    r_card = live_page.locator(".kanban-card", has_text=r_title).first
    r_card.wait_for(timeout=10000)
    expect(r_card.locator(".kind-badge")).to_have_text("风险项")

    live_page.locator('button.kind-chip[data-tab="communicate"]').click()
    btn.click()
    live_page.get_by_test_id("kanban-create-agenda").click()
    live_page.get_by_test_id("v1-workspace").wait_for(state="visible")
    a_title = f"菜单新建事项{uuid.uuid4().hex[:4]}"
    live_page.locator("#ag-title").fill(a_title)
    live_page.locator('[data-seg="ag-type"] [data-val="communicate"]').click()
    live_page.locator("#ag-due").fill(iso(3))
    live_page.locator("#ag-detail").fill("事项描述正文")
    live_page.locator("#ag-save").click()
    live_page.get_by_test_id("v1-workspace").wait_for(state="hidden", timeout=10000)
    a_card = live_page.locator(".kanban-card", has_text=a_title).first
    a_card.wait_for(timeout=10000)
    expect(a_card.locator(".kind-badge")).to_have_text("沟通")

    live_page.goto(f"{base}/board?create=risk")
    live_page.get_by_test_id("v1-workspace").wait_for(state="visible", timeout=10000)
    live_page.locator("#rk-title").wait_for()
    live_page.keyboard.press("Escape")
    live_page.get_by_test_id("v1-workspace").wait_for(state="hidden", timeout=8000)

    btn.click()
    live_page.get_by_test_id("kanban-create-task").click()
    live_page.locator("#tk-title").fill("未保存草稿标题")
    live_page.keyboard.press("Escape")
    live_page.get_by_test_id("board-leave-discard").wait_for(state="visible")
    live_page.get_by_test_id("board-leave-discard").click()
    live_page.get_by_test_id("v1-workspace").wait_for(state="hidden", timeout=8000)


def test_kanban_group_only_status_module_and_legacy_deeplink(live_page, api, server) -> None:
    mod = api.create_module("看板分组回退模块A")
    stg = api.create_stage(mod["id"], "看板分组阶段A")
    mod2 = api.create_module("看板分组回退模块B")
    stg2 = api.create_stage(mod2["id"], "看板分组阶段B")
    t = api.create_task(mod["id"], stg["id"], "分组回退验证任务")

    base = server["base_url"]
    for legacy in ("stage", "owner"):
        live_page.goto(f"{base}/board?group={legacy}")
        live_page.locator(f'[data-card-key="task:{t["id"]}"]').first.wait_for(timeout=10000)
        live_page.wait_for_function("() => new URLSearchParams(location.search).get('group') === 'status'")
        expect(live_page.locator("button.group-btn")).to_have_text(["状态", "模块"])
        expect(live_page.locator('button.group-btn[data-group="status"]')).to_have_attribute("aria-pressed", "true")
        expect(live_page.locator(".kanban-column .col-title")).to_have_text(["待办", "进行中", "已完成"])
        expect(live_page.locator(f'[data-card-key="task:{t["id"]}"] .card-stage').first).to_have_text(stg["name"])

    live_page.locator('button.group-btn[data-group="module"]').click()
    live_page.wait_for_function("() => new URLSearchParams(location.search).get('group') === 'module'")
    live_page.locator(f'[data-testid="kanban-col-{mod["id"]}"] [data-card-key="task:{t["id"]}"]').wait_for(timeout=8000)
    expect(live_page.locator(f'[data-card-key="task:{t["id"]}"] .card-stage').first).to_have_text(stg["name"])

    live_page.locator(f'[data-testid="kanban-col-{mod["id"]}"] [data-card-key="task:{t["id"]}"]').drag_to(
        live_page.locator(f'[data-drop-key="{mod2["id"]}"]').first
    )
    live_page.get_by_test_id("stage-pick-select").wait_for(state="visible")
    live_page.get_by_test_id("stage-pick-select").select_option(str(stg2["id"]))
    live_page.get_by_test_id("stage-pick-confirm").click()
    live_page.wait_for_function(
        "([id, mid]) => fetch('/api/v2/records/task/' + id, {headers: {'X-Requested-With': 'XMLHttpRequest'}}).then(r => r.json()).then(b => b.data.module_id === mid)",
        arg=[t["id"], mod2["id"]],
    )


_SCROLL_LOCK_PROBE = r'''
import json
import sys
from playwright.sync_api import sync_playwright

base = sys.argv[1]
with sync_playwright() as p:
    browser = p.chromium.launch(
        executable_path="/usr/bin/google-chrome",
        headless=True,
        ignore_default_args=["--hide-scrollbars"],
        args=["--no-sandbox", "--disable-dev-shm-usage", "--disable-background-networking"],
    )
    context = browser.new_context(viewport={"width": 1440, "height": 560}, locale="zh-CN")
    page = context.new_page()
    errors = []
    page.on("pageerror", lambda err: errors.append(str(err)))
    page.goto(f"{base}/board?group=status")
    page.locator(".kanban-card").first.wait_for(timeout=10000)
    page.wait_for_function("() => document.querySelector('[data-testid=\"kanban-view\"]').dataset.loading === 'false'")
    page.wait_for_function("() => document.documentElement.scrollHeight > window.innerHeight && (window.innerWidth - document.documentElement.clientWidth) > 0")

    def snapshot():
        return page.evaluate(
            """() => {
              const v = document.querySelector('.kanban-view').getBoundingClientRect();
              const c = document.querySelector('.kanban-column').getBoundingClientRect();
              return {
                view: [v.x, v.width],
                col: [c.x, c.width],
                scrollbar: window.innerWidth - document.documentElement.clientWidth,
                overflow: document.body.style.overflow,
                paddingRight: document.body.style.paddingRight,
              };
            }"""
        )

    out = {"errors": errors}
    page.evaluate("() => { document.body.style.overflow = 'auto'; document.body.style.paddingRight = '6px'; }")
    out["before_custom"] = snapshot()

    page.get_by_test_id("kanban-new-btn").click()
    page.get_by_test_id("kanban-create-task").click()
    page.locator("#tk-title").wait_for(timeout=10000)
    page.wait_for_function("() => document.body.style.overflow === 'hidden'")
    out["open_custom"] = snapshot()

    page.keyboard.press("Escape")
    page.get_by_test_id("v1-workspace").wait_for(state="hidden", timeout=8000)
    page.wait_for_function("() => document.body.style.overflow === 'auto' && document.body.style.paddingRight === '6px'")
    out["closed_custom"] = snapshot()

    page.evaluate("() => { document.body.style.overflow = ''; document.body.style.paddingRight = ''; }")
    out["before_clean"] = snapshot()

    page.get_by_test_id("kanban-new-btn").click()
    page.get_by_test_id("kanban-create-task").click()
    page.locator("#tk-title").wait_for(timeout=10000)
    page.wait_for_function("() => document.body.style.overflow === 'hidden'")
    out["open_clean"] = snapshot()

    page.keyboard.press("Escape")
    page.get_by_test_id("v1-workspace").wait_for(state="hidden", timeout=8000)
    page.wait_for_function("() => document.body.style.overflow === '' && document.body.style.paddingRight === ''")
    out["closed_clean"] = snapshot()

    context.close()
    browser.close()
    print("RESULT_JSON:" + json.dumps(out))
'''


def test_board_create_drawer_keeps_kanban_position_with_scrollbar(api, server) -> None:
    mod = api.create_module("新建抽屉滚动锁模块")
    stg = api.create_stage(mod["id"], "新建抽屉滚动锁阶段")
    for i in range(30):
        api.create_task(mod["id"], stg["id"], f"滚动锁撑高任务{i:02d}")

    base = server["base_url"]
    with tempfile.TemporaryDirectory(prefix="tm2pw-sb-", dir="/tmp") as short_tmp:
        proc = subprocess.run(
            [sys.executable, "-c", _SCROLL_LOCK_PROBE, base],
            capture_output=True,
            text=True,
            timeout=90,
            env={"TMPDIR": short_tmp, "TMP": short_tmp, "TEMP": short_tmp, "PATH": "/usr/bin:/bin"},
        )
    assert proc.returncode == 0, f"{proc.stdout}\n{proc.stderr}"
    result = json.loads(next(line for line in proc.stdout.splitlines() if line.startswith("RESULT_JSON:"))[12:])
    assert result["errors"] == [], result["errors"]
    assert result["before_custom"]["scrollbar"] > 0

    for before_key, open_key, closed_key in (
        ("before_custom", "open_custom", "closed_custom"),
        ("before_clean", "open_clean", "closed_clean"),
    ):
        before, opened, closed = result[before_key], result[open_key], result[closed_key]
        for snap in (opened, closed):
            for key in ("view", "col"):
                assert abs(snap[key][0] - before[key][0]) <= 1 and abs(snap[key][1] - before[key][1]) <= 1, (key, before, snap)

    assert (result["closed_custom"]["overflow"], result["closed_custom"]["paddingRight"]) == ("auto", "6px")
    assert (result["closed_clean"]["overflow"], result["closed_clean"]["paddingRight"]) == ("", "")
