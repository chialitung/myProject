from __future__ import annotations

import re
import urllib.parse
from pathlib import Path

from playwright.sync_api import Page, expect


def _rec_param(url: str) -> str | None:
    values = urllib.parse.parse_qs(urllib.parse.urlparse(url).query).get("rec")
    return values[0] if values else None


def _assert_clean_errors(runtime_errors: dict[str, list[str]]) -> None:
    assert runtime_errors["pageerror"] == [], runtime_errors
    non_network_console = [
        text
        for text in runtime_errors["console"]
        if "favicon" not in text.lower() and "Failed to load resource" not in text
    ]
    assert non_network_console == [], non_network_console


def test_shell_sidebar_tree_and_theme_persist(server, page, runtime_errors) -> None:
    base = server["base_url"]
    page.goto(base + "/gantt")
    page.locator(".sidebar-nav").get_by_text("星河研发项目").wait_for()
    page.locator(".sidebar-nav").get_by_text("核心研发", exact=True).wait_for()
    page.locator(".sidebar-nav").get_by_text("开发阶段", exact=True).wait_for()
    expect(page.locator(".sidebar-nav .module-row")).to_have_count(2)
    expect(page.locator(".sidebar-nav .module-row").filter(has_text="核心研发").locator(".nav-count")).to_have_text("8")

    assert page.locator("html").get_attribute("data-theme") == "jade"
    page.get_by_test_id("theme-toggle").click()
    assert page.locator("html").get_attribute("data-theme") == "cranberry"
    page.reload()
    page.locator(".sidebar-nav").get_by_text("星河研发项目").wait_for()
    assert page.locator("html").get_attribute("data-theme") == "cranberry"
    page.get_by_test_id("theme-toggle").click()
    assert page.locator("html").get_attribute("data-theme") == "jade"
    page.get_by_test_id("theme-toggle").click()
    assert page.locator("html").get_attribute("data-theme") == "cranberry"

    page.get_by_role("button", name="折叠导航").click()
    assert page.evaluate("localStorage.getItem('tm2.sidebar.collapsed')") == "1"
    page.reload()
    page.locator(".app-shell.is-collapsed").wait_for()
    assert page.locator("html").get_attribute("data-theme") == "cranberry"

    expect(page.locator(".view-segments [role='tablist']")).to_have_count(0)
    expect(page.locator(".view-segments a[aria-current='page']")).to_have_count(1)
    expect(page.locator(".palette-trigger kbd")).to_have_text("Ctrl K")

    page.emulate_media(color_scheme="dark")
    expect(page.locator("html")).to_have_attribute("data-theme", "cranberry-dark")
    page.emulate_media(color_scheme="light")
    expect(page.locator("html")).to_have_attribute("data-theme", "cranberry")

    page.set_viewport_size({"width": 700, "height": 800})
    sidebar = page.locator("#shell-sidebar")
    expect(sidebar).to_have_attribute("inert", "")
    menu_btn = page.locator(".mobile-menu-btn")
    expect(menu_btn).to_have_attribute("aria-controls", "shell-sidebar")
    expect(menu_btn).to_have_attribute("aria-expanded", "false")
    topbar = page.locator(".shell-topbar")
    app_main = page.locator(".app-main")
    expect(topbar).not_to_have_attribute("inert", "")
    expect(app_main).not_to_have_attribute("inert", "")
    menu_btn.click()
    expect(menu_btn).to_have_attribute("aria-expanded", "true")
    expect(sidebar).not_to_have_attribute("inert", "")
    expect(topbar).to_have_attribute("inert", "")
    expect(app_main).to_have_attribute("inert", "")
    page.keyboard.press("Tab")
    assert page.evaluate("document.querySelector('#shell-sidebar').contains(document.activeElement)")
    page.keyboard.press("Escape")
    expect(menu_btn).to_have_attribute("aria-expanded", "false")
    expect(sidebar).to_have_attribute("inert", "")
    expect(topbar).not_to_have_attribute("inert", "")
    expect(app_main).not_to_have_attribute("inert", "")
    expect(menu_btn).to_be_focused()
    page.set_viewport_size({"width": 1440, "height": 900})
    _assert_clean_errors(runtime_errors)


def test_board_palette_modal_guard(server, page, runtime_errors) -> None:
    page.goto(server["base_url"] + "/board")
    expect(page.get_by_test_id("v1-workspace")).to_be_hidden()
    expect(page.get_by_test_id("v1-workspace")).to_have_attribute("aria-modal", "true")

    page.keyboard.press("Control+k")
    palette = page.get_by_test_id("command-palette")
    palette.wait_for()
    page.keyboard.press("Escape")
    palette.wait_for(state="hidden")

    page.get_by_test_id("kanban-new-btn").click()
    page.get_by_test_id("kanban-create-task").click()
    expect(page.get_by_test_id("v1-workspace")).to_be_visible()
    page.keyboard.press("Control+k")
    expect(palette).to_have_count(0)
    assert page.locator('[role="dialog"]:visible').count() == 1

    page.keyboard.press("Escape")
    expect(page.get_by_test_id("v1-workspace")).to_be_hidden()

    page.keyboard.press("Control+k")
    palette.wait_for()
    page.keyboard.press("Escape")
    palette.wait_for(state="hidden")
    _assert_clean_errors(runtime_errors)


