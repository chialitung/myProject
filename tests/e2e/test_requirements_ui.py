"""2.0 需求管理恢复 1.0 布局与交互的真实后端 E2E。"""

from __future__ import annotations

import re
import time
import uuid

import httpx
import pytest
from playwright.sync_api import expect


class ReqSeedApi:
    def __init__(self, base_url: str) -> None:
        self.base = base_url
        self.client = httpx.Client(base_url=base_url, trust_env=False, timeout=20.0)
        sess = self.client.get("/api/v2/session").json()["data"]
        self.csrf = sess["csrf_token"]
        self.rev = int(sess.get("revision") or 0)
        self.client.headers.update({
            "X-CSRF-Token": self.csrf, "X-Requested-With": "XMLHttpRequest", "Origin": self.base,
        })

    def post(self, path: str, body: dict, match: bool = False) -> dict:
        headers = {"Idempotency-Key": uuid.uuid4().hex}
        if match:
            headers["If-Match"] = f'"rev-{self.rev}"'
        r = self.client.post(path, json=body, headers=headers)
        payload = r.json()
        if isinstance(payload.get("revision"), int):
            self.rev = payload["revision"]
        assert r.status_code in (200, 201), f"{path} -> {r.status_code}: {payload}"
        return payload["data"]


@pytest.fixture
def req_seed(server):
    api = ReqSeedApi(server["base_url"])
    mod = api.post("/api/v2/modules", {"name": f"需求UI模块{uuid.uuid4().hex[:5]}"})
    items = []
    existing_links = api.client.get("/api/v2/requirements").json()["data"]["links"]
    for title, st, ver, person in [
        ("批量导出评审记录", "review", "", "产品部"),
        ("移动审批支持离线", "scheduled", "V3.5", "销售部"),
        ("旧报表入口下线", "discarded", "", "运维部"),
    ]:
        item = {
            "id": "R" + uuid.uuid4().hex[:10].upper(), "title": title, "requester": person,
            "proposed_at": "2026-12-20", "description": "背景与验收说明", "status": st,
            "version": ver, "reason": "功能合并" if st == "discarded" else "", "module_id": mod["id"],
        }
        api.post("/api/v2/requirements/save", {"item": item, "links": existing_links, "create": True}, match=True)
        items.append(item)
    return {"api": api, "module": mod, "items": items}


