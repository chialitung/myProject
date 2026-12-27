"""抽屉「＋ 关联记录」筛选、草稿关联与新建直接关联随主保存的真实后端 E2E。"""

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


class PickerApi:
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
        if method in ("PATCH", "DELETE") or path in ("/api/v2/links", "/api/v2/links/delete"):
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

    def create_record(self, kind: str, data: dict) -> dict:
        return self.req("POST", "/api/v2/records", {"kind": kind, "data": data}, ok=(201,))["data"]

    def board(self) -> dict:
        return self.get("/api/v2/home-board")["data"]

    def has_link(self, src: str, dst: str, ltype: str) -> bool:
        links = self.get("/api/v2/home-board")["data"].get("recordLinks") or []
        for lk in links:
            a, b = f"{lk['from']}", f"{lk['dst']}" if "dst" in lk else f"{lk['to']}"
            if {a, b} == {src, dst} and lk["type"] == ltype:
                return True
        return False


@pytest.fixture(scope="module")
def picker_seed(server):
    api = PickerApi(server["base_url"])
    tag = uuid.uuid4().hex[:5]
    m1 = api.req("POST", "/api/v2/modules", {"name": f"关联甲模块{tag}"}, ok=(201,))["data"]
    m2 = api.req("POST", "/api/v2/modules", {"name": f"关联乙模块{tag}"}, ok=(201,))["data"]

    def stage(mid, key, name):
        return api.req("POST", "/api/v2/stages", {
            "module_id": mid, "stage_key": key, "name": f"{name}{tag}",
            "plan_start": iso(-10), "plan_end": iso(20),
        }, ok=(201,))["data"]

    s1a = stage(m1["id"], "dev", "甲开发阶段")
    s1b = stage(m1["id"], "st", "甲测试阶段")
    s2 = stage(m2["id"], "dev", "乙开发阶段")

    def task(title, mid, sid, **kw):
        return api.create_record("task", {
            "title": title, "detail": "详情", "status": "todo", "owner": "张三",
            "module_id": mid, "stage_id": sid, "due_date": iso(3), "plan_start": iso(-1), **kw,
        })

    def risk(title, mid, sid):
        return api.create_record("risk", {
            "title": title, "desc": "风险描述", "status": "open", "owner": "王工",
            "module_id": mid, "stage_id": sid, "due": iso(4), "due_date": iso(4),
        })

    def agenda(title, mid, sid):
        return api.create_record("agenda", {
            "title": title, "type": "report", "detail": "事项描述", "status": "open",
            "owner": "陈工", "module_id": mid, "stage_id": sid, "due_date": iso(3),
        })

    src = task(f"源工作项{tag}", m1["id"], s1a["id"], due_date=iso(2))
    t_same_a = task(f"同模块同阶段任务{tag}", m1["id"], s1a["id"])
    t_same_b = task(f"同模块异阶段任务{tag}", m1["id"], s1b["id"])
    t_pre = task(f"已关联任务{tag}", m1["id"], s1a["id"])
    t_other = task(f"乙模块任务{tag}", m2["id"], s2["id"])
    r_same_a = risk(f"同模块风险甲{tag}", m1["id"], s1a["id"])
    r_same_b = risk(f"同模块风险乙{tag}", m1["id"], s1b["id"])
    r_other = risk(f"乙模块风险{tag}", m2["id"], s2["id"])
    a_same = agenda(f"同模块事项{tag}", m1["id"], s1a["id"])
    a_other = agenda(f"乙模块事项{tag}", m2["id"], s2["id"])

    api.req("POST", "/api/v2/links", {"from": f"task:{src['id']}", "to": f"task:{t_pre['id']}", "type": "related"})

    return {
        "api": api, "src": src, "m1": m1, "m2": m2, "s1a": s1a, "s1b": s1b, "s2": s2, "tag": tag,
        "t_same_a": t_same_a, "t_same_b": t_same_b, "t_pre": t_pre, "t_other": t_other,
        "r_same_a": r_same_a, "r_same_b": r_same_b, "r_other": r_other,
        "a_same": a_same, "a_other": a_other,
    }


@pytest.fixture
def picker_page(browser, server):
    context = browser.new_context(viewport={"width": 1440, "height": 900}, locale="zh-CN")
    page = context.new_page()
    errors: list[str] = []
    page.on("pageerror", lambda e: errors.append(str(e)))
    try:
        yield page
    finally:
        context.close()
        assert errors == [], f"pageerror: {errors}"


def group_keys(locator, kind: str) -> list[str]:
    return locator.locator(f'[data-pk-group="{kind}"] [data-pk-key]').evaluate_all(
        "els => els.map(e => e.getAttribute('data-pk-key'))"
    )