def test_shell_test_banner_shares_viewport_height(server, page) -> None:
    page.route("**/api/v2/environment", lambda route: route.fulfill(
        status=200,
        json={"data": {
            "environment": "test", "label": "测试环境", "switchable": True,
            "active_db": "test.sqlite3", "production_db": "board.sqlite3",
            "test_db": "test.sqlite3", "test_db_exists": True,
        }},
    ))
    page.goto(server["base_url"] + "/gantt")
    page.get_by_test_id("global-test-banner").wait_for()
    page.locator(".app-shell").wait_for()
    assert page.evaluate("document.documentElement.scrollHeight <= innerHeight")
    shell = page.locator(".app-shell").bounding_box()
    banner = page.get_by_test_id("global-test-banner").bounding_box()
    assert shell["height"] + banner["height"] <= 901


def test_command_palette_search_drawer_and_escape(server, page, runtime_errors) -> None:
    page.goto(server["base_url"] + "/gantt")
    page.locator(".app-main h1").wait_for()

    page.keyboard.press("Control+k")
    palette = page.get_by_test_id("command-palette")
    palette.wait_for()
    search_input = page.get_by_label("搜索记录或命令")
    expect(search_input).to_be_focused()
    search_input.press_sequentially("开发", delay=30)

    option = palette.get_by_role("option").filter(has_text="开发任务看板壳层")
    option.wait_for()
    page.keyboard.press("ArrowDown")
    page.keyboard.press("Enter")

    page.wait_for_function("() => new URLSearchParams(location.search).get('rec') === 'task:1'")
    assert _rec_param(page.url) == "task:1"
    assert "rec=task:1" in page.url
    drawer = page.locator('[data-endpoint="task:1"]')
    drawer.wait_for()
    drawer.get_by_text("开发任务看板壳层").first.wait_for()
    expect(page.locator(".record-drawer")).to_have_count(1)
    palette.wait_for(state="hidden")

    page.keyboard.press("Escape")
    page.locator(".record-drawer").wait_for(state="detached")
    assert _rec_param(page.url) is None

    page.keyboard.press("Control+k")
    palette.wait_for()
    expect(search_input).to_be_focused()
    page.keyboard.press("Escape")
    palette.wait_for(state="hidden")
    expect(page.locator("[data-palette-trigger]")).to_be_focused()

    page.evaluate("document.activeElement?.blur()")
    page.keyboard.press("Control+k")
    palette.wait_for()
    page.keyboard.press("Escape")
    palette.wait_for(state="hidden")
    expect(page.locator("[data-palette-trigger]")).to_be_focused()
    _assert_clean_errors(runtime_errors)


def test_drawer_stack_two_layers_go_back_and_esc(server, page, runtime_errors) -> None:
    base = server["base_url"]
    page.goto(base + "/gantt?rec=task:1")
    first = page.locator('[data-endpoint="task:1"]')
    first.wait_for()
    first.get_by_text("开发任务看板壳层").first.wait_for()

    first.locator('[data-open-ref="risk:2"]').click()
    page.wait_for_function("() => new URLSearchParams(location.search).get('rec') === 'task:1,risk:2'")
    expect(page.locator(".record-drawer")).to_have_count(2)
    second = page.locator('[data-endpoint="risk:2"]')
    expect(second).to_be_focused()
    assert "drawer-panel--stacked-under" not in (second.get_attribute("class") or "")
    assert "drawer-panel--stacked-under" in (first.get_attribute("class") or "")
    assert "0.985" in first.evaluate("el => getComputedStyle(el).transform") or first.evaluate(
        "el => getComputedStyle(el).transform !== 'none'"
    )

    page.go_back()
    page.wait_for_function("() => new URLSearchParams(location.search).get('rec') === 'task:1'")
    expect(page.locator(".record-drawer")).to_have_count(1)

    first.locator('[data-open-ref="risk:2"]').click()
    page.wait_for_function("() => new URLSearchParams(location.search).get('rec') === 'task:1,risk:2'")
    page.keyboard.press("Escape")
    page.wait_for_function("() => new URLSearchParams(location.search).get('rec') === 'task:1'")
    expect(page.locator(".record-drawer")).to_have_count(1)
    _assert_clean_errors(runtime_errors)


def test_routes_render_and_dev_components(server, page, runtime_errors) -> None:
    base = server["base_url"]
    routes = [
        ("/board", "工作看板"),
        ("/gantt", "甘特"),
        ("/settings", "配置"),
        ("/requirements", "需求管理"),
        ("/reports", "周报"),
        ("/dev/components", "基础组件七态"),
    ]
    for path, heading in routes:
        page.goto(base + path)
        page.locator("h1", has_text=heading).first.wait_for()
        assert page.get_by_test_id("bootstrap-error").count() == 0
    for path in ("/table", "/graph", "/dashboard"):
        page.goto(base + path)
        page.get_by_text("页面不存在").wait_for()
        assert page.get_by_test_id("bootstrap-error").count() == 0
    page.goto(base + "/board")
    expect(page.locator("main.board-standalone-body")).to_have_count(1)
    page.goto(base + "/")
    page.locator("section.gantt-wrap").wait_for()
    assert page.locator("button.stat").count() == 5
    assert page.get_by_test_id("bootstrap-error").count() == 0
    _assert_clean_errors(runtime_errors)


