"""首页三栏目「全部」列表恢复 1.0 筛选、排序、分组、分页、新建预填与返回保持的真实浏览器 E2E。"""

from __future__ import annotations

import os
import shutil
import signal
import socket
import subprocess
import sys
import tempfile
import time
import urllib.request
import uuid
from datetime import date, timedelta
from pathlib import Path

import httpx
import pytest
from playwright.sync_api import Page, expect

ROOT = Path(__file__).resolve().parents[2]


def _iso(offset: int) -> str:
    return (date.today() + timedelta(days=offset)).isoformat()


def _free_port() -> int:
    for _ in range(30):
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            s.bind(("127.0.0.1", 0))
            port = int(s.getsockname()[1])
        if port not in (8765, 18765):
            return port
    raise RuntimeError("无可用端口")


class ListApi:
    def __init__(self, base: str) -> None:
        self.base = base
        self.client = httpx.Client(base_url=base, trust_env=False, timeout=20.0)
        sess = self.client.get("/api/v2/session").json()["data"]
        self.rev = int(sess.get("revision") or 0)
        self.client.headers.update({
            "X-CSRF-Token": sess["csrf_token"],
            "X-Requested-With": "XMLHttpRequest",
            "Origin": self.base,
        })

    def post(self, path: str, body: dict, match: bool = False) -> dict:
        headers = {"Idempotency-Key": uuid.uuid4().hex}
        if match:
            headers["If-Match"] = f'"rev-{self.rev}"'
        r = self.client.post(path, json=body, headers=headers)
        payload = r.json()
        if isinstance(payload.get("revision"), int):
            self.rev = max(self.rev, payload["revision"])
        assert r.status_code in (200, 201), f"{path} -> {r.status_code}: {payload}"
        return payload["data"]


