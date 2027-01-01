"""Appearance must survive navigation between full-width and workspace views."""
from playwright.sync_api import expect


def test_matte_surfaces_and_light_home(server, page):
    base = server["base_url"]
    page.goto(base + "/")
    page.evaluate("localStorage.setItem('tm2.theme', 'jade-dark')")
    page.emulate_media(color_scheme="dark")
    page.reload()
    expect(page.locator("html")).to_have_attribute("data-theme", "jade-dark")
    assert page.evaluate("localStorage.getItem('tm2.theme')") == "jade"
    page.emulate_media(color_scheme="light")
    expect(page.locator("html")).to_have_attribute("data-theme", "jade")
    expect(page.locator(".appearance-switch")).to_have_count(0)
    expect(page.locator("h1")).to_have_count(1)
    expect(page.locator("#gantt-toggle")).to_have_attribute("aria-label", "图例与工具")
    expect(page.locator(".stat").first).to_have_css("backdrop-filter", "none")
    for width in (1440, 1280, 390):
        page.set_viewport_size({"width": width, "height": 900})
        for selector in (".v1-main", ".page-meta", ".below-grid"):
            expect(page.locator(selector)).to_have_css("gap", "16px")
        header = page.locator(".page-meta").bounding_box()
        chart = page.locator(".gantt-wrap").bounding_box()
        assert chart["y"] - (header["y"] + header["height"]) == 16
        assert page.locator(".below-grid").bounding_box()["y"] - (chart["y"] + chart["height"]) == 16
    page.set_viewport_size({"width": 1440, "height": 900})
    for selector, alpha, blur in [
        (".stats", 0.78, 28), (".gantt-scroll", 0.85, 24), (".below-grid > .card", 0.82, 28),
    ]:
        panels = page.locator(selector)
        expect(panels).to_have_count(3 if selector.startswith(".below-grid") else 1)
        for panel in panels.all():
            expect(panel).to_have_css("backdrop-filter", f"blur({blur}px) saturate(1.2)")
            assert panel.evaluate("el => getComputedStyle(el).backgroundColor").endswith(f"/ {alpha})")
    expect(page.locator(".gantt-wrap")).to_have_css("background-color", "rgba(0, 0, 0, 0)")
    expect(page.locator("#gantt")).to_have_css("background-color", "rgba(0, 0, 0, 0)")
    toolbar = page.locator(".board-tools")
    expect(toolbar).to_have_css("backdrop-filter", "none")
    assert "blur(30px)" in toolbar.evaluate("el => getComputedStyle(el, '::before').backdropFilter")
    page.locator("#gantt-toggle").click()
    expect(page.locator("#gantt-actions")).to_be_visible()
    expect(page.locator("#gantt-actions")).to_have_css("backdrop-filter", "blur(30px) saturate(1.2)")
    page.goto(base + "/gantt")
    expect(page.locator(".sidebar-nav")).to_have_css("background-color", "rgba(255, 255, 255, 0.58)")
    expect(page.locator(".gantt-scroll")).to_have_css("backdrop-filter", "none")
    ticks = page.locator(".gantt-tick").first
    expect(ticks).to_be_visible()
    assert ticks.bounding_box()["y"] == page.locator(".gantt-head-tree").bounding_box()["y"]
    trigger = page.get_by_test_id("save-view-btn")
    trigger.click()
    dialog = page.get_by_role("dialog", name="保存当前视图")
    expect(dialog).to_be_visible()
    page.keyboard.press("Control+k")
    expect(page.get_by_test_id("command-palette")).to_have_count(0)
    assert page.locator('[role="dialog"]').count() == 1
    assert "blur(32px)" in dialog.evaluate("el => getComputedStyle(el).backdropFilter")
    expect(dialog.locator(".ui-dialog-body")).to_have_css("backdrop-filter", "none")
    expect(dialog.locator("input")).to_have_css("background-color", "rgb(255, 255, 255)")
    page.keyboard.press("Escape")
    expect(dialog).to_be_hidden()
    expect(trigger).to_be_focused()
    page.set_viewport_size({"width": 390, "height": 844})
    expect(page.locator(".gantt-head-tree")).to_have_css("width", "164px")
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")