def test_rich_text_lazy_chunk_and_editing(server, page, runtime_errors) -> None:
    page.goto(server["base_url"] + "/gantt?rec=task:1")
    first = page.locator('[data-endpoint="task:1"]')
    first.get_by_text("开发任务看板壳层").first.wait_for()

    loaded_before = page.evaluate(
        "() => performance.getEntriesByType('resource').map((e) => e.name).filter((n) => /RichTextEditor-.*\\.js/.test(n))"
    )
    assert loaded_before == []

    first.get_by_role("button", name="编辑").click()
    detail_box = first.get_by_test_id("form-detail")
    detail_box.locator('[data-testid="rich-text-editor"]').wait_for()
    prose = detail_box.locator(".ProseMirror")
    prose.wait_for()
    detail_box.get_by_role("button", name="加粗").click()
    prose.click()
    page.keyboard.type("E2E富文本编辑")
    prose.get_by_text("E2E富文本编辑").wait_for()

    loaded_after = page.evaluate(
        "() => performance.getEntriesByType('resource').map((e) => e.name).filter((n) => /RichTextEditor-.*\\.js/.test(n))"
    )
    assert len(loaded_after) >= 1
    _assert_clean_errors(runtime_errors)


def _mock_kanban_cards(page: Page) -> None:
    items = [
        {
            "id": 3, "kind": "task", "title": "供应商替代方案", "status": "todo",
            "module_id": 2, "owner": "赵工", "due_date": "2027-01-10", "revision": 7,
        },
        {
            "id": 1, "kind": "task", "title": "开发任务看板壳层", "status": "doing",
            "module_id": 1, "owner": "林工", "due_date": "2026-12-30", "revision": 7,
        },
    ]

    def handle_list(route):
        query = urllib.parse.parse_qs(urllib.parse.urlparse(route.request.url).query)
        statuses = set((query.get("status", [""])[0]).split(","))
        filtered = [i for i in items if not statuses or i["status"] in statuses]
        route.fulfill(
            status=200,
            json={"data": {"items": filtered, "page": {"has_more": False, "next_cursor": None}}, "revision": 7},
        )

    page.route(re.compile(r".*/api/v2/records(\?.*)?$"), handle_list)

    def handle_patch(route):
        if route.request.method == "PATCH":
            import json as _json
            match = re.search(r"/api/v2/records/([^/?]+)/(\d+)", route.request.url)
            key_id = int(match.group(2))
            body = route.request.post_data_json or {}
            changes = body.get("changes", body)
            updated = None
            for item in items:
                if item["id"] == key_id:
                    item.update(changes)
                    item["revision"] = 8
                    updated = dict(item)
            route.fulfill(
                status=200,
                json={"data": {"item": updated or {"id": key_id, **changes}}, "revision": 8},
            )
            return
        route.fallback()

    page.route(re.compile(r".*/api/v2/records/[^/?]+/\d+.*"), handle_patch)


def test_board_back_link_close_and_card_keyboard_focus(server, page, runtime_errors) -> None:
    _mock_kanban_cards(page)
    page.goto(server["base_url"] + "/board")
    first_card = page.locator('.kanban-card[data-card-key="task:3"]')
    first_card.wait_for()

    back = page.locator(".kanban-title-row .ui-back-link.board-back")
    expect(back).to_be_visible()
    expect(back).to_contain_text("返回")
    assert urllib.parse.urlparse(back.get_attribute("href") or "").path == "/"
    back_box = back.bounding_box()
    title_row_box = page.locator(".kanban-title-row").bounding_box()
    assert abs(back_box["height"] - 32) <= 1
    assert abs((back_box["x"] + back_box["width"]) - (title_row_box["x"] + title_row_box["width"])) <= 2
    svg_box = back.locator("svg").bounding_box()
    assert abs(svg_box["width"] - 16) <= 1 and abs(svg_box["height"] - 16) <= 1
    assert page.evaluate(
        """() => {
          const row = document.querySelector('.kanban-title-row');
          return row.querySelector('h1').compareDocumentPosition(row.querySelector('.ui-back-link')) & Node.DOCUMENT_POSITION_FOLLOWING;
        }"""
    )

    assert first_card.get_attribute("role") is None
    assert first_card.get_attribute("tabindex") == "-1"
    open_btn = first_card.locator("button.card-open")
    expect(open_btn).to_be_visible()

    open_btn.focus()
    page.keyboard.press("Enter")
    page.locator(".record-drawer").first.wait_for()
    page.keyboard.press("Escape")
    page.locator(".record-drawer").wait_for(state="detached")
    page.wait_for_function(
        "() => document.activeElement && document.activeElement.closest('[data-card-key]')?.getAttribute('data-card-key') === 'task:3'"
    )

    open_btn = first_card.locator("button.card-open")
    open_btn.focus()
    page.keyboard.press("Space")
    page.locator(".record-drawer").first.wait_for()
    page.keyboard.press("Escape")
    page.locator(".record-drawer").wait_for(state="detached")
    page.wait_for_function(
        "() => document.activeElement && document.activeElement.closest('[data-card-key]')?.getAttribute('data-card-key') === 'task:3'"
    )

    # Remove all cards: focus falls back to kanban-new when no palette trigger exists on /board.
    open_btn = first_card.locator("button.card-open")
    open_btn.focus()
    page.keyboard.press("Enter")
    page.locator(".record-drawer").first.wait_for()
    page.evaluate("() => document.querySelectorAll('[data-card-key]').forEach((el) => el.remove())")
    page.keyboard.press("Escape")
    page.locator(".record-drawer").wait_for(state="detached")
    has_palette = page.locator("[data-palette-trigger]").count() > 0
    if has_palette:
        expect(page.locator("[data-palette-trigger]").first).to_be_focused()
    else:
        expect(page.get_by_test_id("kanban-new-btn")).to_be_focused()
    _assert_clean_errors(runtime_errors)