@pytest.fixture(scope="module")
def list_env():
    tmp_root = Path(tempfile.mkdtemp(prefix="list-e2e-", dir=str((ROOT / ".runtime/tmp").resolve())))
    port = _free_port()
    log_path = tmp_root / "sup.log"
    with log_path.open("wb") as lf:
        proc = subprocess.Popen(
            [
                sys.executable, "-B", str(ROOT / "start_board2.py"),
                "--python", sys.executable, "--db", str(tmp_root / "db/board.sqlite3"),
                "--port", str(port), "--runtime-dir", str(tmp_root / "runtime"),
                "--lock-file", str(tmp_root / "runtime/locks/service.lock"),
                "--log-file", str(tmp_root / "runtime/logs/service.log"),
            ],
            cwd=str(ROOT), stdout=lf, stderr=subprocess.STDOUT, start_new_session=True,
        )
    base = f"http://127.0.0.1:{port}"
    deadline = time.monotonic() + 40
    ready = False
    while time.monotonic() < deadline:
        try:
            with urllib.request.urlopen(base + "/readyz", timeout=1) as r:
                if r.status == 200:
                    ready = True
                    break
        except Exception:
            pass
        time.sleep(0.2)
    if not ready:
        os.killpg(proc.pid, signal.SIGKILL)
        proc.wait(timeout=5)
        raise RuntimeError("列表测试服务未就绪")

    api = ListApi(base)
    m1 = api.post("/api/v2/modules", {"name": "列表甲模块"})
    m2 = api.post("/api/v2/modules", {"name": "列表乙模块"})
    s1 = api.post("/api/v2/stages", {"module_id": m1["id"], "stage_key": "product", "name": "产品阶段", "plan_start": _iso(-10), "plan_end": _iso(10)})
    s2 = api.post("/api/v2/stages", {"module_id": m1["id"], "stage_key": "dev", "name": "开发阶段", "plan_start": _iso(-10), "plan_end": _iso(10)})
    s3 = api.post("/api/v2/stages", {"module_id": m2["id"], "stage_key": "dev", "name": "乙开发阶段", "plan_start": _iso(-10), "plan_end": _iso(10)})

    def task(title, mid, sid, status, due, **kw):
        data = {
            "title": title, "detail": "详情", "status": status, "owner": kw.pop("owner", "张三"),
            "module_id": mid, "stage_id": sid, "due_date": due, "plan_start": kw.pop("plan_start", _iso(-5)),
        }
        if status == "done":
            data["actual_date"] = due
            data["result"] = "完成结果"
        data.update(kw)
        return api.post("/api/v2/records", {"kind": "task", "data": data})

    t1 = task("甲模块未来待开始任务", m1["id"], s1["id"], "todo", _iso(5), plan_start=_iso(2))
    t2 = task("甲模块已完成任务", m1["id"], s2["id"], "done", _iso(-2))
    t3 = task("乙模块逾期进行中任务", m2["id"], s3["id"], "doing", _iso(-3), owner="测试经办人")

    r1 = api.post("/api/v2/records", {"kind": "risk", "data": {
        "title": "甲模块延期风险", "desc": "风险描述", "status": "open", "owner": "王工",
        "module_id": m1["id"], "stage_id": s1["id"], "due": _iso(-1), "due_date": _iso(-1),
    }})
    r2 = api.post("/api/v2/records", {"kind": "risk", "data": {
        "title": "乙模块已解决风险", "desc": "已解决描述", "status": "resolved", "owner": "王工",
        "module_id": m2["id"], "stage_id": s3["id"], "due": _iso(-1), "due_date": _iso(-1),
    }})
    a1 = api.post("/api/v2/records", {"kind": "agenda", "data": {
        "title": "进度汇报事项", "type": "report", "detail": "汇报背景", "status": "open",
        "owner": "陈工", "module_id": m1["id"], "stage_id": s1["id"], "due_date": _iso(3),
    }})
    a2 = api.post("/api/v2/records", {"kind": "agenda", "data": {
        "title": "已定待补录决策", "type": "decide", "detail": "决策背景", "status": "done",
        "owner": "陈工", "module_id": m2["id"], "stage_id": s3["id"], "due_date": _iso(1),
        "done_date": _iso(0), "conclusion": "结论明确",
    }})

    seed = {
        "base": base, "api": api,
        "m1": m1, "m2": m2, "s1": s1, "s2": s2, "s3": s3,
        "t1": t1, "t2": t2, "t3": t3, "r1": r1, "r2": r2, "a1": a1, "a2": a2,
    }
    try:
        yield seed
    finally:
        try:
            os.killpg(proc.pid, signal.SIGTERM)
            proc.wait(timeout=12)
        except Exception:
            os.killpg(proc.pid, signal.SIGKILL)
        shutil.rmtree(tmp_root, ignore_errors=True)


@pytest.fixture
def list_page(browser):
    context = browser.new_context(viewport={"width": 1440, "height": 900}, locale="zh-CN")
    page = context.new_page()
    errors: list[str] = []
    page.on("pageerror", lambda e: errors.append(str(e)))
    try:
        yield page
    finally:
        context.close()
        assert errors == [], f"pageerror: {errors}"


def visible_keys(page: Page) -> list[str]:
    return page.locator("#workspace .record-list [data-list-key]:visible").evaluate_all("els => els.map(e => e.dataset.listKey)")