def test_task_drawer_picker_default_group_and_filter(picker_seed, picker_page) -> None:
    page = picker_page
    s = picker_seed
    page.goto(f"{s['api'].base}/?rec=task:{s['src']['id']}")
    page.locator("[data-add-related]").wait_for()
    page.locator("[data-add-related]").click()

    panel = page.locator("[data-rel-picker]")
    panel.wait_for()
    expect(panel.locator("[data-pk-module]")).to_have_value(str(s["m1"]["id"]))
    expect(panel.locator("[data-pk-stage]")).to_have_value("")

    assert sorted(group_keys(panel, "task")) == sorted([
        f"task:{s['t_same_a']['id']}", f"task:{s['t_same_b']['id']}", f"task:{s['t_pre']['id']}",
    ])
    assert group_keys(panel, "risk") == [f"risk:{s['r_same_a']['id']}", f"risk:{s['r_same_b']['id']}"]
    assert group_keys(panel, "agenda") == [f"agenda:{s['a_same']['id']}"]
    assert group_keys(panel, "task").count(f"task:{s['src']['id']}") == 0

    # 阶段筛选缩小范围
    panel.locator("[data-pk-stage]").select_option(str(s["s1b"]["id"]))
    expect(panel.locator('[data-pk-key="task:' + str(s["t_same_b"]["id"]) + '"]')).to_be_visible()
    assert group_keys(panel, "task") == [f"task:{s['t_same_b']['id']}"]
    assert group_keys(panel, "risk") == [f"risk:{s['r_same_b']['id']}"]

    # 切换全部模块扩大范围并重置阶段
    panel.locator("[data-pk-module]").select_option("")
    expect(panel.locator("[data-pk-stage]")).to_have_value("")
    all_tasks = group_keys(panel, "task")
    assert f"task:{s['t_other']['id']}" in all_tasks
    assert f"task:{s['t_same_a']['id']}" in all_tasks
    assert f"risk:{s['r_other']['id']}" in group_keys(panel, "risk")
    assert f"agenda:{s['a_other']['id']}" in group_keys(panel, "agenda")

    # 切换其他模块
    panel.locator("[data-pk-module]").select_option(str(s["m2"]["id"]))
    panel.locator("[data-pk-stage]").select_option(str(s["s2"]["id"]))
    assert group_keys(panel, "task") == [f"task:{s['t_other']['id']}"]
    assert group_keys(panel, "risk") == [f"risk:{s['r_other']['id']}"]
    assert group_keys(panel, "agenda") == [f"agenda:{s['a_other']['id']}"]

    # 已有关联的候选仍可见；勾选后按关系类型暂存，保存主记录时才落库
    panel.locator("[data-pk-module]").select_option(str(s["m1"]["id"]))
    assert f"task:{s['t_pre']['id']}" in group_keys(panel, "task")
    panel.locator('input[placeholder="搜索要关联的记录标题"]').fill("异阶段")
    assert group_keys(panel, "task") == [f"task:{s['t_same_b']['id']}"]

    panel.locator(f'[data-pk-check="task:{s["t_same_b"]["id"]}"]').check()
    expect(panel.locator("[data-rel-hint]")).to_contain_text("已选 1 条")
    panel.locator('[data-rel-kind="next"]').click()

    expect(panel).to_have_count(0)
    draft_row = page.locator("[data-record-relations] [data-rel-draft]").filter(has_text=f"同模块异阶段任务{s['tag']}")
    expect(draft_row).to_have_count(1)
    expect(draft_row).to_contain_text("待保存")
    assert not s["api"].has_link(f"task:{s['src']['id']}", f"task:{s['t_same_b']['id']}", "next")

    page.locator("[data-ws-save]").click()
    assert wait_link(s["api"], f"task:{s['src']['id']}", f"task:{s['t_same_b']['id']}", ltype="next")


def wait_link(api: PickerApi, src: str, dst: str, timeout: float = 10.0, ltype: str = "related") -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if api.has_link(src, dst, ltype):
            return True
        time.sleep(0.2)
    return False


def test_risk_and_agenda_drawer_picker_default_module(picker_seed, picker_page) -> None:
    page = picker_page
    s = picker_seed

    page.goto(f"{s['api'].base}/?rec=risk:{s['r_same_b']['id']}")
    page.locator("[data-add-related]").wait_for()
    page.locator("[data-add-related]").click()
    panel = page.locator("[data-rel-picker]")
    expect(panel.locator("[data-pk-module]")).to_have_value(str(s["m1"]["id"]))
    assert f"task:{s['t_same_a']['id']}" in group_keys(panel, "task")
    assert f"risk:{s['r_same_a']['id']}" in group_keys(panel, "risk")
    assert f"agenda:{s['a_same']['id']}" in group_keys(panel, "agenda")
    assert f"risk:{s['r_other']['id']}" not in group_keys(panel, "risk")

    page.goto(f"{s['api'].base}/?rec=agenda:{s['a_same']['id']}")
    page.locator("[data-add-related]").wait_for()
    page.locator("[data-add-related]").click()
    panel2 = page.locator("[data-rel-picker]")
    expect(panel2.locator("[data-pk-module]")).to_have_value(str(s["m1"]["id"]))
    assert f"task:{s['t_other']['id']}" not in group_keys(panel2, "task")
    assert f"risk:{s['r_other']['id']}" not in group_keys(panel2, "risk")
    assert f"agenda:{s['a_same']['id']}" not in group_keys(panel2, "agenda")
    assert f"agenda:{s['a_other']['id']}" not in group_keys(panel2, "agenda")