def test_board_drag_move_and_responsive_toolbar_and_editor_axe(server, page, runtime_errors) -> None:
    _mock_kanban_cards(page)
    base = server["base_url"]
    page.set_viewport_size({"width": 1440, "height": 900})
    page.goto(base + "/board")
    first_card = page.locator('.kanban-card[data-card-key="task:3"]')
    first_card.wait_for()

    expect(first_card.locator("select.card-move-select")).to_have_count(0)
    expect(first_card).to_have_attribute("draggable", "true")
    first_card.drag_to(page.locator('[data-column-key="doing"] .kanban-drop-zone'))
    page.locator('[data-column-key="doing"] .kanban-card[data-card-key="task:3"]').wait_for()

    for w, h in ((1440, 900), (1280, 800), (1024, 768), (800, 600)):
        page.set_viewport_size({"width": w, "height": h})
        page.wait_for_timeout(120)
        assert page.evaluate("() => document.documentElement.scrollWidth <= window.innerWidth")
        expect(page.get_by_test_id("board-search")).to_be_visible()
        expect(page.get_by_test_id("kanban-new-btn")).to_be_visible()
        expect(page.locator(".ui-back-link.board-back")).to_be_visible()
        if w > 1024:
            expect(page.locator(".kanban-filters [data-testid='kanban-date-from']")).to_be_visible()
            expect(page.get_by_test_id("kanban-filter-btn")).to_have_count(0)
        else:
            expect(page.get_by_test_id("kanban-filter-btn")).to_be_visible()
            filter_btn = page.get_by_test_id("kanban-filter-btn")
            filter_btn.click()
            panel = page.locator(".ui-popover-panel")
            panel.wait_for(state="visible")
            date_from = panel.get_by_test_id("kanban-date-from")
            expect(date_from).to_be_visible()
            box = date_from.bounding_box()
            assert box["x"] >= 0 and box["x"] + box["width"] <= w
            expect(panel.get_by_role("switch", name="隐藏归档")).to_be_visible()
            page.keyboard.press("Escape")
            panel.wait_for(state="hidden")
            expect(filter_btn).to_be_focused()

    page.set_viewport_size({"width": 1440, "height": 900})
    page.get_by_test_id("kanban-new-btn").click()
    page.get_by_test_id("kanban-create-task").click()
    editor = page.get_by_test_id("v1-workspace")
    expect(editor).to_be_visible()
    expect(editor.locator("#tk-detail")).to_be_visible()

    page.wait_for_timeout(250)
    close_btn = editor.locator(".board-create-header .ui-close-btn")
    expect(close_btn).to_have_attribute("aria-label", "关闭")
    cbox = close_btn.bounding_box()
    assert abs(cbox["width"] - 28) <= 1 and abs(cbox["height"] - 28) <= 1, cbox
    csvg = close_btn.locator("svg").bounding_box()
    assert abs(csvg["width"] - 16) <= 1 and abs(csvg["height"] - 16) <= 1

    chrome = editor.evaluate(
        """el => {
          const header = el.querySelector('.ui-drawer-header');
          const body = el.querySelector('.ui-drawer-body');
          const footer = el.querySelector('.ui-drawer-footer');
          const h2 = header.querySelector('h2#ws-title');
          const cs = getComputedStyle(h2);
          const fcs = getComputedStyle(footer);
          const br = body.getBoundingClientRect();
          const fr = footer.getBoundingClientRect();
          return {
            closeFirst: header.firstElementChild === header.querySelector('.ui-close-btn'),
            titleAfterClose: header.querySelector('.ui-close-btn').compareDocumentPosition(h2) & Node.DOCUMENT_POSITION_FOLLOWING,
            h1Count: el.querySelectorAll('h1').length,
            titleSize: cs.fontSize, titleLine: cs.lineHeight,
            innerHeaderCount: el.querySelectorAll('.record-editor .dr-head').length,
            footerFixedChild: footer.parentElement === el,
            footerOutsideBody: !body.contains(footer),
            bodyAboveFooter: br.bottom <= fr.top + 1,
            footerMinH: fcs.minHeight, footerWrap: fcs.flexWrap,
            footerPadL: fcs.paddingLeft, footerGap: fcs.columnGap,
            saveInFooter: footer.contains(el.querySelector('[data-ws-save]')) && footer.lastElementChild.id === 'tk-save',
            footerH: fr.height,
          };
        }"""
    )
    assert chrome["closeFirst"] and chrome["titleAfterClose"], chrome
    assert chrome["h1Count"] == 0 and chrome["innerHeaderCount"] == 0, chrome
    assert (chrome["titleSize"], chrome["titleLine"]) == ("16px", "24px"), chrome
    assert chrome["footerFixedChild"] and chrome["footerOutsideBody"] and chrome["bodyAboveFooter"], chrome
    assert chrome["footerWrap"] == "nowrap" and float(chrome["footerMinH"][:-2]) >= 64, chrome
    assert chrome["footerPadL"] == "20px" and chrome["footerGap"] == "8px" and chrome["footerH"] >= 63, chrome
    assert chrome["saveInFooter"], chrome

    last_input = editor.locator(".board-create-body .dr-scroll input:visible").last
    last_input.scroll_into_view_if_needed()
    last_input.focus()
    non_occluded = editor.evaluate(
        """el => {
          const footer = el.querySelector('.ui-drawer-footer').getBoundingClientRect();
          const active = document.activeElement.getBoundingClientRect();
          return active.bottom <= footer.top + 1;
        }"""
    )
    assert non_occluded
    detail_attrs = editor.locator("#tk-detail").evaluate(
        "el => ({ role: el.getAttribute('role'), expanded: el.getAttribute('aria-expanded') })"
    )
    assert detail_attrs == {"role": "textbox", "expanded": None}, detail_attrs
    for selector in ('button[data-md="ordered"]', 'button[data-md="bullet"]'):
        btn = editor.locator(selector).first
        assert btn.inner_text() in btn.get_attribute("aria-label")

    axe_path = Path(__file__).resolve().parents[2] / "web" / "node_modules" / "axe-core" / "axe.min.js"
    page.evaluate(axe_path.read_text(encoding="utf-8"))
    violations = page.evaluate(
        """async () => {
          const r = await window.axe.run(document.querySelector('[data-testid="v1-workspace"]'), {
            runOnly: { type: 'rule', values: ['aria-allowed-attr', 'heading-order', 'label-content-name-mismatch'] },
            resultTypes: ['violations'],
          });
          return r.violations;
        }"""
    )
    assert violations == [], violations
    _assert_clean_errors(runtime_errors)


