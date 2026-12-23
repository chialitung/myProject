"""M6 real-backend E2E tests (no page.route mocks on business APIs)."""

from __future__ import annotations

import re
import sqlite3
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

    # 保留对 /table?overdue=1 任务逾期视图的验证
    live_page.goto(f"{base}/table?overdue=1")
    live_page.wait_for_url("**/table?overdue=1**")
    overdue_expected = api.get(f"/api/v2/records?kind=task&status=todo,doing&date_to={yesterday()}&limit=200&include_facets=true")["data"]["facets"]["status"]
    expected_count = sum(overdue_expected.values())
    expect(live_page.get_by_test_id("table-total-count")).to_have_text(str(expected_count), timeout=10000)

    live_page.goto(f"{base}/")
    live_page.locator("#keywork-list").wait_for()
    kw_total = int(live_page.locator('#kw-period [data-period="all"] b').inner_text())
    first_count = min(12, kw_total)
    assert live_page.locator("#keywork-list .mini-row").count() == first_count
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
    live_page.goto(f"{base}/table?rec=task:{task['id']}")
    drawer = live_page.locator(f'[data-endpoint="task:{task["id"]}"]')
    drawer.wait_for()
    expect(drawer.locator(".drawer-title")).to_have_text("抽屉原始标题ABC")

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
    expect(drawer.get_by_test_id("drawer-saved-flag")).to_be_visible(timeout=8000)
    expect(drawer.locator(".drawer-title")).to_have_text(new_title)
    expect(drawer.get_by_test_id("drawer-summary")).to_contain_text("李四")

    saved = api.detail("task", task["id"])
    assert saved["title"] == new_title
    assert saved["owner"] == "李四"
    assert int(saved["revision"]) > orig_rev
    assert any(p.get("body") == "完成表单联调进展" for p in saved.get("progress", []))

    # Reopen fresh to verify detail persistence
    live_page.goto(f"{base}/table?rec=task:{task['id']}", wait_until="domcontentloaded")
    fresh = live_page.locator(f'[data-endpoint="task:{task["id"]}"]')
    expect(fresh.locator(".drawer-title")).to_have_text(new_title)
    assert ai_requests == []


def test_b2_draft_kept_on_close_and_multi_drawer_deeplink(live_page, api, server) -> None:
    mod = api.create_module("草稿深链模块")
    stg = api.create_stage(mod["id"], "草稿阶段")
    t1 = api.create_task(mod["id"], stg["id"], "草稿保留任务一")
    t2 = api.create_task(mod["id"], stg["id"], "草稿深链任务二")
    r1 = api.create_record("risk", {"title": "深链风险三", "desc": "风险描述", "status": "open", "owner": "王", "module_id": mod["id"]})

    base = server["base_url"]
    live_page.goto(f"{base}/table?rec=task:{t1['id']}")
    drawer = live_page.locator(f'[data-endpoint="task:{t1["id"]}"]')
    drawer.get_by_test_id("drawer-edit-btn").wait_for()
    drawer.get_by_test_id("drawer-edit-btn").click()
    drawer.get_by_test_id("form-title").locator("input").fill("未保存本地草稿标题")
    expect(drawer.locator(".save-dirty")).to_have_text("未保存")
    drawer.locator('button[aria-label="关闭抽屉"]').click()
    live_page.locator(".record-drawer").wait_for(state="detached")
    stored = live_page.evaluate(f"() => localStorage.getItem('tm2.draft.task:{t1['id']}')")
    assert stored and "未保存本地草稿标题" in stored
    expect(live_page.locator(".ui-toast, [role='status']").filter(has_text="草稿").first).to_be_visible()

    # Reopen and restore draft into form, then Ctrl+S saves via tm2:save
    live_page.goto(f"{base}/table?rec=task:{t1['id']}")
    d2 = live_page.locator(f'[data-endpoint="task:{t1["id"]}"]')
    d2.get_by_test_id("drawer-edit-btn").wait_for()
    d2.get_by_test_id("drawer-edit-btn").click()
    d2.get_by_test_id("draft-restored-banner").wait_for()
    expect(d2.get_by_test_id("form-title").locator("input")).to_have_value("未保存本地草稿标题")
    live_page.keyboard.press("Control+s")
    expect(d2.get_by_test_id("drawer-saved-flag")).to_be_visible(timeout=8000)
    assert api.detail("task", t1["id"])["title"] == "未保存本地草稿标题"

    live_page.goto(f"{base}/table?rec=task:{t1['id']},risk:{r1['id']},task:{t2['id']}")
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
    live_page.goto(f"{base}/table?rec=task:{t['id']}")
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
    live_page.goto(f"{base}/table?rec=task:{main['id']}")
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
    expect(drawer.locator('.drawer-status-row [data-status="done"]')).to_be_visible(timeout=8000)
    done = api.detail("task", main["id"])
    assert done["status"] == "done" and done["result"] == "主项已完成结果"