@pytest.fixture
def draft_seed(server):
    api = PickerApi(server["base_url"])
    tag = uuid.uuid4().hex[:5]
    m = api.req("POST", "/api/v2/modules", {"name": f"草稿关联模块{tag}"}, ok=(201,))["data"]
    st = api.req("POST", "/api/v2/stages", {
        "module_id": m["id"], "stage_key": "dev", "name": f"草稿开发阶段{tag}",
        "plan_start": iso(-5), "plan_end": iso(20),
    }, ok=(201,))["data"]

    def task(title):
        return api.create_record("task", {
            "title": title, "detail": "详情", "status": "todo", "owner": "张三",
            "module_id": m["id"], "stage_id": st["id"], "due_date": iso(3),
        })

    target_a = task(f"已有目标甲{tag}")
    target_b = task(f"已有目标乙{tag}")
    t_next = task(f"已有下一步{tag}")
    src = task(f"草稿源工作项{tag}")

    r_pre = api.create_record("risk", {
        "title": f"待解除风险{tag}", "desc": "风险描述", "status": "open", "owner": "王工",
        "module_id": m["id"], "stage_id": st["id"], "due": iso(4), "due_date": iso(4),
    })
    r_open = api.create_record("risk", {
        "title": f"风险抽屉{tag}", "desc": "风险描述", "status": "open", "owner": "王工",
        "module_id": m["id"], "stage_id": st["id"],
    })
    a_open = api.create_record("agenda", {
        "title": f"事项抽屉{tag}", "type": "report", "detail": "事项描述", "status": "open",
        "module_id": m["id"], "stage_id": st["id"],
    })

    api.req("POST", "/api/v2/links", {"from": f"task:{src['id']}", "to": f"risk:{r_pre['id']}", "type": "related"})
    api.req("POST", "/api/v2/links", {"from": f"task:{src['id']}", "to": f"task:{t_next['id']}", "type": "next"})

    return {
        "api": api, "tag": tag, "m": m, "st": st,
        "target_a": target_a, "target_b": target_b, "t_next": t_next, "src": src,
        "r_pre": r_pre, "r_open": r_open, "a_open": a_open,
    }


def wait_until(fn, timeout: float = 15.0) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if fn():
            return True
        time.sleep(0.25)
    return False