def test_task_list_filters_sort_group_pagination_and_new(list_env, list_page) -> None:
    s = list_env
    page = list_page
    page.goto(s["base"] + "/")
    page.locator("#kw-all").click()

    expect(page.locator("#workspace")).to_be_visible()
    expect(page.locator("#list-details")).to_have_count(0)
    expect(page.locator("#workspace h2#ws-title")).to_have_text("全部工作项")
    expect(page.locator("#tal-sort")).to_have_value("status")
    expect(page.locator("#tal-group")).to_have_attribute("aria-pressed", "false")
    expect(page.locator("#tal-adv")).not_to_be_visible()

    k1, k2, k3 = f"task:{s['t1']['id']}", f"task:{s['t2']['id']}", f"task:{s['t3']['id']}"
    assert visible_keys(page) == [k3, k1, k2]

    page.locator("#tal-adv-toggle").click()
    expect(page.locator("#tal-adv")).to_be_visible()
    expect(page.locator("#tal-module, #tal-stage, #tal-status, #tal-month")).to_have_count(4)
    expect(page.locator("#tal-from, #tal-to")).to_have_count(2)

    page.locator("#tal-from").fill("2027-02-10")
    page.locator("#tal-to").fill("2027-02-01")
    expect(page.locator("#tal-range-err")).to_be_visible()
    expect(page.locator("#tal-from")).to_have_attribute("aria-invalid", "true")
    expect(page.locator("#tal-count")).to_have_text("筛选待修正")
    page.locator("#tal-to").fill("2027-02-20")
    expect(page.locator("#tal-range-err")).to_be_hidden()
    page.locator("#tal-from").fill("")
    page.locator("#tal-to").fill("")

    page.locator("#tal-q").fill("测试经办人")
    assert visible_keys(page) == [k3]
    page.locator("#tal-q").fill("")

    page.locator("#tal-module").select_option(str(s["m1"]["id"]))
    page.locator("#tal-stage").select_option(str(s["s2"]["id"]))
    assert visible_keys(page) == [k2]
    # 选阶段反向带出模块（先切回全部模块以显示所有阶段）
    page.locator("#tal-module").select_option("")
    page.locator("#tal-stage").select_option(str(s["s3"]["id"]))
    expect(page.locator("#tal-module")).to_have_value(str(s["m2"]["id"]))
    assert visible_keys(page) == [k3]

    page.locator("[data-clear-filters]").click()
    expect(page.locator("#tal-module")).to_have_value("")
    expect(page.locator("#tal-stage")).to_have_value("")
    expect(page.locator("#tal-adv")).to_be_visible()

    # 筛选收起后的摘要回显与点击重开
    page.locator("#tal-status").select_option("done")
    expect(page.locator("#tal-status")).to_have_value("done")
    page.locator("#tal-adv-toggle").click()
    expect(page.locator("#tal-adv")).not_to_be_visible()
    expect(page.locator(".filter-summary")).to_contain_text("状态：已完成")
    assert visible_keys(page) == [k2]
    page.locator(".filter-summary").click()
    expect(page.locator("#tal-adv")).to_be_visible()
    page.locator("[data-clear-filters]").click()

    # 六种排序中的关键排序精确断言
    page.locator("#tal-sort").select_option("due-desc")
    assert visible_keys(page) == [k1, k2, k3]
    page.locator("#tal-sort").select_option("status")
    assert visible_keys(page) == [k3, k1, k2]
    page.locator("#tal-sort").select_option("created-desc")
    assert visible_keys(page) == [k3, k2, k1]
    page.locator("#tal-sort").select_option("created")
    assert visible_keys(page) == [k1, k2, k3]

    # 分组与排序记忆恢复
    page.locator("#tal-group").click()
    expect(page.locator("#tal-group")).to_have_attribute("aria-pressed", "true")
    expect(page.locator("#tal-sort")).to_have_value("due")
    expect(page.locator('[data-list-group][aria-expanded="true"]')).to_have_count(1)
    groups = page.locator("[data-list-group]")
    expect(groups).to_have_count(2)
    groups.nth(1).click()
    expect(page.locator('[data-list-group][aria-expanded="true"]')).to_have_count(1)
    expect(groups.nth(1)).to_have_attribute("aria-expanded", "true")
    page.locator("#tal-group").click()
    expect(page.locator("#tal-group")).to_have_attribute("aria-pressed", "false")
    expect(page.locator("#tal-sort")).to_have_value("created")

    # 分页加载更多（新增 15 条任务使总数 > 10）
    api: ListApi = s["api"]
    for i in range(15):
        api.post("/api/v2/records", {"kind": "task", "data": {
            "title": f"分页补充任务{i:02d}", "detail": "详情", "status": "todo", "owner": "张三",
            "module_id": s["m1"]["id"], "stage_id": s["s1"]["id"],
            "due_date": _iso(10 + i), "plan_start": _iso(1),
        }})
    page.reload()
    page.locator("#kw-all").click()
    expect(page.locator("#tal-count")).to_contain_text("已显示 10 / 18 项", timeout=15000)
    assert len(visible_keys(page)) == 10
    expect(page.locator("#tal-more")).to_be_visible()
    page.locator("#tal-more").click()
    expect(page.locator("#tal-count")).to_contain_text("已显示 18 / 18 项")
    expect(page.locator("#tal-more")).not_to_be_visible()

    # 底部新增带入当前筛选模块/阶段
    page.locator("#tal-adv-toggle").click()
    expect(page.locator("#tal-adv")).to_be_visible()
    page.locator("#tal-module").select_option(str(s["m1"]["id"]))
    page.locator("#tal-stage").select_option(str(s["s2"]["id"]))
    page.locator("#tal-add").click()
    expect(page.locator("#workspace #tk-title")).to_be_visible()
    expect(page.locator("#tk-module")).to_have_value(str(s["m1"]["id"]))
    expect(page.locator("#tk-stage")).to_have_value(str(s["s2"]["id"]))