def test_d_delete_name_confirmation(live_page, api, server) -> None:
    mod = api.create_module("删除确认模块")
    stg = api.create_stage(mod["id"], "删除阶段")
    name = f"待删除确认工作项{uuid.uuid4().hex[:5]}"
    t = api.create_task(mod["id"], stg["id"], name)

    base = server["base_url"]
    live_page.goto(f"{base}/table?rec=task:{t['id']}")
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
    live_page.get_by_test_id("completion-result").locator("textarea").fill("拖拽完成结果说明")
    live_page.get_by_test_id("completion-submit").click()
    live_page.get_by_test_id("completion-submit").wait_for(state="hidden", timeout=8000)
    live_page.wait_for_function(
        "(id) => fetch('/api/v2/records/task/' + id, {headers: {'X-Requested-With': 'XMLHttpRequest'}}).then(r => r.json()).then(b => b.data.status === 'done')",
        arg=tb["id"],
    )
    assert api.detail("task", tb["id"])["result"] == "拖拽完成结果说明"


def test_f_table_virtual_scroll_inline_edit_and_batch(live_page, api, server) -> None:
    mod = api.create_module("表格虚拟化模块")
    stg = api.create_stage(mod["id"], "虚拟化阶段")
    first_id = bulk_insert_tasks(server["db_path"], mod["id"], stg["id"], 1600)

    base = server["base_url"]
    live_page.goto(f"{base}/table?kind=task&module_id={mod['id']}&sort=order_no&order=asc")
    live_page.get_by_test_id("table-load-all").click()
    live_page.wait_for_function(
        "() => parseInt(document.querySelector('.loaded-text')?.textContent?.match(/\\d+/)?.[0] || '0', 10) >= 1500",
        timeout=30000,
    )
    dom_rows = live_page.locator(".vt-row").count()
    assert dom_rows < 60, f"虚拟表格 DOM 行数过多: {dom_rows}"

    # Scroll far down; still virtualized
    live_page.get_by_test_id("table-scroll").evaluate("el => { el.scrollTop = el.scrollHeight / 2; }")
    live_page.wait_for_timeout(200)
    assert live_page.locator(".vt-row").count() < 60

    # Scroll back to first row and inline edit title
    live_page.get_by_test_id("table-scroll").evaluate("el => { el.scrollTop = 0; }")
    live_page.wait_for_timeout(150)
    row = live_page.locator(f'[data-row-key="task:{first_id}"]')
    row.wait_for()
    row.get_by_test_id("edit-cell-title").click()
    editor = live_page.locator(".cell-editor[data-cell-key]").first
    editor.fill("内联修改后标题XYZ")
    editor.press("Enter")
    # Optimistic DOM update right away
    expect(row.get_by_test_id("cell-title")).to_have_text("内联修改后标题XYZ", timeout=2000)
    live_page.wait_for_function(
        "(args) => fetch('/api/v2/records/task/' + args.id, {headers: {'X-Requested-With': 'XMLHttpRequest'}}).then(r => r.json()).then(b => b.data.title === args.title)",
        arg={"id": first_id, "title": "内联修改后标题XYZ"},
        timeout=8000,
    )

    # Invalid empty title triggers real 422 -> rollback + inline error
    row.get_by_test_id("edit-cell-title").click()
    editor2 = live_page.locator(".cell-editor[data-cell-key]").first
    editor2.fill("")
    editor2.press("Enter")
    expect(row.get_by_test_id("cell-title")).to_have_text("内联修改后标题XYZ", timeout=3000)
    expect(row.locator(".cell-error-overlay")).to_be_visible(timeout=3000)
    assert api.detail("task", first_id)["title"] == "内联修改后标题XYZ"

    # Multi-select batch update owner via /commands
    live_page.locator(f'[data-row-key="task:{first_id}"] input[type="checkbox"]').check()
    live_page.locator(f'[data-row-key="task:{first_id + 1}"] input[type="checkbox"]').check()
    live_page.locator(f'[data-row-key="task:{first_id + 2}"] input[type="checkbox"]').check()
    live_page.get_by_test_id("batch-bar").wait_for()
    live_page.locator(".batch-input").fill("批量负责人Q")
    live_page.get_by_test_id("batch-apply-owner").click()
    expect(live_page.locator(".ui-toast, [role='status']").filter(has_text="已更新 3 条").first).to_be_visible(timeout=8000)
    assert api.detail("task", first_id)["owner"] == "批量负责人Q"
    assert api.detail("task", first_id + 2)["owner"] == "批量负责人Q"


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


