"""抽屉「＋ 关联记录」默认同模块、按三类分组及模块/阶段筛选的真实后端 E2E。"""

from __future__ import annotations

import uuid
from datetime import date, timedelta

import httpx
import pytest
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
        if method in ("PATCH", "DELETE") or path == "/api/v2/links":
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
        "api": api, "src": src, "m1": m1, "m2": m2, "s1a": s1a, "s1b": s1b, "s2": s2,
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

    assert group_keys(panel, "task") == [f"task:{s['t_same_a']['id']}", f"task:{s['t_same_b']['id']}"]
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

    # 关联类型不同可重新关联，搜索缩小并点击添加
    panel.locator("[data-pk-module]").select_option(str(s["m1"]["id"]))
    panel.locator('select[aria-label="关联类型"]').select_option("next")
    assert f"task:{s['t_pre']['id']}" in group_keys(panel, "task")
    panel.locator('select[aria-label="关联类型"]').select_option("related")
    panel.locator('input[placeholder="搜索要关联的记录标题"]').fill("异阶段")
    assert group_keys(panel, "task") == [f"task:{s['t_same_b']['id']}"]

    panel.locator(f'[data-pk-key="task:{s["t_same_b"]["id"]}"]').click()
    assert wait_link(s["api"], f"task:{s['src']['id']}", f"task:{s['t_same_b']['id']}")
    expect(panel.locator(f'[data-pk-key="task:{s["t_same_b"]["id"]}"]')).to_have_count(0)


def wait_link(api: PickerApi, src: str, dst: str, timeout: float = 10.0) -> bool:
    import time
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if api.has_link(src, dst, "related"):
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