def _assert_req_drawer_chrome(page, viewport_w: int) -> None:
    page.wait_for_timeout(250)
    drawer = page.get_by_test_id("req-drawer")
    expect(drawer).to_be_visible()
    box = drawer.bounding_box()
    # The stable scrollbar gutter is outside the fixed-position layout area.
    assert page.evaluate("window.innerWidth") == viewport_w
    layout_width = page.evaluate("document.documentElement.getBoundingClientRect().width")
    assert box and abs(box["width"] - min(720, layout_width)) <= 1, box
    assert abs(box["x"] + box["width"] - layout_width) <= 1, box

    m = drawer.evaluate(
        """el => {
          const header = el.querySelector('.ui-drawer-header');
          const closeBtn = header.querySelector('.ui-close-btn');
          const h2 = header.querySelector('h2#dt');
          const body = el.querySelector('.scroll');
          const footer = el.querySelector('.req-drawer-footer');
          const saveBtn = footer.querySelector('#save');
          const hcs = getComputedStyle(h2);
          const fcs = getComputedStyle(footer);
          const hcsHeader = getComputedStyle(header);
          return {
            closeFirst: header.firstElementChild === closeBtn,
            closeTestId: closeBtn.getAttribute('data-testid'),
            closeBeforeTitle: (closeBtn.compareDocumentPosition(h2) & Node.DOCUMENT_POSITION_FOLLOWING) !== 0,
            h2Font: hcs.fontSize, h2Line: hcs.lineHeight,
            headerMinH: parseFloat(hcsHeader.minHeight), headerPadL: hcsHeader.paddingLeft,
            footerMinH: parseFloat(fcs.minHeight), footerWrap: fcs.flexWrap,
            footerPadT: fcs.paddingTop, footerPadL: fcs.paddingLeft, footerGap: fcs.columnGap,
            footerOutsideBody: !body.contains(footer),
            saveLast: footer.lastElementChild === saveBtn,
            cancelBeforeSave: saveBtn.previousElementSibling.textContent === '取消',
            bodyAboveFooter: body.getBoundingClientRect().bottom <= footer.getBoundingClientRect().top + 1,
          };
        }"""
    )
    assert m["closeFirst"] and m["closeTestId"] == "req-drawer-close" and m["closeBeforeTitle"], m
    assert (m["h2Font"], m["h2Line"]) == ("16px", "24px"), m
    assert m["headerMinH"] >= 60 and m["headerPadL"] == "20px", m
    assert m["footerMinH"] >= 64 and m["footerWrap"] == "nowrap", m
    assert m["footerPadT"] == "12px" and m["footerPadL"] == "20px" and m["footerGap"] == "8px", m
    assert m["footerOutsideBody"] and m["saveLast"] and m["cancelBeforeSave"] and m["bodyAboveFooter"], m
    assert page.evaluate("() => document.documentElement.scrollWidth <= window.innerWidth")

    non_occluded = page.evaluate(
        """() => {
          const drawer = document.querySelector('[data-testid="req-drawer"]');
          const body = drawer.querySelector('.scroll');
          body.scrollTop = body.scrollHeight;
          const fields = Array.from(body.querySelectorAll('input, select, button')).filter((el) => el.offsetParent !== null);
          const last = fields[fields.length - 1];
          if (!last) return true;
          last.focus({ preventScroll: false });
          return last.getBoundingClientRect().bottom <= drawer.querySelector('.req-drawer-footer').getBoundingClientRect().top + 1;
        }"""
    )
    assert non_occluded


@pytest.fixture
def req_page(browser, server):
    context = browser.new_context(viewport={"width": 1440, "height": 900}, locale="zh-CN", accept_downloads=True)
    page = context.new_page()
    errors: list[str] = []
    page.on("pageerror", lambda e: errors.append(str(e)))
    try:
        yield page
    finally:
        context.close()
        assert errors == [], f"pageerror: {errors}"


def test_requirements_v1_layout_filters_selection_and_deeplink(req_seed, req_page) -> None:
    page = req_page
    base = req_seed["api"].base
    page.goto(f"{base}/requirements")
    page.locator(".req-v1-page h1").filter(has_text="需求管理").wait_for()
    page.get_by_test_id("req-filter-module").select_option(str(req_seed["module"]["id"]))
    expect(page.locator(".app-shell, .sidebar-nav")).to_have_count(0)
    expect(page.locator("tr.req-item")).to_have_count(3)
    expect(page.get_by_test_id("req-drawer")).to_have_count(0)

    # 状态页签与下拉同步筛选
    tabs = page.locator("#tabs button")
    expect(tabs).to_have_count(5)
    tabs.nth(2).click()
    expect(page.get_by_test_id("req-filter-status")).to_have_value("deferred")
    expect(page.locator("tr.req-item")).to_have_count(0)
    tabs.nth(1).click()
    expect(page.locator("tr.req-item")).to_have_count(1)
    expect(page.locator("tr.req-item .badge")).to_have_text("待评估")
    tabs.nth(0).click()
    expect(page.locator("tr.req-item")).to_have_count(3)

    # 分组与勾选下载
    page.locator("#group").click()
    expect(page.locator("#group")).to_have_attribute("aria-pressed", "true")
    expect(page.locator("h3.group")).to_have_count(1)
    page.locator('input[aria-label="全选当前结果"]').check()
    expect(page.locator("#selectedCount")).to_have_text("已选 3 条")
    with page.expect_download(timeout=10000) as dl_info:
        page.locator("#download").click()
    assert dl_info.value.suggested_filename.endswith(".csv")

    # 行点击打开抽屉，Escape 关闭，深链 item 直接打开对应抽屉
    page.locator("tr.req-item").first.locator("button.req-title-btn").click()
    expect(page.get_by_test_id("req-drawer")).to_be_visible()
    _assert_req_drawer_chrome(page, 1440)
    page.set_viewport_size({"width": 390, "height": 844})
    _assert_req_drawer_chrome(page, 390)
    page.set_viewport_size({"width": 1440, "height": 900})
    page.keyboard.press("Escape")
    expect(page.get_by_test_id("req-drawer")).to_have_count(0)

    first = req_seed["items"][0]
    page.goto(f"{base}/requirements?item={first['id']}")
    expect(page.get_by_test_id("req-title")).to_have_value(first["title"])
    page.get_by_test_id("req-drawer-close").click()
    expect(page.get_by_test_id("req-drawer")).to_have_count(0)

    page.goto(f"{base}/requirements?req_id={req_seed['items'][1]['id']}")
    expect(page.get_by_test_id("req-title")).to_have_value("移动审批支持离线")