def test_new_task_drawer_links_existing_and_new_risk_drafts(draft_seed, picker_page) -> None:
    page = picker_page
    api = draft_seed["api"]
    tag = draft_seed["tag"]
    task_title = f"未保存直接关联任务{tag}"
    risk_title = f"子弹窗新建风险{tag}"

    page.goto(f"{api.base}/")
    page.locator("#kw-add").wait_for()
    page.locator("#kw-add").click()
    expect(page.locator("#tk-title")).to_be_visible()

    page.locator("#tk-title").fill(task_title)
    page.locator("#tk-module").select_option(str(draft_seed["m"]["id"]))
    page.locator("#tk-stage").select_option(str(draft_seed["st"]["id"]))
    page.locator("#tk-owner").fill("赵工")
    page.locator("#tk-due").fill(iso(5))
    page.locator("#tk-detail").fill("新工作项描述正文")

    add_related = page.locator("[data-add-related]")
    expect(add_related).to_be_enabled()
    add_related.click()
    panel = page.locator("[data-rel-picker]")
    panel.wait_for()
    expect(panel.locator("[data-pk-module]")).to_have_value(str(draft_seed["m"]["id"]))

    panel.locator(f'[data-pk-check="task:{draft_seed["target_a"]["id"]}"]').check()
    panel.locator(f'[data-pk-check="task:{draft_seed["target_b"]["id"]}"]').check()
    expect(panel.locator("[data-rel-hint]")).to_contain_text("已选 2 条")
    panel.locator('[data-rel-kind="related"]').click()

    expect(panel).to_have_count(0)
    rel_section = page.locator("[data-record-relations]")
    expect(rel_section.locator("[data-rel-draft]")).to_have_count(2)
    expect(rel_section.locator("[data-rel-draft]").first).to_contain_text("待保存")

    add_related.click()
    panel = page.locator("[data-rel-picker]")
    panel.wait_for()

    panel.locator('[data-pk-new="agenda"]').click()
    dlg = page.locator("[data-rel-new-dialog]")
    expect(dlg).to_be_visible()
    dlg.locator("[data-rel-new-cancel]").click()
    expect(dlg).not_to_be_visible()

    panel.locator('[data-pk-new="risk"]').click()
    expect(dlg).to_be_visible()
    dlg.locator("[data-rel-new-title]").fill(risk_title)
    pm = dlg.locator(".ProseMirror")
    expect(pm).to_be_visible()
    pm.fill("子弹窗风险描述")
    dlg.locator('[data-rel-save="related"]').click()
    expect(dlg).not_to_be_visible()

    pending_row = rel_section.locator("[data-rel-draft]").filter(has_text=risk_title)
    expect(pending_row).to_have_count(1)
    expect(pending_row).to_contain_text("待新建")

    remove_b = rel_section.locator("[data-rel-draft]").filter(has_text=f"已有目标乙{tag}").locator("[data-rel-draft-remove]")
    remove_b.click()
    expect(rel_section.locator("[data-rel-draft]")).to_have_count(2)
    expect(page.locator("[data-rel-count]")).to_have_text("2")

    page.locator("#tk-save").click()
    expect(page.locator("#workspace")).to_be_hidden(timeout=15000)

    def created_ids():
        b = api.board()
        ts = [t for t in b["tasks"] if t["title"] == task_title]
        rs = [r for r in b["risks"] if r["title"] == risk_title]
        return (ts[0]["id"], rs[0]["id"]) if ts and rs else None

    assert wait_until(lambda: created_ids() is not None), "新建主记录或子弹窗风险未落库"
    new_tid, new_rid = created_ids()
    t_src = f"task:{new_tid}"

    assert wait_until(lambda: (
        api.has_link(t_src, f"task:{draft_seed['target_a']['id']}", "related")
        and api.has_link(t_src, f"risk:{new_rid}", "related")
    )), "保存后关联未统一提交"
    assert not api.has_link(t_src, f"task:{draft_seed['target_b']['id']}", "related")

    page.goto(f"{api.base}/?rec=task:{new_tid}")
    expect(page.locator('#workspace [data-read-field="title"] .read-value')).to_have_text(task_title)
    expect(rel_section.locator("[data-rel-row]")).to_have_count(2)


def test_existing_unlink_draft_and_risk_agenda_picker_enabled(draft_seed, picker_page) -> None:
    page = picker_page
    api = draft_seed["api"]
    src_key = f"task:{draft_seed['src']['id']}"
    risk_key = f"risk:{draft_seed['r_pre']['id']}"
    next_key = f"task:{draft_seed['t_next']['id']}"

    page.goto(f"{api.base}/?rec=task:{draft_seed['src']['id']}")
    page.locator("[data-add-related]").wait_for()
    ensure_v1_edit_mode(page)
    rel_section = page.locator("[data-record-relations]")
    expect(rel_section.locator("[data-rel-row]")).to_have_count(2)

    rel_section.locator("[data-rel-row]").filter(has_text="待解除风险").locator("[data-rel-remove]").click()
    rel_section.locator("[data-rel-row]").filter(has_text="已有下一步").locator("[data-rel-remove]").click()
    expect(rel_section.locator("[data-rel-row]")).to_have_count(0)
    expect(page.locator("[data-rel-count]")).to_have_text("0")
    assert api.has_link(src_key, risk_key, "related")
    assert api.has_link(src_key, next_key, "next")

    page.locator("[data-ws-save]").click()
    expect(page.locator("#workspace")).to_be_hidden(timeout=15000)
    assert wait_until(lambda: not api.has_link(src_key, risk_key, "related") and not api.has_link(src_key, next_key, "next"))
    page.goto(f"{api.base}/?rec={src_key}")
    expect(rel_section.locator("[data-rel-draft]")).to_have_count(0)
    expect(page.locator("[data-ws-save]")).to_be_hidden()

    for kind, rid in (("risk", draft_seed["r_open"]["id"]), ("agenda", draft_seed["a_open"]["id"])):
        page.goto(f"{api.base}/?rec={kind}:{rid}")
        btn = page.locator("[data-add-related]")
        btn.wait_for()
        expect(btn).to_be_enabled()
        btn.click()
        panel = page.locator("[data-rel-picker]")
        expect(panel).to_be_visible()
        for pk in ("task", "risk", "agenda"):
            expect(panel.locator(f'[data-pk-new="{pk}"]')).to_be_visible()
        expect(panel.locator('[data-rel-kind="related"]')).to_be_disabled()