_STANDALONE_BACK_CASES = [
    ("/board", ".kanban-title-row", "工作看板"),
    ("/settings", ".settings-header-inner", "配置中心"),
    ("/requirements", ".req-v1-page .heading", "需求管理"),
    ("/reports", ".rep-titlebar", "周报中心"),
]


def _css_vars_resolved(page: Page) -> dict:
    return page.evaluate(
        """() => {
          const probe = document.createElement('span');
          probe.style.color = 'var(--primary)';
          probe.style.backgroundColor = 'var(--accent-soft)';
          probe.style.borderRadius = 'var(--radius-sm)';
          probe.style.outlineColor = 'var(--surface)';
          probe.style.borderColor = 'var(--line)';
          document.body.appendChild(probe);
          const cs = getComputedStyle(probe);
          const out = { primary: cs.color, accent: cs.backgroundColor, radius: cs.borderRadius, surface: cs.outlineColor, line: cs.borderColor };
          probe.remove();
          return out;
        }"""
    )


def test_standalone_pages_back_link_contract(server, page, runtime_errors) -> None:
    base = server["base_url"]
    viewports = [(1440, 900), (1280, 800), (1024, 768), (800, 600), (390, 844)]
    for path, bar_sel, heading in _STANDALONE_BACK_CASES:
        if path == "/settings":
            def handle_env(route):
                if route.request.method == "GET":
                    route.fulfill(
                        status=200,
                        json={"data": {
                            "environment": "production", "label": "生产环境", "switchable": True,
                            "active_db": "board.sqlite3", "production_db": "board.sqlite3",
                            "test_db": "test.sqlite3", "test_db_exists": True,
                        }},
                    )
                else:
                    route.fallback()

            page.route("**/api/v2/environment", handle_env)
        page.set_viewport_size({"width": 1440, "height": 900})
        page.goto(base + path)
        bar = page.locator(bar_sel)
        bar.wait_for()
        back = bar.locator("a.ui-back-link")
        expect(back).to_have_count(1)
        expect(back).to_be_visible()
        expect(back).to_have_text("返回")
        assert back.get_attribute("href") == "/"
        expect(bar.locator("h1")).to_contain_text(heading)
        assert page.locator("#back-to-board").count() == 0
        assert page.locator(".rep-back-link").count() == 0

        assert bar.evaluate(
            "el => el.lastElementChild === el.querySelector('.ui-back-link')"
        )
        assert bar.evaluate(
            """el => {
              const h1 = el.querySelector('h1');
              const link = el.querySelector('.ui-back-link');
              return (h1.compareDocumentPosition(link) & Node.DOCUMENT_POSITION_FOLLOWING) !== 0;
            }"""
        )
        if path == "/settings":
            env_switch = page.locator("#environment-switch")
            expect(env_switch).to_be_visible()
            assert env_switch.evaluate(
                "el => (el.compareDocumentPosition(el.parentElement.querySelector('.ui-back-link')) & Node.DOCUMENT_POSITION_FOLLOWING) !== 0"
            )
            expect(page.get_by_test_id("env-btn-test")).to_be_enabled()
            page.get_by_test_id("env-btn-test").click()
            expect(page.get_by_test_id("settings-env-confirm-btn")).to_be_visible()
            page.get_by_role("button", name="取消", exact=True).click()
            expect(page.get_by_test_id("settings-env-confirm-btn")).to_have_count(0)
        if path == "/requirements":
            expect(page.locator(".req-tabs-bar .req-header-actions > #add")).to_be_visible()
            assert page.locator(".req-ai-link").count() == 0
            assert page.get_by_role("link", name="资料导入", exact=True).count() == 0
            assert page.locator(".ui-page-header-main #add").count() == 0
            assert page.locator("#count").count() == 0
            expect(page.locator("#sync")).to_be_visible()

        expected = _css_vars_resolved(page)
        svg = back.locator("svg")
        assert svg.get_attribute("stroke-width") == "2"
        svg_box = svg.bounding_box()
        assert abs(svg_box["width"] - 16) <= 0.5 and abs(svg_box["height"] - 16) <= 0.5

        base_style = back.evaluate(
            """el => {
              const cs = getComputedStyle(el);
              return {
                height: el.getBoundingClientRect().height,
                bg: cs.backgroundColor, color: cs.color, radius: cs.borderRadius,
                borderWidth: cs.borderWidth, borderColor: cs.borderColor, boxSizing: cs.boxSizing,
                pl: cs.paddingLeft, pr: cs.paddingRight, td: cs.textDecorationLine,
                transition: cs.transitionDuration, fontSize: parseFloat(cs.fontSize),
              };
            }"""
        )
        assert abs(base_style["height"] - 32) <= 0.5, base_style
        assert base_style["bg"] == expected["surface"], base_style
        assert base_style["borderWidth"] == "1px" and base_style["borderColor"] == expected["line"], base_style
        assert base_style["boxSizing"] == "border-box", base_style
        assert base_style["color"] == expected["primary"], base_style
        assert base_style["radius"] == expected["radius"], base_style
        assert base_style["pl"] == "8px" and base_style["pr"] == "8px", base_style
        assert base_style["td"] == "none", base_style
        assert 13 <= base_style["fontSize"] <= 14, base_style
        assert set(base_style["transition"].split(", ")) == {"0.15s"}, base_style

        back.hover()
        page.wait_for_timeout(200)
        hover_style = back.evaluate(
            "el => ({ bg: getComputedStyle(el).backgroundColor, td: getComputedStyle(el).textDecorationLine })"
        )
        assert hover_style["bg"] == expected["accent"], hover_style
        assert hover_style["td"] == "none", hover_style
        hover_svg_x = svg.evaluate("el => new DOMMatrixReadOnly(getComputedStyle(el).transform).m41")
        assert abs(hover_svg_x + 2) <= 0.1, hover_svg_x

        page.mouse.move(0, 0)
        page.keyboard.press("Tab")
        back.focus()
        focus_style = back.evaluate(
            """el => {
              const cs = getComputedStyle(el);
              return {
                fv: el.matches(':focus-visible'), w: cs.outlineWidth,
                s: cs.outlineStyle, off: cs.outlineOffset,
              };
            }"""
        )
        assert focus_style["fv"] is True, focus_style
        assert focus_style["w"] == "2px" and focus_style["off"] == "2px" and focus_style["s"] == "solid", focus_style

        for w, h in viewports:
            page.set_viewport_size({"width": w, "height": h})
            page.wait_for_timeout(80)
            expect(back).to_be_visible()
            metrics = page.evaluate(
                """sel => {
                  const bar = document.querySelector(sel);
                  const link = bar.querySelector('.ui-back-link');
                  const h1 = bar.querySelector('h1');
                  const b = link.getBoundingClientRect();
                  const r = bar.getBoundingClientRect();
                  const t = h1.getBoundingClientRect();
                  return {
                    backRight: b.right, barRight: r.right, docScrollW: document.documentElement.scrollWidth,
                    innerW: window.innerWidth, backLeft: b.left,
                    sameRow: Math.abs(b.top - t.top) < 4,
                    centerDelta: Math.abs((b.top + b.height / 2) - (t.top + t.height / 2)),
                    shellLeft: bar.closest('.ui-page-header-shell').getBoundingClientRect().left,
                    shellWidth: bar.closest('.ui-page-header-shell').getBoundingClientRect().width,
                    rootW: document.documentElement.getBoundingClientRect().width,
                    shellPos: getComputedStyle(bar.closest('.ui-page-header-shell')).position,
                    iconOk: (() => { const i = bar.querySelector('.ui-page-header-icon'); return !!i && i.getAttribute('aria-hidden') === 'true' && Math.abs(i.getBoundingClientRect().width - 30) <= 1; })(),
                  };
                }""",
                bar_sel,
            )
            assert abs(metrics["backRight"] - metrics["barRight"]) <= 2.5, (path, w, metrics)
            assert metrics["backLeft"] >= 0, (path, w, metrics)
            assert metrics["docScrollW"] <= metrics["innerW"], (path, w, metrics)
            assert abs(metrics["shellLeft"]) <= 1 and abs(metrics["shellWidth"] - metrics["rootW"]) <= 1, (path, w, metrics)
            assert metrics["shellPos"] == "sticky" and metrics["iconOk"], (path, w, metrics)
            if w >= 1024:
                assert metrics["sameRow"] and metrics["centerDelta"] <= 2, (path, w, metrics)

        page.set_viewport_size({"width": 1440, "height": 900})
        if path == "/settings":
            page.unroute("**/api/v2/environment")
    _assert_clean_errors(runtime_errors)