_SYNC_MOTION_OBSERVER = r"""
window.__syncMotion = { enter: [], leave: [] };
const obs = new MutationObserver((records) => {
  for (const r of records) {
    const nodes = r.type === 'childList' ? Array.from(r.addedNodes) : [r.target];
    for (const n of nodes) {
      if (n.nodeType !== 1) continue;
      const els = [];
      if (n.matches && n.matches('.ui-sync-status')) els.push(n);
      if (n.querySelectorAll) els.push(...n.querySelectorAll('.ui-sync-status'));
      for (const el of els) {
        if (el.classList.contains('ui-sync-status-enter-active') || el.classList.contains('ui-sync-status-appear-active')) {
          window.__syncMotion.enter.push({ dur: getComputedStyle(el).transitionDuration });
        }
        if (el.classList.contains('ui-sync-status-leave-active')) {
          window.__syncMotion.leave.push({ dur: getComputedStyle(el).transitionDuration });
        }
      }
    }
  }
});
obs.observe(document, { subtree: true, childList: true, attributes: true, attributeFilter: ['class'] });
"""


def test_requirements_sync_status_pill_contract_motion_and_banner(browser, server) -> None:
    base = server["base_url"]
    context = browser.new_context(viewport={"width": 1440, "height": 900}, locale="zh-CN")
    context.add_init_script(_SYNC_MOTION_OBSERVER)
    page = context.new_page()
    errors: list[str] = []
    page.on("pageerror", lambda e: errors.append(str(e)))
    held: list = []
    pattern = re.compile(r".*/api/v2/requirements(\?.*)?$")

    def hold_get(route):
        if route.request.method == "GET":
            held.append(route)
        else:
            route.fallback()

    page.route(pattern, hold_get)
    try:
        page.goto(f"{base}/requirements")
        sync = page.locator("#sync")
        expect(sync).to_have_text("正在加载…", timeout=15000)
        expect(sync).to_be_visible()
        expect(page.locator(".ui-sync-status-spinner")).to_be_visible()
        expect(page.locator(".ui-sync-status-check")).to_have_count(0)
        page.wait_for_timeout(250)

        style = sync.evaluate(
            """el => {
              const cs = getComputedStyle(el);
              const r = el.getBoundingClientRect();
              const h1Last = document.querySelector('.req-v1-page .heading').lastElementChild;
              return {
                position: cs.position, centerDelta: Math.abs((r.left + r.width / 2) - document.documentElement.getBoundingClientRect().width / 2),
                top: r.top, height: r.height, radius: cs.borderRadius, pl: cs.paddingLeft, pr: cs.paddingRight,
                fontSize: cs.fontSize, pe: cs.pointerEvents, bg: cs.backgroundColor, z: parseInt(cs.zIndex, 10),
                inBody: el.parentElement === document.body, outsideHeading: !el.closest('.heading'),
                role: el.getAttribute('role'), live: el.getAttribute('aria-live'), atomic: el.getAttribute('aria-atomic'),
                backIsLast: h1Last && h1Last.classList.contains('ui-back-link'),
              };
            }"""
        )
        assert style["position"] == "fixed" and style["inBody"] and style["outsideHeading"], style
        assert style["centerDelta"] <= 2 and 0 <= style["top"] <= 20, style
        assert abs(style["height"] - 32) <= 1 and style["radius"] == "999px", style
        assert style["pl"] == "12px" and style["pr"] == "12px" and style["fontSize"] == "13px", style
        assert style["pe"] == "none" and style["bg"] not in ("rgba(0, 0, 0, 0)", "transparent"), style
        assert style["z"] < 1500 and style["role"] == "status" and style["live"] == "polite" and style["atomic"] == "true", style
        assert style["backIsLast"]

        for route in held:
            route.fulfill(
                status=200,
                json={"data": {"items": [], "links": []}, "revision": 1},
                headers={"ETag": '"rev-1"', "Cache-Control": "no-store"},
            )
        page.unroute(pattern, hold_get)
        expect(sync).to_be_hidden(timeout=3000)
        expect(page.locator(".ui-sync-status-check")).to_have_count(0)
        assert "已同步" not in page.locator("#sync").all_inner_texts()

        page.get_by_test_id("req-new-btn").click()
        expect(page.get_by_test_id("req-drawer")).to_be_visible()
        page.get_by_test_id("req-drawer-close").click()
        motion = page.evaluate("() => window.__syncMotion")
        assert motion["enter"] and all("0.2s" in m["dur"] for m in motion["enter"]), motion
        assert motion["leave"] and all("0.2s" in m["dur"] for m in motion["leave"]), motion
    finally:
        context.close()
    assert errors == [], errors

    banner_ctx = browser.new_context(viewport={"width": 1440, "height": 900}, locale="zh-CN")
    banner_page = banner_ctx.new_page()
    held_banner: list = []
    banner_pattern = re.compile(r".*/api/v2/requirements(\?.*)?$")

    def hold_banner_get(route):
        if route.request.method == "GET":
            held_banner.append(route)
        else:
            route.fallback()

    banner_page.route(banner_pattern, hold_banner_get)
    banner_page.route(
        "**/api/v2/environment",
        lambda route: route.fulfill(
            status=200,
            json={"data": {
                "environment": "test", "label": "测试环境", "switchable": False,
                "active_db": "test.sqlite3", "production_db": "board.sqlite3",
                "test_db": "test.sqlite3", "test_db_exists": True,
            }},
        ),
    )
    try:
        banner_page.goto(f"{base}/requirements")
        banner = banner_page.get_by_test_id("global-test-banner")
        banner.wait_for()
        pill = banner_page.locator("#sync")
        expect(pill).to_be_visible(timeout=15000)
        expect(pill).to_have_text("正在加载…")
        b_box = banner.bounding_box()
        p_box = pill.bounding_box()
        assert p_box["y"] >= b_box["y"] + b_box["height"] - 1, (b_box, p_box)
        assert abs(p_box["x"] + p_box["width"] / 2 - banner_page.evaluate("document.documentElement.getBoundingClientRect().width") / 2) <= 2, p_box
        for r in held_banner:
            r.fulfill(status=200, json={"data": {"items": [], "links": []}, "revision": 1})
    finally:
        banner_ctx.close()