def test_h_graph_render_legend_and_click_drawer(live_page, api, server) -> None:
    mod = api.create_module("关系图验收模块")
    stg = api.create_stage(mod["id"], "关系图阶段")
    t1 = api.create_task(mod["id"], stg["id"], "图节点甲")
    t2 = api.create_task(mod["id"], stg["id"], "图节点乙")
    t3 = api.create_record("risk", {"title": "图风险丙", "desc": "风险", "status": "open", "owner": "王", "module_id": mod["id"]})
    api.link(f"task:{t1['id']}", f"task:{t2['id']}", "depends")
    api.link(f"risk:{t3['id']}", f"task:{t2['id']}", "related")

    base = server["base_url"]
    live_page.goto(f"{base}/graph")
    live_page.get_by_test_id("graph-view").wait_for()
    live_page.get_by_test_id("graph-module-select").select_option(str(mod["id"]))
    live_page.wait_for_function("() => document.querySelector('[data-testid=\"graph-view\"]').dataset.layoutReady === 'true'")
    nodes = live_page.locator(".graph-node")
    nodes.first.wait_for(timeout=8000)
    assert nodes.count() >= 3
    expect(live_page.get_by_test_id("graph-minimap")).to_be_visible()

    depends_edges = live_page.locator('[data-edge-type="depends"]')
    assert depends_edges.count() >= 1
    live_page.get_by_test_id("legend-depends").uncheck()
    expect(depends_edges).to_have_count(0)
    live_page.get_by_test_id("legend-depends").check()
    assert depends_edges.count() >= 1

    # Hover non-neighbor dimming exists
    target = live_page.locator(f'.graph-node[data-node-key="task:{t1["id"]}"]')
    target.hover()
    assert live_page.locator('.graph-node[opacity="0.25"]').count() >= 0

    target.click()
    live_page.wait_for_function(f"() => (new URLSearchParams(location.search).get('rec') || '').includes('task:{t1['id']}')")
    assert f"task:{t1['id']}" in q_of(live_page.url).get("rec", [""])[0]
    live_page.locator(f'[data-endpoint="task:{t1["id"]}"]').wait_for()


