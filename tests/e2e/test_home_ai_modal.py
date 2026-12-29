"""首页独立资料导入与本地文件预览。"""

from __future__ import annotations

import uuid

import httpx
from playwright.sync_api import expect


def test_home_opens_import_page(browser, server) -> None:
    base = server["base_url"]
    client = httpx.Client(base_url=base, trust_env=False, timeout=20.0)
    sess = client.get("/api/v2/session").json()["data"]
    r = client.post(
        "/api/v2/modules",
        json={"name": f"导入模块{uuid.uuid4().hex[:5]}"},
        headers={"X-CSRF-Token": sess["csrf_token"], "X-Requested-With": "XMLHttpRequest", "Origin": base, "Idempotency-Key": uuid.uuid4().hex},
    )
    assert r.status_code in (200, 201), r.text

    context = browser.new_context(viewport={"width": 1440, "height": 900}, locale="zh-CN")
    page = context.new_page()
    errors: list[str] = []
    page.on("pageerror", lambda e: errors.append(str(e)))
    try:
        page.goto(base + "/")
        page.locator("#doc-management-trigger").hover()
        expect(page.locator("#ai-material")).to_be_visible()
        page.locator("#ai-material").click()

        expect(page).to_have_url(base + "/ai/material")
        expect(page.locator("h1")).to_have_text("资料导入")
        body = page.get_by_test_id("material-text")
        body.fill("导入测试文本")
        page.locator(".ui-back-link").click()
        page.locator("#doc-management-trigger").hover()
        page.locator("#ai-material").click()
        expect(body).to_have_value("导入测试文本")
        upload = page.get_by_test_id("material-file-input")
        upload.set_input_files({"name": "bad.docx", "mimeType": "application/octet-stream", "buffer": b"bad"})
        expect(page.get_by_test_id("material-error")).to_contain_text("无法读取")
        expect(body).to_have_value("导入测试文本")
        upload.set_input_files({"name": "summary.md", "mimeType": "text/markdown", "buffer": "# 周报".encode()})
        expect(body).to_have_value("# 周报")
        from io import BytesIO
        from zipfile import ZipFile
        doc = BytesIO()
        with ZipFile(doc, "w") as z:
            z.writestr("word/document.xml", '<w:document xmlns:w="urn:test"><w:p><w:t>工作进展</w:t></w:p></w:document>')
        upload.set_input_files({"name": "report.docx", "mimeType": "application/octet-stream", "buffer": doc.getvalue()})
        expect(body).to_have_value("工作进展")
        for width in (390, 1024, 1440):
            page.set_viewport_size({"width": width, "height": 800})
            assert page.evaluate("document.documentElement.scrollWidth <= innerWidth + 1")
        assert errors == [], f"pageerror: {errors}"
    finally:
        context.close()