def test_requirements_sync_status_reduced_motion(browser, server) -> None:
    base = server["base_url"]
    context = browser.new_context(
        viewport={"width": 1440, "height": 900}, locale="zh-CN", reduced_motion="reduce",
    )
    context.add_init_script(_SYNC_MOTION_OBSERVER)
    page = context.new_page()
    errors: list[str] = []
    page.on("pageerror", lambda e: errors.append(str(e)))
    try:
        held_rm: list = []
        rm_pattern = re.compile(r".*/api/v2/requirements(\?.*)?$")

        def hold_rm_get(route):
            if route.request.method == "GET":
                held_rm.append(route)
            else:
                route.fallback()

        page.route(rm_pattern, hold_rm_get)
        page.goto(f"{base}/requirements")
        sync = page.locator("#sync")
        expect(sync).to_be_visible(timeout=15000)
        expect(sync).to_have_text("正在加载…")
        expect(page.locator("html")).to_have_class(re.compile(r"reduce-motion"))
        assert page.locator("html").get_attribute("data-reduced-motion") == "1"
        spinner = page.locator(".ui-sync-status-spinner")
        expect(spinner).to_be_visible()
        assert spinner.evaluate("el => getComputedStyle(el).animationName") == "none"

        deadline = time.monotonic() + 10
        while not held_rm and time.monotonic() < deadline:
            page.wait_for_timeout(100)
        assert held_rm
        page.unroute(rm_pattern, hold_rm_get)
        for r in list(dict.fromkeys(held_rm)):
            try:
                r.fulfill(status=200, json={"data": {"items": [], "links": []}, "revision": 1})
            except Exception:
                pass
        expect(sync).to_be_hidden(timeout=3000)
        motion = page.evaluate("() => window.__syncMotion")
        assert motion["leave"] and all(m["dur"] == "0s" for m in motion["leave"]), motion
        expect(page.locator(".ui-sync-status-check")).to_have_count(0)
        assert page.evaluate("() => document.documentElement.scrollWidth <= window.innerWidth")
    finally:
        context.close()
    assert errors == [], errors


