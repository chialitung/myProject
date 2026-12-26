"""S-06 / G-06：页面名称单一来源、统一返回文案与真实链接返回行为。"""

from __future__ import annotations

import json
import os
import re
from pathlib import Path
from urllib.parse import urlparse

from playwright.sync_api import expect

ROOT = Path(__file__).resolve().parents[2]
SAVE_DIR = Path(os.environ["TM2_G06_SAVE"]) if os.environ.get("TM2_G06_SAVE") else None

HOME_NAME = "项目进展总览"
HOME_BACK_LABEL = "返回项目进展总览"
SECONDARY_PAGES = [
    ("/board", "工作看板"),
    ("/requirements", "需求管理"),
    ("/reports", "周报中心"),
    ("/settings", "配置中心"),
]


def _write_json(name: str, payload: dict) -> None:
    if SAVE_DIR is None:
        return
    SAVE_DIR.mkdir(parents=True, exist_ok=True)
    (SAVE_DIR / name).write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")


def test_s06a_secondary_pages_back_and_home_without_back(server, page) -> None:
    base = server["base_url"]
    records = []
    for path, expected_h1 in SECONDARY_PAGES:
        page.goto(base + path)
        h1 = page.locator(".ui-page-header-shell h1")
        expect(h1).to_have_count(1)
        expect(h1).to_have_text(expected_h1)
        back = page.locator(".ui-back-link")
        expect(back).to_have_count(1)
        expect(back).to_be_visible()
        text = back.inner_text().strip()
        href = back.get_attribute("href") or ""
        tag = back.evaluate("el => el.tagName")
        records.append({"path": path, "h1": h1.inner_text().strip(), "back_text": text, "href": href, "tag": tag})
        assert h1.inner_text().strip() == expected_h1
        assert text == HOME_BACK_LABEL, f"{path} 返回文案错误: {text!r}"
        assert urlparse(href).path == "/", f"{path} 返回目标错误: {href!r}"
        assert tag == "A"

    page.goto(base + "/")
    page.locator("section.gantt-wrap").wait_for()
    home_back_count = page.locator(".ui-back-link").count()
    assert home_back_count == 0
    _write_json("s06a.json", {"pages": records, "home_back_count": home_back_count, "pass": True})


def test_s06b_names_and_labels_derive_from_single_source(server, page) -> None:
    source = (ROOT / "web/src/components/ui/UiBackLink.vue").read_text(encoding="utf-8")
    assert "返回项目看板" not in source

    base = server["base_url"]
    page.set_viewport_size({"width": 1440, "height": 900})
    page.goto(base + "/dev/components")
    page.locator(".sidebar-nav").wait_for()

    dev_back = page.locator("main .ui-back-link, .app-main .ui-back-link").first
    expect(dev_back).to_be_visible()
    assert dev_back.inner_text().strip() == HOME_BACK_LABEL
    assert urlparse(dev_back.get_attribute("href") or "").path == "/"

    sidebar_home = page.locator('.sidebar-bottom a[href="/"]')
    expect(sidebar_home).to_have_count(1)
    sidebar_label = sidebar_home.locator(".nav-label").inner_text().strip()
    sidebar_aria = sidebar_home.get_attribute("aria-label")
    assert sidebar_label == HOME_NAME
    assert sidebar_aria == HOME_NAME

    segment_hrefs = page.locator(".view-segments a.segment-btn").evaluate_all("els => els.map(e => e.getAttribute('href'))")
    segment_texts = page.locator(".view-segments a.segment-btn").evaluate_all("els => els.map(e => e.textContent.trim())")
    home_idx = next(i for i, href in enumerate(segment_hrefs) if (href or "").split("?")[0] == "/")
    assert segment_texts[home_idx] == HOME_NAME
    assert "总览" not in segment_texts and "首页看板" not in segment_texts

    page.keyboard.press("Control+k")
    palette = page.get_by_test_id("command-palette")
    palette.wait_for()
    palette_home = palette.locator('[role="option"]').filter(has_text=HOME_NAME)
    expect(palette_home.first).to_be_visible()
    palette_labels = palette.locator('[role="option"]').evaluate_all("els => els.map(e => e.textContent.trim())")
    page.keyboard.press("Escape")
    palette.wait_for(state="hidden")

    _write_json(
        "s06b.json",
        {
            "ui_back_link_hardcoded_old": "返回项目看板" in source,
            "dev_components_back_text": dev_back.inner_text().strip(),
            "sidebar_home_label": sidebar_label,
            "sidebar_home_aria": sidebar_aria,
            "topbar_segment_texts": segment_texts,
            "palette_home_options": [t for t in palette_labels if HOME_NAME in t],
            "pass": True,
        },
    )


def test_s06c_back_link_real_navigation_and_404(server, page) -> None:
    base = server["base_url"]
    page.goto(base + "/settings")
    back = page.locator(".ui-back-link")
    expect(back).to_be_visible()
    expect(back).to_have_text(HOME_BACK_LABEL)
    assert back.evaluate("el => el.tagName") == "A"
    back.click()

    expect(page).to_have_url(re.compile(r".*/$"))
    page.locator("section.gantt-wrap").wait_for()
    page.go_back()
    expect(page).to_have_url(re.compile(r".*/settings$"))
    expect(page.locator(".ui-page-header-shell h1")).to_have_text("配置中心")

    page.goto(base + "/no-such-page")
    expect(page.get_by_text("页面不存在")).to_be_visible()
    nf_back = page.locator("a.ui-back-link", has_text=HOME_BACK_LABEL)
    expect(nf_back).to_have_count(1)
    expect(nf_back).to_be_visible()
    nf_text = nf_back.inner_text().strip()
    nf_href = nf_back.get_attribute("href") or ""
    assert nf_text == HOME_BACK_LABEL
    assert urlparse(nf_href).path == "/"
    nf_back.click()

    expect(page).to_have_url(re.compile(r".*/$"))
    page.locator("section.gantt-wrap").wait_for()
    page.go_back()
    expect(page).to_have_url(re.compile(r".*/no-such-page$"))
    expect(page.get_by_text("页面不存在")).to_be_visible()

    _write_json(
        "s06c.json",
        {
            "settings_back_tag": "A",
            "settings_go_back_restored": "/settings",
            "not_found_text": nf_text,
            "not_found_href": nf_href,
            "not_found_go_back_restored": "/no-such-page",
            "pass": True,
        },
    )
