from __future__ import annotations

import urllib.parse

from playwright.sync_api import expect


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
    _assert_clean_errors(runtime_errors)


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