def test_requirements_header_shell_outside_main_and_tabs_actions(req_page, server) -> None:
    page = req_page
    base = server["base_url"]
    for w, h, pad in ((1440, 900, 24), (390, 844, 14)):
        page.set_viewport_size({"width": w, "height": h})
        page.goto(f"{base}/requirements")
        page.locator(".req-v1-page .heading h1").wait_for()
        expected_header_pad = ["24px", "24px", "16px", "24px"] if w > 800 else ["14px", "16px", "12px", "16px"]
        m = page.evaluate(
            """() => {
              const root = document.querySelector('.req-v1-page');
              const shell = root.querySelector(':scope > header.ui-page-header-shell');
              const main = root.querySelector(':scope > main');
              const sr = shell.getBoundingClientRect();
              const scs = getComputedStyle(shell);
              const panel = main.querySelector(':scope > .panel');
              const headerEl = shell.querySelector('.ui-page-header');
              const pcs = getComputedStyle(headerEl);
              const bar = shell.querySelector('.heading');
              const hr = bar.getBoundingClientRect();
              const h1 = bar.querySelector('h1');
              const tr = h1.getBoundingClientRect();
              const hcs = getComputedStyle(h1);
              const bcs = getComputedStyle(bar);
              const icon = bar.querySelector(':scope > .ui-page-header-icon');
              const ir = icon.getBoundingClientRect();
              const svgR = icon.querySelector('svg').getBoundingClientRect();
              const tabsBar = main.querySelector('.req-tabs-bar');
              const tabsNav = tabsBar.querySelector(':scope > nav#tabs');
              const actions = tabsBar.querySelector(':scope > .req-header-actions');
              const addR = actions.lastElementChild.getBoundingClientRect();
              const navR = tabsNav.getBoundingClientRect();
              const actR = actions.getBoundingClientRect();
              return {
                shellOutsideMain: !main.contains(shell) && shell.parentElement === root && shell.contains(headerEl),
                shellSticky: scs.position, shellBorderB: scs.borderBottomWidth,
                shellBg: scs.backgroundColor, shellBlur: scs.backdropFilter,
                headerPadding: [pcs.paddingTop, pcs.paddingRight, pcs.paddingBottom, pcs.paddingLeft],
                iconSize: [ir.width, ir.height], svgSize: [svgR.width, svgR.height],
                iconHidden: icon.getAttribute('aria-hidden'),
                mainChildren: Array.from(bar.children).map((el) => el.tagName),
                lastIsBack: bar.lastElementChild.classList.contains('ui-back-link'),
                noCount: !document.getElementById('count'),
                actionsInTabsBar: actions.parentElement === tabsBar && tabsBar.children[0] === tabsNav,
                actionsOutsideHeader: !shell.contains(tabsBar.querySelector('#add')) && !document.querySelector('.req-ai-link'),
                panelGapFromShell: panel.getBoundingClientRect().top - sr.bottom,
                headingTopInShell: hr.top - sr.top, h1TopInHeading: tr.top - hr.top,
                h1MarginTop: hcs.marginTop, barMarginTop: bcs.marginTop, barMarginBottom: bcs.marginBottom,
                tabFill: getComputedStyle(tabsBar).backgroundColor,
                sides: [...tabsNav.querySelectorAll('.tab-left, .tab-right')].map(el => getComputedStyle(el).backgroundColor),
                paper: getComputedStyle(tabsNav.querySelector('.ui-tab-track')).backgroundColor,
                panelFill: getComputedStyle(panel).backgroundColor,
                tabsSameRow: Math.abs(navR.top - actR.top) <= 4,
                actionsBelowTabs: actR.top >= navR.bottom - 1,
                actionsRightDelta: Math.abs(addR.right - (actR.right - parseFloat(getComputedStyle(actions).paddingRight))),
                scrollW: document.documentElement.scrollWidth, innerW: window.innerWidth,
              };
            }"""
        )
        assert m["shellOutsideMain"] and m["shellSticky"] == "sticky" and m["shellBorderB"] == "1px", (w, m)
        assert m["shellBg"] not in ("rgba(0, 0, 0, 0)", "transparent") and "blur(" in m["shellBlur"], (w, m)
        assert m["headerPadding"] == expected_header_pad, (w, m)
        assert m["iconSize"] == [30, 30] and m["svgSize"] == [18, 18] and m["iconHidden"] == "true", (w, m)
        assert m["mainChildren"] == ["SPAN", "H1", "A"], m
        assert m["lastIsBack"] and m["noCount"] and m["actionsInTabsBar"] and m["actionsOutsideHeader"], m
        assert abs(m["panelGapFromShell"] - 16) <= 1, (w, m)
        assert m["h1MarginTop"] == "0px" and m["barMarginTop"] == "0px" and m["barMarginBottom"] == "0px", (w, m)
        assert abs(m["headingTopInShell"] - pad) <= 1, (w, m)
        assert 0 <= m["h1TopInHeading"] <= 2.5, (w, m)
        assert m["scrollW"] <= m["innerW"], (w, m)
        assert m["sides"] == [m["tabFill"], m["tabFill"]], m
        assert m["paper"] == m["panelFill"] != m["tabFill"], m
        if w > 800:
            assert m["tabsSameRow"] and m["actionsRightDelta"] <= 1.5, m
        else:
            assert m["actionsBelowTabs"] and m["actionsRightDelta"] <= 1.5, m

    fixed_ok, top_css, sh_before, sh_after = page.evaluate(
        """() => {
          const sync = document.querySelector('#sync');
          const before = document.documentElement.scrollHeight;
          const fixed = !sync || getComputedStyle(sync).position === 'fixed';
          const top = sync ? sync.getBoundingClientRect().top : -1;
          if (sync) sync.remove();
          return [fixed, top, before, document.documentElement.scrollHeight];
        }"""
    )
    assert fixed_ok and 0 <= top_css <= 20 and sh_before == sh_after, (top_css, sh_before, sh_after)