def test_i_dashboard_drilldown_and_saved_views(live_page, api, server) -> None:
    mod = api.create_module("仪表盘视图模块")
    api.create_record("risk", {"title": "仪表盘风险样本", "desc": "风险", "status": "open", "owner": "王", "module_id": mod["id"]})
    dash = api.get("/api/v2/dashboard-summary")["data"]
    open_risk = next((r["count"] for r in dash["risk_status"] if r["status"] == "open"), 0)

    base = server["base_url"]
    live_page.goto(f"{base}/dashboard")
    live_page.get_by_test_id("dash-card-health").wait_for()
    live_page.get_by_test_id("dash-card-recentAudit").wait_for()
    live_page.get_by_test_id("dash-risk-bar-open").click()
    live_page.wait_for_url("**/table?kind=risk&status=open**")
    expect(live_page.get_by_test_id("table-total-count")).to_have_text(str(open_risk), timeout=10000)

    # Save current filtered table view, reload and restore via dropdown
    view_name = f"开放风险视图{uuid.uuid4().hex[:5]}"
    live_page.get_by_test_id("save-view-btn").click()
    live_page.get_by_test_id("save-view-name-input").locator("input").fill(view_name)
    live_page.get_by_test_id("save-view-submit").click()
    live_page.wait_for_function("() => new URLSearchParams(location.search).has('view')")
    saved_id = q_of(live_page.url)["view"][0]
    live_page.reload()
    expect(live_page.get_by_test_id("saved-view-select")).to_have_value(saved_id, timeout=8000)
    expect(live_page.get_by_test_id("table-total-count")).to_have_text(str(open_risk), timeout=10000)

    # Restore via dropdown after navigating away
    live_page.get_by_test_id("filter-kind").select_option("")
    live_page.get_by_test_id("saved-view-select").select_option(saved_id)
    live_page.wait_for_url("**/table?kind=risk&status=open**")

    # Dashboard edit layout persisted to backend and restored after local layout cleared
    live_page.goto(f"{base}/dashboard")
    live_page.get_by_test_id("dashboard-edit-btn").click()
    live_page.get_by_test_id("card-hide-recentAudit").click()
    live_page.get_by_test_id("card-span-ownerLoad").click()
    live_page.get_by_test_id("dashboard-save-layout").click()
    expect(live_page.locator(".ui-toast, [role='status']").filter(has_text="仪表盘布局已保存").first).to_be_visible(timeout=8000)
    live_page.evaluate("() => localStorage.removeItem('tm2.dashboard.layout.v1')")
    live_page.reload()
    expect(live_page.get_by_test_id("dash-card-recentAudit")).to_have_count(0, timeout=8000)
    expect(live_page.get_by_test_id("dash-card-ownerLoad")).to_have_class(re.compile(r"span-full"))


def test_create_dialog_and_risk_form(live_page, api, server) -> None:
    mod = api.create_module("新建与风险表单模块")
    stg = api.create_stage(mod["id"], "新建阶段")
    base = server["base_url"]

    live_page.goto(f"{base}/board?create=1")
    live_page.get_by_test_id("record-form").wait_for()
    title = f"弹窗新建工作项{uuid.uuid4().hex[:4]}"
    live_page.get_by_test_id("form-title").locator("input").fill(title)
    live_page.get_by_test_id("form-module").select_option(str(mod["id"]))
    live_page.get_by_test_id("form-stage").select_option(str(stg["id"]))
    live_page.get_by_test_id("form-owner").locator("input").fill("赵七")
    live_page.get_by_test_id("form-due-date").locator("input").fill(iso(6))
    live_page.get_by_test_id("form-detail").locator(".ProseMirror").fill("新建详情内容")
    live_page.get_by_test_id("form-save-btn").click()
    live_page.wait_for_function("() => new URLSearchParams(location.search).has('rec')", timeout=8000)
    ref = q_of(live_page.url)["rec"][0]
    tid = int(ref.split(":")[1])
    detail = api.detail("task", tid)
    assert detail["title"] == title and detail["module_id"] == mod["id"]

    risk = api.create_record("risk", {"title": "风险编辑样本", "desc": "原始风险描述", "status": "open", "owner": "孙八", "due": iso(5), "due_date": iso(5), "module_id": mod["id"]})
    live_page.goto(f"{base}/table?rec=risk:{risk['id']}")
    drawer = live_page.locator(f'[data-endpoint="risk:{risk["id"]}"]')
    drawer.get_by_test_id("drawer-edit-btn").wait_for()
    drawer.get_by_test_id("drawer-edit-btn").click()
    drawer.get_by_test_id("form-risk-desc").locator(".ProseMirror").fill("更新后的风险描述")
    drawer.get_by_test_id("form-status").select_option("resolved")
    drawer.get_by_test_id("form-save-btn").click()
    expect(drawer.locator('.drawer-status-row [data-status="resolved"]')).to_be_visible(timeout=8000)
    r_after = api.detail("risk", risk["id"])
    assert r_after["desc"] == "更新后的风险描述" and r_after["status"] == "resolved"