def test_home_background_preference(server, page):
    base = server["base_url"]
    page.goto(base + "/")
    photo = page.locator(".home-wallpaper")
    expect(photo).to_be_visible()
    page.wait_for_function("document.querySelector('.home-wallpaper')?.naturalWidth > 0")
    original = photo.get_attribute("src")
    assert "earth-horizon" in original
    page.goto(base + "/settings?tab=appearance")
    mode = page.get_by_role("combobox", name="首页背景")
    mode.select_option("berry")
    page.goto(base + "/")
    expect(photo).to_be_visible()
    assert "berry-gradient" in photo.get_attribute("src")
    expect(photo).not_to_have_class("home-wallpaper horizon")
    page.goto(base + "/settings?tab=appearance")
    expect(mode).to_have_value("berry")
    mode.select_option("plain")
    page.goto(base + "/")
    expect(page.locator(".stats")).to_be_visible()
    expect(photo).to_have_count(0)
    page.goto(base + "/settings?tab=appearance")
    picker = page.locator(".wallpaper input[type=file]")
    picker.set_input_files({"name": "bad.png", "mimeType": "image/png", "buffer": b"bad"})
    expect(page.locator(".wallpaper [role=alert]")).to_contain_text("无法读取")
    expect(mode).to_have_value("plain")
    sample = page.locator(".preview").screenshot()
    picker.set_input_files({"name": "sample.png", "mimeType": "image/png", "buffer": sample})
    expect(mode).to_have_value("custom")
    page.get_by_role("slider", name="背景模糊").press("ArrowRight")
    page.goto(base + "/")
    expect(photo).to_be_visible()
    assert photo.get_attribute("src").startswith("data:image/png;base64,")
    expect(photo).to_have_css("filter", "blur(2px) saturate(0.72)")
    page.goto(base + "/settings?tab=appearance")
    page.get_by_role("button", name="移除自定义图片").click()
    expect(mode).to_have_value("earth")
    page.goto(base + "/")
    expect(photo).to_have_attribute("src", original)


def test_settings_glass_header_shell_without_project_label(server, page):
    page.goto(server["base_url"] + "/settings?tab=appearance")
    shell = page.locator("header.settings-header.ui-page-header-shell")
    expect(shell).to_be_visible()
    expect(shell).to_have_css("position", "sticky")
    expect(shell).to_have_css("border-bottom-width", "1px")
    assert "blur(" in shell.evaluate("el => getComputedStyle(el).backdropFilter")
    expect(shell.locator(".ui-page-header-icon.settings-brand-mark")).to_be_visible()
    expect(shell.locator("#environment-switch")).to_be_visible()
    assert page.locator("#settings-project").count() == 0
    box = shell.bounding_box()
    assert page.evaluate("window.innerWidth") == 1440
    assert abs(box["width"] - page.evaluate("document.documentElement.getBoundingClientRect().width")) <= 1


def test_material_controls_sync_and_reset(server, page):
    base = server["base_url"]
    page.goto(base + "/settings?tab=appearance")
    home = page.context.new_page()
    home.goto(base + "/")
    expect(home.locator(".stats")).to_be_visible()
    expect(page.locator("[data-material]")).to_have_count(7)
    for key in ["toolbar", "stats", "timeline", "tasks", "risks", "agenda", "fields"]:
        sliders = page.locator(f'[data-material="{key}"] input')
        sliders.first.fill("65")
        sliders.last.fill("17")
    page.reload()
    expect(page.get_by_role("slider", name="风险不透明度")).to_have_value("65")
    for selector in [".stats", ".gantt-scroll", ".below-grid > .card"]:
        for panel in home.locator(selector).all():
            expect(panel).to_have_css("backdrop-filter", "blur(17px) saturate(1.2)")
            assert panel.evaluate("el => getComputedStyle(el).backgroundColor").endswith("/ 0.65)")
    assert "blur(17px)" in home.locator(".board-tools").evaluate("el => getComputedStyle(el, '::before').backdropFilter")
    page.get_by_role("button", name="重置风险").click()
    expect(home.locator('[aria-labelledby="risk-title"]')).to_have_css("backdrop-filter", "blur(28px) saturate(1.2)")
    expect(home.locator('[aria-labelledby="kw-title"]')).to_have_css("backdrop-filter", "blur(17px) saturate(1.2)")
    page.get_by_role("button", name="导航与浮层").click()
    expect(page.locator("[data-material]")).to_have_count(6)
    for key in ["sidebar", "topbar", "floating", "menu", "dialog", "drawer"]:
        sliders = page.locator(f'[data-material="{key}"] input')
        sliders.first.fill("75")
        sliders.last.fill("12")
    home.locator("#gantt-toggle").click()
    expect(home.locator("#gantt-actions")).to_have_css("backdrop-filter", "blur(12px) saturate(1.2)")
    home.locator("#gantt-toggle").click()
    expect(home.locator("#gantt-actions")).to_be_hidden()
    home.locator("#kw-add").click()
    expect(home.locator("#ws-current")).to_have_css("backdrop-filter", "blur(12px) saturate(1.2)")
    expect(home.locator("#tk-title")).to_have_css("backdrop-filter", "blur(17px)")
    home.goto(base + "/gantt")
    for selector in [".sidebar-nav", ".top-context-bar"]:
        expect(home.locator(selector)).to_have_css("backdrop-filter", "blur(12px) saturate(1.2)")
        expect(home.locator(selector)).to_have_css("background-color", "rgba(255, 255, 255, 0.75)")
    home.get_by_test_id("save-view-btn").click()
    expect(home.locator(".ui-dialog-panel")).to_have_css("backdrop-filter", "blur(12px) saturate(1.2)")
    page.get_by_role("button", name="全部恢复默认").click()
    expect(home.locator(".ui-dialog-panel")).to_have_css("backdrop-filter", "blur(32px) saturate(1.2)")
    assert page.evaluate("localStorage.getItem('tm2.materials')") is None
    page.set_viewport_size({"width": 390, "height": 844})
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
    home.close()