def test_risk_list_filters_and_back_state_preserved(list_env, list_page) -> None:
    s = list_env
    page = list_page
    page.goto(s["base"] + "/")
    page.locator("#risk-all").click()

    expect(page.locator("#workspace h2#ws-title")).to_have_text("全部风险")
    expect(page.locator("#rl-sort")).to_have_value("status")
    rk1, rk2 = f"risk:{s['r1']['id']}", f"risk:{s['r2']['id']}"
    assert visible_keys(page) == [rk1, rk2]

    r1_date = page.locator(f'[data-list-key="{rk1}"] .record-date')
    expect(r1_date).to_have_class(r"record-date is-overdue")

    page.locator("#rl-adv-toggle").click()
    page.locator("#rl-status").select_option("resolved")
    assert visible_keys(page) == [rk2]
    page.locator("#rl-status").select_option("all")
    page.locator("#rl-module").select_option(str(s["m1"]["id"]))
    assert visible_keys(page) == [rk1]

    # 点开详情后返回列表，保留筛选表单与值
    page.locator(f'[data-list-key="{rk1}"]').click()
    expect(page.locator("[data-ws-back]")).to_be_visible()
    expect(page.locator("[data-ws-back]")).to_contain_text("返回全部风险")
    expect(page.locator('#workspace .record-base[data-mode="read"] [data-read-field="desc"]').last).to_be_visible(timeout=10000)
    page.locator("[data-ws-back]").click()

    expect(page.locator("#workspace h2#ws-title")).to_have_text("全部风险")
    expect(page.locator("#rl-adv")).to_be_visible()
    expect(page.locator("#rl-module")).to_have_value(str(s["m1"]["id"]))
    assert visible_keys(page) == [rk1]
    expect(page.locator(f'[data-list-key="{rk1}"]')).to_have_class("record-row list-row is-selected")


def test_agenda_list_type_and_pending_filters(list_env, list_page) -> None:
    s = list_env
    page = list_page
    page.goto(s["base"] + "/")
    page.locator("#agenda-all").click()

    expect(page.locator("#workspace h2#ws-title")).to_have_text("全部事项")
    expect(page.locator("#fl-sort")).to_have_value("status")
    ak1_early, ak2_done = f"agenda:{s['a1']['id']}", f"agenda:{s['a2']['id']}"
    assert visible_keys(page) == [ak1_early, ak2_done]
    page.locator("#fl-adv-toggle").click()
    expect(page.locator("#fl-type")).to_be_visible()
    expect(page.locator("#fl-pending")).to_be_visible()

    ak1, ak2 = f"agenda:{s['a1']['id']}", f"agenda:{s['a2']['id']}"
    page.locator("#fl-type").select_option("decide")
    assert visible_keys(page) == [ak2]
    page.locator("#fl-type").select_option("all")

    # 打开 #fl-pending 仅看待补录（A2 为已完成未补录）
    page.locator("#fl-pending").check()
    keys = visible_keys(page)
    assert ak2 in keys and ak1 not in keys
    expect(page.locator(f'[data-list-key="{ak2}"]')).to_contain_text("待补录")

    # 状态下拉使用事项状态文案
    options = page.locator("#fl-status option").all_inner_texts()
    assert "待处理" in options and "已完成" in options
    page.locator("[data-clear-filters]").click()
    assert set(visible_keys(page)) == {ak1, ak2}