def test_four_pages_header_horizontal_geometry_aligned(server, page) -> None:
    base = server["base_url"]
    page.route("**/api/v2/environment", lambda route: route.fulfill(
        status=200,
        json={"data": {
            "environment": "production", "label": "生产环境", "switchable": True,
            "active_db": "board.sqlite3", "production_db": "board.sqlite3",
            "test_db": "test.sqlite3", "test_db_exists": True,
        }} if route.request.method == "GET" else route.fallback(),
    ))
    for w, h, pad_x in ((1440, 900, 24), (390, 844, 16)):
        page.set_viewport_size({"width": w, "height": h})
        coords = []
        for path, bar_sel, _heading in _STANDALONE_BACK_CASES:
            page.goto(base + path)
            bar = page.locator(bar_sel)
            bar.wait_for()
            if path == "/board":
                expect(page.locator('[data-testid="kanban-view"]')).to_have_attribute("data-loading", "false", timeout=15000)
            m = page.evaluate(
                """(sel) => {
                  const bar = document.querySelector(sel);
                  const header = bar.closest('.ui-page-header');
                  const hr = header.getBoundingClientRect();
                  const i = bar.querySelector('.ui-page-header-icon').getBoundingClientRect();
                  const t = bar.querySelector('h1').getBoundingClientRect();
                  const b = bar.querySelector('.ui-back-link').getBoundingClientRect();
                  const wide = Array.from(document.querySelectorAll('body *'))
                    .filter((el) => { const r = el.getBoundingClientRect(); return r.width > 0 && r.right > window.innerWidth + 1; })
                    .slice(0, 6).map((el) => el.tagName + '.' + String(el.className).split(' ')[0] + ':' + Math.round(el.getBoundingClientRect().right));
                  return { iconX: i.x, h1X: t.x, backRight: b.right, headerLeft: hr.left, headerW: hr.width, docW: document.documentElement.getBoundingClientRect().width, scrollW: document.documentElement.scrollWidth, wide };
                }""",
                bar_sel,
            )
            assert abs(m["headerLeft"]) <= 1 and abs(m["headerW"] - m["docW"]) <= 1, (path, w, m)
            assert abs(m["iconX"] - pad_x) <= 1 and abs(m["backRight"] - (m["docW"] - pad_x)) <= 1, (path, w, m)
            assert m["scrollW"] <= w, (path, w, m)
            coords.append((m["iconX"], m["h1X"], m["backRight"]))
        for idx in range(3):
            vals = [c[idx] for c in coords]
            assert max(vals) - min(vals) <= 1, (w, idx, coords)