def test_home_bottom_trio_fills_one_viewport_at_max_scroll(list_env, list_page) -> None:
    s = list_env
    page = list_page
    api: ListApi = s["api"]
    for i in range(20):
        api.post("/api/v2/records", {"kind": "task", "data": {
            "title": f"首屏高度验证任务{i:02d}——用于产生栏内滚动内容的长标题文本",
            "detail": "详情", "status": "todo", "owner": "张三",
            "module_id": s["m1"]["id"], "stage_id": s["s1"]["id"],
            "due_date": _iso(1 + i), "plan_start": _iso(-1),
        }})

    page.goto(s["base"] + "/")
    expect(page.locator(".below-grid > .card")).to_have_count(3)
    page.evaluate("window.scrollTo(0, document.documentElement.scrollHeight)")
    page.wait_for_timeout(150)

    m = page.evaluate("""() => {
      const grid = document.querySelector('.below-grid').getBoundingClientRect();
      const cards = [...document.querySelectorAll('.below-grid > .card')].map(c => {
        const r = c.getBoundingClientRect();
        return { top: r.top, bottom: r.bottom, height: r.height };
      });
      const kw = document.getElementById('keywork-list');
      return {
        innerHeight: window.innerHeight,
        bodyOverflowY: getComputedStyle(document.body).overflowY,
        gridTop: grid.top, gridBottom: grid.bottom, gridHeight: grid.height,
        cards,
        kwInnerScrollable: kw.scrollHeight > kw.clientHeight + 20,
        kwClient: kw.clientHeight, kwScroll: kw.scrollHeight,
      };
    }""")
    assert m["bodyOverflowY"] != "hidden"
    assert abs(m["gridTop"] - 16) <= 1, m
    assert abs(m["gridBottom"] - (m["innerHeight"] - 16)) <= 1, m
    for c in m["cards"]:
        assert c["top"] >= 15 and c["bottom"] <= m["innerHeight"] - 15, m
    assert max(c["height"] for c in m["cards"]) - min(c["height"] for c in m["cards"]) <= 1
    assert m["kwInnerScrollable"], m

    page.evaluate("window.scrollTo(0, 0)")
    assert page.evaluate("window.scrollY") == 0
    kw = page.locator("#keywork-list")
    kw.evaluate("el => el.scrollTop = 120")
    assert kw.evaluate("el => el.scrollTop") > 80


def test_batch_classify_unassigned_risks(list_env, list_page):
    api = list_env["api"]
    risk = api.post("/api/v2/records", {"kind": "risk", "data": {
        "title": "待归类风险", "desc": "归类检查", "status": "open",
    }})
    page = list_page
    page.goto(api.base + "/")
    page.locator("#risk-all").click()
    page.locator("#rl-adv-toggle").click()
    page.locator("#rl-module").select_option("unknown")
    page.get_by_role("button", name="批量归类").click()
    page.locator(f'[data-list-key="risk:{risk["id"]}"]').click()
    page.get_by_label("目标模块和阶段").select_option(str(list_env["s1"]["id"]))
    page.get_by_role("button", name="归类 1 项").click()
    expect(page.locator("#rl-list")).not_to_contain_text("待归类风险")
    saved = api.client.get(f'/api/v2/records/risk/{risk["id"]}').json()["data"]
    assert saved["stage_id"] == list_env["s1"]["id"]