def test_standalone_pages_back_link_navigates_home(server, page) -> None:
    base = server["base_url"]
    for path, bar_sel, _heading in _STANDALONE_BACK_CASES:
        page.goto(base + path)
        back = page.locator(bar_sel).locator("a.ui-back-link")
        back.wait_for()
        back.click()
        page.wait_for_function("() => location.pathname === '/'")
        assert urllib.parse.urlparse(page.url).path == "/"


def test_content_title_row_unified_geometry(server, page) -> None:
    base = server["base_url"]
    cases = [
        ("/board", ".kanban-title-row", [".group-switch", ".ui-back-link"]),
        ("/requirements", ".req-v1-page .heading", [".ui-back-link"]),
        ("/reports", ".rep-titlebar", [".ui-back-link"]),
    ]
    tops_by_page = {}
    for path, bar_sel, control_sels in cases:
        tops_by_page[path] = {}
        adjacent_sels: list[str] = []
        page.set_viewport_size({"width": 1440, "height": 900})
        page.goto(base + path)
        bar = page.locator(bar_sel)
        bar.wait_for()

        for w, h in ((1440, 900), (1280, 800), (1024, 768)):
            page.set_viewport_size({"width": w, "height": h})
            page.wait_for_timeout(80)
            m = page.evaluate(
                """(barSel) => {
                  const bar = document.querySelector(barSel);
                  const r = bar.getBoundingClientRect();
                  const cs = getComputedStyle(bar);
                  const h1 = bar.querySelector('h1');
                  const hr = h1.getBoundingClientRect();
                  const hcs = getComputedStyle(h1);
                  return {
                    barH: r.height, barTop: r.top, h1CenterY: hr.top + hr.height / 2,
                    minH: cs.minHeight, align: cs.alignItems, colGap: cs.columnGap, rowGap: cs.rowGap,
                    padT: cs.paddingTop, padL: cs.paddingLeft,
                    h1Font: hcs.fontSize, h1Line: hcs.lineHeight, h1Weight: hcs.fontWeight, h1Margin: hcs.margin,
                    h1CenterDelta: Math.abs((hr.top + hr.height / 2) - (r.top + r.height / 2)),
                  };
                }""",
                bar_sel,
            )
            assert abs(m["barH"] - 32) <= 1, (path, w, m)
            assert m["minH"] == "32px" and m["align"] == "center", (path, w, m)
            assert m["colGap"] == "8px" and m["rowGap"] == "4px", (path, w, m)
            assert m["padT"] == "0px" and m["padL"] == "0px", (path, w, m)
            assert (m["h1Font"], m["h1Line"], m["h1Weight"]) == ("20px", "28px", "600"), (path, w, m)
            assert m["h1Margin"] == "0px" and m["h1CenterDelta"] <= 1.5, (path, w, m)
            tops_by_page[path][w] = (m["barTop"], m["h1CenterY"])

            centers = []
            boxes = []
            for sel in control_sels:
                ctl = bar.locator(sel).first
                expect(ctl).to_be_visible()
                box = ctl.bounding_box()
                assert abs(box["height"] - 32) <= 1, (path, w, sel, box)
                boxes.append(box)
            bar_box = bar.bounding_box()
            centers = [b["y"] + b["height"] / 2 for b in boxes]
            bar_center = bar_box["y"] + bar_box["height"] / 2
            assert all(abs(c - bar_center) <= 1.5 for c in centers), (path, w, boxes)
            adj_boxes = [bar.locator(sel).first.bounding_box() for sel in adjacent_sels]
            for prev, nxt in zip(adj_boxes, adj_boxes[1:]):
                assert abs((nxt["x"] - (prev["x"] + prev["width"])) - 8) <= 1.5, (path, w, adj_boxes)
            back_pad = bar.locator(".ui-back-link").evaluate("el => [getComputedStyle(el).paddingLeft, getComputedStyle(el).paddingRight]")
            assert back_pad == ["8px", "8px"], (path, w, back_pad)

        page.set_viewport_size({"width": 390, "height": 844})
        page.wait_for_timeout(80)
        narrow = page.evaluate(
            """(barSel) => {
              const bar = document.querySelector(barSel);
              const r = bar.getBoundingClientRect();
              const cs = getComputedStyle(bar);
              const kids = Array.from(bar.children).filter((el) => !el.classList.contains('ui-back-link') && el.getBoundingClientRect().height > 0);
              const items = kids.map((el) => {
                const b = el.getBoundingClientRect();
                return { top: b.top, bottom: b.bottom, cy: b.top + b.height / 2, h: b.height };
              }).sort((a, b) => a.cy - b.cy);
              const rows = [];
              for (const it of items) {
                const last = rows[rows.length - 1];
                if (!last || Math.abs(it.cy - last.cy) > 3) rows.push({ cy: it.cy, top: it.top, bottom: it.bottom });
                else { last.top = Math.min(last.top, it.top); last.bottom = Math.max(last.bottom, it.bottom); last.cy = (last.cy + it.cy) / 2; }
              }
              const back = bar.querySelector('.ui-back-link').getBoundingClientRect();
              const gaps = rows.slice(1).map((row, i) => row.top - rows[i].bottom);
              return {
                barH: r.height, barTop: r.top,
                h1CenterY: (() => { const hr = bar.querySelector('h1').getBoundingClientRect(); return hr.top + hr.height / 2; })(),
                rowGap: cs.rowGap, heights: rows.map((row) => row.bottom - row.top), gaps,
                lastChildIsBack: bar.lastElementChild.classList.contains('ui-back-link'),
                backRightDelta: Math.abs(back.right - r.right),
                backTopBarDelta: Math.abs(back.top - r.top),
                backTopH1Delta: Math.abs(back.top - bar.querySelector('h1').getBoundingClientRect().top),
                lastRowIndex: rows.length - 1,
                backRowIdx: rows.findIndex((row) => Math.abs(back.top - row.top) < 4),
                scrollW: document.documentElement.scrollWidth, innerW: window.innerWidth,
              };
            }""",
            bar_sel,
        )
        assert narrow["rowGap"] == "4px" and narrow["lastChildIsBack"], (path, narrow)
        assert all(29 <= rh <= 33 for rh in narrow["heights"]), (path, narrow)
        assert all(abs(g - 4) <= 1.5 for g in narrow["gaps"]), (path, narrow)
        assert narrow["backTopBarDelta"] <= 1 and narrow["backTopH1Delta"] <= 4 and narrow["backRightDelta"] <= 2, (path, narrow)
        assert narrow["scrollW"] <= narrow["innerW"], (path, narrow)
        for sel in control_sels:
            expect(bar.locator(sel).first).to_be_visible()
        tops_by_page[path][390] = (narrow["barTop"], narrow["h1CenterY"])

    for w in (1440, 1280, 1024, 390):
        expected_top = 24 if w > 800 else 14
        for path, _, _ in cases:
            bar_top, h1_cy = tops_by_page[path][w]
            assert abs(bar_top - expected_top) <= 1, (path, w, bar_top, expected_top)
        cy_values = [tops_by_page[path][w][1] for path, _, _ in cases]
        assert max(cy_values) - min(cy_values) <= 1.5, (w, cy_values)


def test_content_title_row_top_offset_below_test_banner(browser, server) -> None:
    base = server["base_url"]
    context = browser.new_context(viewport={"width": 1440, "height": 900}, locale="zh-CN")
    context.route(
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
        p = context.new_page()
        for path, bar_sel in (
            ("/board", ".kanban-title-row"),
            ("/requirements", ".req-v1-page .heading"),
            ("/reports", ".rep-titlebar"),
        ):
            for w, h, expected in ((1440, 900, 24), (800, 900, 14), (390, 844, 14)):
                p.set_viewport_size({"width": w, "height": h})
                p.goto(base + path)
                banner = p.get_by_test_id("global-test-banner")
                banner.wait_for()
                bar = p.locator(bar_sel)
                bar.wait_for()
                delta = p.evaluate(
                    """(sel) => {
                      const b = document.querySelector('[data-testid="global-test-banner"]').getBoundingClientRect();
                      const r = document.querySelector(sel).getBoundingClientRect();
                      return r.top - b.bottom;
                    }""",
                    bar_sel,
                )
                assert abs(delta - expected) <= 1, (path, w, delta, expected)
    finally:
        context.close()
