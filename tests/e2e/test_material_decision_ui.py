"""AI 资料录入结果待决策 UI 的隔离浏览器 E2E。

- 前端构建输出到 pytest 临时目录，经 Playwright 路由提供，不写 app/static/dist 或 web/dist。
- 后端使用 conftest 的隔离 server（独立临时 DB 子进程）；AI 任务、preview、apply 接口全部按合约 mock。
"""

from __future__ import annotations

import json
import mimetypes
import os
import subprocess
import urllib.parse
from pathlib import Path

import pytest
from playwright.sync_api import Page, expect

ROOT = Path(__file__).resolve().parents[2]
WEB_DIR = ROOT / "web"
NODE_BIN_DIR = Path("/home/chialitung/.workbuddy/binaries/node/versions/22.22.2/bin")
AXE_FILE = WEB_DIR / "node_modules" / "axe-core" / "axe.min.js"
ENV_KEY = "tm2.activeEnvironment"
JOB_ID = "job-review-decision-e2e"


@pytest.fixture(scope="module")
def review_dist(tmp_path_factory: pytest.TempPathFactory) -> Path:
    out_dir = tmp_path_factory.mktemp("material-review-dist")
    node_bin = str(NODE_BIN_DIR / "node") if (NODE_BIN_DIR / "node").is_file() else "node"
    vite_entry = WEB_DIR / "node_modules" / "vite" / "bin" / "vite.js"
    env = os.environ.copy()
    env["PATH"] = f"{NODE_BIN_DIR}:{env.get('PATH', '')}"
    subprocess.run(
        [node_bin, str(vite_entry), "build", str(WEB_DIR), "--outDir", str(out_dir), "--emptyOutDir"],
        cwd=str(ROOT),
        env=env,
        check=True,
        capture_output=True,
        text=True,
        timeout=180,
    )
    return out_dir


def _evidence(text: str, quote: str) -> dict:
    start = text.index(quote)
    return {"quote": quote, "start": start, "end": start + len(quote)}


def _seed_bundle() -> dict:
    quotes = [
        "支付网关联调需在月底前完成",
        "导出报表字段口径需要调整",
        "第三方接口限流可能引发超时",
        "联调排期与版本冻结窗口冲突",
    ]
    source_text = "项目例会材料：\n" + "。\n".join(quotes) + "。\n其他背景说明。"

    def make_cand(cid: str, title: str, kind: str = "task", op: str = "create", status: str = "accepted", **extra) -> dict:
        quote = extra.pop("quote", quotes[0])
        data = {"title": title, "detail": f"{title}的详细说明", "owner": "张三"}
        if kind == "requirement":
            data["statement"] = f"{title}的需求陈述"
        if kind == "risk":
            data["desc"] = f"{title}的风险描述"
        ev = _evidence(source_text, quote)
        return {
            "candidate_id": cid,
            "status": status,
            "kind": kind,
            "title": title,
            "operation": op,
            "origin": extra.pop("origin", "explicit"),
            "default_selected": extra.pop("default_selected", False),
            "data": data,
            "evidence_quote": quote,
            "evidence_start": ev["start"],
            "evidence_end": ev["end"],
            "evidences": [ev],
            "reasons": [{"code": "explicit_fact", "message": "原文明确提及该事项", "severity": "info"}],
            "reason_codes": [],
            **extra,
        }

    special = [
        make_cand("c_new_1", "支付网关月底联调", quote=quotes[0], default_selected=True),
        make_cand("c_new_2", "第三方限流超时风险", kind="risk", status="needs_review", origin="inferred", quote=quotes[2], default_selected=False),
        make_cand("c_upd_1", "调整导出报表口径", kind="requirement", op="update", quote=quotes[1], default_selected=False),
        make_cand("c_link_1", "关联既有联调任务", kind="task", op="link", default_selected=False),
        make_cand("c_blocked", "预览校验未通过的默认项", quote=quotes[3], default_selected=True),
        make_cand("c_quar", "AI 隔离的无效候选", status="rejected", quote=quotes[3], default_selected=False),
    ]
    special[2]["data"]["target_requirement_id"] = "REQ-100"
    bulk = [make_cand(f"bulk-{i:03d}", f"批量跟进事项{i:03d}", quote=quotes[i % 4]) for i in range(134)]
    candidates = special + bulk

    def pv_item(c: dict, idx: int) -> dict:
        is_upd = c["candidate_id"] == "c_upd_1"
        before = {"statement": "导出报表按周统计", "owner": "张三"} if is_upd else {}
        after = {"statement": c["data"].get("statement", ""), "owner": "李四"} if is_upd else dict(c["data"])
        diff = [
            {"field": "statement", "label": "需求陈述", "before": "导出报表按周统计", "after": "导出报表按日统计"},
            {"field": "owner", "label": "负责人", "before": "张三", "after": "李四"},
            {"field": "due_date", "label": "截止日期", "before": None, "after": "2027-01-31"},
        ] if is_upd else [
            {"field": "detail", "label": "描述", "before": c["data"].get("detail", ""), "after": f"整理后：{c['data'].get('detail', '')}"},
            {"field": "owner", "label": "负责人", "before": None, "after": "李四"},
            {"field": "due_date", "label": "截止日期", "before": None, "after": "2027-01-31"},
        ]
        return {
            "candidate_id": c["candidate_id"],
            "kind": c["kind"],
            "operation": c.get("operation", "create"),
            "target": {"kind": "requirement", "id": "REQ-100", "title": "既有导出报表需求"} if is_upd else None,
            "before": before,
            "after": after,
            "diff": diff,
            "existing_relations": [
                {"src": "requirement:REQ-100", "dst": "task:55", "type": "depends_on", "src_label": "既有导出需求", "dst_label": "已有排期任务"},
            ] if is_upd else [],
            "issues": [{"field": "owner", "severity": "warning", "code": "owner_check", "message": "负责人归属建议复核"}] if is_upd else [],
            "duplicates": [{"title": "相似导出需求 REQ-099"}] if is_upd else [],
            "can_apply": c["candidate_id"] != "c_blocked",
        }

    job_relations = [
        {"src": "c_new_1", "dst": "task:9", "type": "depends_on"},
        {"src": "c_upd_1", "dst": "c_new_1", "type": "realizes"},
        {"src": "c_upd_1", "dst": "requirement:REQ-100", "type": "depends_on"},
        {"src": "task:8", "dst": "task:9", "type": "depends_on"},
    ]
    preview_relations = [
        {**job_relations[0], "src_label": "预览新建联调任务", "dst_label": "已有任务 #9", "exists": False},
        {**job_relations[1], "src_label": "预览更新需求", "dst_label": "预览新建联调任务", "exists": False},
        {**job_relations[2], "src_label": "预览更新需求", "dst_label": "需求 REQ-100", "exists": True},
        {**job_relations[3], "src_label": "既有任务 #8", "dst_label": "既有任务 #9", "exists": True},
    ]
    preview_items = [pv_item(c, i) for i, c in enumerate(candidates)]
    job_payload = {
        "job_id": JOB_ID,
        "kind": "ai.material",
        "status": "succeeded",
        "progress": 1,
        "progress_message": "整理完成",
        "error": None,
        "result": {
            "text": source_text,
            "candidates": candidates,
            "rejected_candidates": [],
            "relations": job_relations,
        },
        "candidates": candidates,
        "counts": {"accepted": 136, "needs_review": 1, "rejected": 3, "total": len(candidates)},
        "failed_chunks": [],
        "steps": [],
        "usage": {"settled_calls": 2, "prompt_tokens": 1000, "completion_tokens": 500, "tokens": 1500, "cost_yuan": 0.02},
    }
    return {
        "source_text": source_text,
        "job": job_payload,
        "preview": {"job_id": JOB_ID, "items": preview_items, "relations": preview_relations},
        "candidates": candidates,
    }


def _install_routes(page: Page, dist_dir: Path, bundle: dict, state: dict) -> None:
    index_html = (dist_dir / "index.html").read_text(encoding="utf-8")

    def json_ok(data, revision=7):
        return {"status": 200, "content_type": "application/json", "body": json.dumps({"data": data, "revision": revision}, ensure_ascii=False)}

    def handle_jobs(route):
        route.fulfill(**json_ok({"job_id": state.get("created_job_id", JOB_ID), "status": "queued"}))

    def handle_job_get(route):
        job = state["job_override"] if state.get("job_override") is not None else bundle["job"]
        state["job_polls"] += 1
        route.fulfill(**json_ok(job, state["rev"]))

    def handle_preview(route):
        body = route.request.post_data_json or {}
        state["preview_requests"].append(body)
        selected = body.get("selected")
        if selected is None:
            payload = bundle["preview"]
        else:
            by_id = {it["candidate_id"]: it for it in bundle["preview"]["items"]}
            items = []
            for entry in selected:
                cid = entry.get("candidate_id")
                if cid not in by_id:
                    continue
                item = json.loads(json.dumps(by_id[cid], ensure_ascii=False))
                overrides = entry.get("overrides") or {}
                for d in item["diff"]:
                    if d["field"] in overrides:
                        d["after"] = overrides[d["field"]]
                items.append(item)
            cand_ids = {entry.get("candidate_id") for entry in selected}
            rels = [r for r in bundle["preview"]["relations"] if r["src"] in cand_ids or r["dst"] in cand_ids]
            payload = {"job_id": body.get("job_id", JOB_ID), "items": items, "relations": rels}
        route.fulfill(**json_ok(payload, state["rev"]))

    def handle_decisions(route):
        state["decisions"].extend(route.request.post_data_json["items"])
        route.fulfill(**json_ok({"recorded": True}, state["rev"]))

    def handle_apply(route):
        body = route.request.post_data_json or {}
        state["apply_requests"].append(body)
        call_idx = len(state["apply_requests"])
        results = []
        for i, item in enumerate(body.get("selected", [])):
            cid = item.get("candidate_id")
            ok = call_idx > 1 or i == 0
            results.append({
                "candidate_id": cid,
                "status": "applied" if ok else "failed",
                "kind": "task",
                "id": 700 + i if ok else None,
                "error": None if ok else "模拟字段校验失败",
            })
        state["rev"] += 1
        route.fulfill(**json_ok({
            "job_id": body.get("job_id", JOB_ID),
            "results": results,
            "applied_count": sum(1 for r in results if r["status"] == "applied"),
            "failed_count": sum(1 for r in results if r["status"] != "applied"),
            "relation_results": [],
        }, state["rev"]))

    def handle_env(route):
        route.fulfill(**json_ok({"environment": "test"}))

    page.route("**/api/v2/environment", handle_env)
    page.route("**/api/v2/ai/material/jobs", handle_jobs)
    page.route(f"**/api/v2/ai/jobs/{JOB_ID}*", handle_job_get)
    page.route("**/api/v2/ai/material/review-preview", handle_preview)
    page.route("**/api/v2/ai/material/decisions", handle_decisions)
    page.route("**/api/v2/ai/material/apply", handle_apply)

    def handle_static(route):
        parsed = urllib.parse.urlsplit(route.request.url)
        path = parsed.path
        if path.startswith("/api/"):
            route.fallback()
            return
        if path in ("/ai/material", "/"):
            route.fulfill(status=200, content_type="text/html; charset=utf-8", body=index_html)
            return
        if path.startswith("/assets/"):
            asset = (dist_dir / path.lstrip("/")).resolve()
            assets_root = (dist_dir / "assets").resolve()
            if asset.is_file() and assets_root in asset.parents:
                ctype = mimetypes.guess_type(str(asset))[0] or "application/octet-stream"
                route.fulfill(status=200, content_type=ctype, body=asset.read_bytes())
            else:
                route.fulfill(status=404, body="")
            return
        route.fallback()

    page.route("**/*", handle_static)


def _new_state() -> dict:
    return {
        "rev": 7,
        "job_polls": 0,
        "job_override": None,
        "preview_requests": [],
        "apply_requests": [],
        "decisions": [],
    }


def _no_h_overflow(page: Page) -> None:
    extra = page.evaluate("() => Math.max(document.documentElement.scrollWidth, document.body.scrollWidth) - window.innerWidth")
    assert extra <= 1, f"horizontal overflow: {extra}px"


def _run_axe(page: Page, label: str) -> None:
    assert AXE_FILE.is_file(), "axe.min.js 不存在"
    page.add_script_tag(content=AXE_FILE.read_text(encoding="utf-8"))
    violations = page.evaluate(
        """async () => {
            const r = await window.axe.run(document, { resultTypes: ['violations'] });
            return r.violations.filter(v => v.impact === 'critical' || v.impact === 'serious')
              .map(v => ({ id: v.id, impact: v.impact, help: v.help,
                           targets: v.nodes.slice(0, 4).map(n => n.target) }));
        }"""
    )
    assert violations == [], f"{label} axe violations: {json.dumps(violations, ensure_ascii=False)}"


def _open_started_job(page: Page, base: str, source_text: str) -> None:
    page.goto(base + "/ai/material")
    expect(page.get_by_test_id("material-studio")).to_be_visible(timeout=20000)
    expect(page.get_by_test_id("material-action-bar")).to_have_count(0)
    page.get_by_test_id("material-text").fill(source_text)
    expect(page.get_by_test_id("material-consent")).to_have_count(0)
    expect(page.get_by_test_id("pipeline-version")).to_have_count(0)
    page.get_by_test_id("material-start").click()
    page.get_by_test_id("cancel-analysis").click()
    expect(page.get_by_test_id("material-text")).to_have_value(source_text)
    page.get_by_test_id("material-start").press("Enter")
    page.keyboard.press("Escape")
    expect(page.get_by_test_id("material-start")).to_be_focused()
    page.get_by_test_id("material-start").click()
    with page.expect_request("**/api/v2/ai/material/jobs") as start:
        page.get_by_test_id("confirm-analysis").click()
    assert start.value.post_data_json["allow_external"] is True
    assert start.value.post_data_json["extraction_mode"] == "balanced"
    expect(page.get_by_test_id("review-progress")).to_be_visible(timeout=15000)
    expect(page.locator(".job-progress-card")).to_have_count(0)


def test_material_decision_review_full_desktop_flow(browser, server, review_dist) -> None:
    bundle = _seed_bundle()
    state = _new_state()
    context = browser.new_context(viewport={"width": 1440, "height": 900}, locale="zh-CN")
    context.add_init_script(f"localStorage.setItem('{ENV_KEY}', 'test');")
    page = context.new_page()
    errors: list[str] = []
    page.on("pageerror", lambda e: errors.append(str(e)))
    _install_routes(page, review_dist, bundle, state)
    base = server["base_url"]
    try:
        _open_started_job(page, base, bundle["source_text"])

        total = len(bundle["candidates"])
        expect(page.get_by_test_id("count-pending")).to_have_text(str(total))
        expect(page.get_by_test_id("count-accepted")).to_have_text("0")
        expect(page.get_by_test_id("material-apply")).to_be_disabled()
        expect(page.get_by_test_id("material-action-bar")).not_to_contain_text("失败项保持已采纳可重试")
        expect(page.locator('[data-cid="c_new_1"] [data-kind-badge="task"]')).to_have_text("工作")
        expect(page.get_by_test_id("review-preview-error")).to_have_count(0)
        assert state["preview_requests"] and "selected" not in state["preview_requests"][0]

        # 卡片紧凑且无内嵌表单；按 operation 分组；虚拟滚动只挂载部分 DOM 且 key 唯一
        first_card = page.locator('[data-cid="c_new_1"]')
        expect(first_card.locator("textarea, input[data-field]")).to_have_count(0)
        assert first_card.get_by_test_id("card-summary-line").count() <= 2
        first = first_card.bounding_box()
        second = page.locator('[data-cid="c_new_2"]').bounding_box()
        badge = first_card.locator(".dc-type").bounding_box()
        assert first["height"] >= 150 and first["y"] == second["y"]
        assert second["x"] > first["x"] + first["width"]
        assert badge["width"] == badge["height"] and badge["x"] < first_card.locator(".dc-title").bounding_box()["x"]
        if os.environ.get("MATERIAL_SHOTS"):
            page.screenshot(path=str(Path(os.environ["MATERIAL_SHOTS"]) / "cards.png"))
        rendered_cids = page.locator('[data-testid="material-decision-card"]').evaluate_all("(els) => els.map(e => e.getAttribute('data-cid'))")
        assert 0 < len(rendered_cids) < 50
        assert len(set(rendered_cids)) == len(rendered_cids)

        # 勾选和采纳分开，允许在已采纳与不采纳之间改判。
        for removed in ("select-high-trust", "batch-pending", "decision-pending", "decision-reset", "new-import"):
            expect(page.get_by_test_id(removed)).to_have_count(0)
        first_card.locator(".cand-checkbox").check()
        expect(page.get_by_test_id("count-accepted")).to_have_text("0")
        page.get_by_test_id("batch-reject").click()
        expect(page.get_by_test_id("count-rejected")).to_have_text("1")
        page.get_by_test_id("tab-rejected").click()
        page.get_by_test_id("batch-accept").click()
        expect(page.get_by_test_id("count-accepted")).to_have_text("1")
        page.get_by_test_id("tab-pending").click()
        page.locator('[data-cid="c_new_2"]').get_by_test_id("decision-reject").click()
        page.get_by_test_id("tab-rejected").click()
        page.locator('[data-cid="c_new_2"]').get_by_test_id("decision-accept").click()
        expect(page.get_by_test_id("count-rejected")).to_have_text("0")
        page.get_by_test_id("tab-accepted").click()
        page.locator('[data-cid="c_new_2"]').get_by_test_id("decision-reject").click()
        expect(page.get_by_test_id("count-accepted")).to_have_text("1")
        page.get_by_test_id("tab-all").click()
        page.get_by_test_id("review-search").fill("预览校验未通过的默认项")
        c_blocked = page.locator('[data-cid="c_blocked"]')
        expect(c_blocked).to_be_visible()
        expect(c_blocked).to_have_attribute("data-decision", "pending")
        expect(c_blocked.get_by_test_id("card-warning")).to_have_text("预览校验未通过")
        page.get_by_test_id("review-search").fill("支付网关月底联调")
        c_high = page.locator('[data-cid="c_new_1"]')
        expect(c_high).to_have_attribute("data-decision", "accepted")
        expect(c_high).not_to_contain_text("AI 建议")
        page.get_by_test_id("review-search").fill("")
        page.get_by_test_id("tab-pending").click()

        # 详情抽屉：diff、issues、duplicates、两类关系、证据与 AI 原因，底部接受与 Escape 焦点返回
        page.get_by_test_id("review-search").fill("调整导出报表口径")
        upd_card = page.locator('[data-cid="c_upd_1"]')
        expect(upd_card).to_be_visible()
        expect(upd_card).to_have_attribute("data-operation", "update")
        expect(upd_card.get_by_test_id("card-summary-line")).to_have_count(2)
        detail_btn = upd_card.get_by_test_id("card-detail")
        detail_btn.click()
        drawer = page.locator(".ui-drawer-panel")
        expect(drawer).to_be_visible()
        page.wait_for_timeout(250)
        box = drawer.bounding_box()
        assert box and abs(box["width"] - 720) <= 1
        close_box = drawer.locator(".ui-close-btn").bounding_box()
        title_box = drawer.locator("h2.ui-drawer-title").bounding_box()
        assert close_box and title_box and close_box["x"] < title_box["x"]
        drawer_chrome = drawer.evaluate(
            """el => {
              const header = el.querySelector('.ui-drawer-header');
              const footer = el.querySelector('.ui-drawer-footer');
              const body = el.querySelector('.ui-drawer-body');
              return {
                closeFirst: header.firstElementChild === header.querySelector('.ui-close-btn'),
                footerLast: footer && footer.parentElement === el && !body.contains(footer),
                minH: footer && getComputedStyle(footer).minHeight,
                wrap: footer && getComputedStyle(footer).flexWrap,
              };
            }"""
        )
        assert drawer_chrome["closeFirst"] and drawer_chrome["footerLast"], drawer_chrome
        assert drawer_chrome["minH"] == "64px" and drawer_chrome["wrap"] == "nowrap", drawer_chrome
        expect(drawer.get_by_test_id("drawer-diff-row")).to_have_count(3)
        expect(drawer.get_by_test_id("drawer-issues")).to_contain_text("负责人归属建议复核")
        expect(drawer.get_by_test_id("drawer-duplicates")).to_contain_text("相似导出需求")
        expect(drawer.get_by_test_id("drawer-existing-relations")).to_contain_text("既有导出需求")
        expect(drawer.get_by_test_id("drawer-current-relations")).to_contain_text("本次新增")
        expect(drawer.get_by_test_id("drawer-current-relations")).to_contain_text("已存在")
        expect(drawer.get_by_test_id("drawer-target-fieldset")).to_be_hidden()
        expect(drawer.locator('[data-read-field="statement"]')).to_have_attribute("data-change", "修改")
        expect(drawer.locator('[data-read-field="statement"]')).to_contain_text("导出报表按日统计")
        evidence_button = drawer.get_by_test_id("drawer-evidence-button")
        expect(page.get_by_test_id("drawer-evidence")).to_have_count(0)
        evidence_button.press("Enter")
        expect(page.get_by_test_id("drawer-evidence-locate").first).to_be_focused()
        expect(page.get_by_test_id("drawer-reasons")).to_contain_text("原文明确提及该事项")
        expect(page.get_by_test_id("drawer-evidence")).to_have_count(1)
        if os.environ.get("MATERIAL_SHOTS"):
            page.wait_for_timeout(250)
            page.screenshot(path=str(Path(os.environ["MATERIAL_SHOTS"]) / "read.png"))
        page.keyboard.press("Escape")
        expect(evidence_button).to_be_focused()
        expect(drawer).to_be_visible()
        drawer.locator('[data-read-field="title"]').press("Enter")
        expect(drawer.locator('input[data-field="title"]')).to_be_focused()

        drawer.locator('input[data-field="title"]').fill("调整导出报表口径-人工修订")
        drawer.locator('textarea[data-field="statement"]').fill("导出报表按日统计并保留模块筛选")
        page.wait_for_function(
            """() => {
                const row = document.querySelector('[data-testid="drawer-diff-row"][data-field="statement"]');
                return row && row.textContent.includes('导出报表按日统计并保留模块筛选');
            }""",
            timeout=5000,
        )
        single_reqs = [r for r in state["preview_requests"] if "selected" in r]
        assert single_reqs and single_reqs[-1]["selected"][0]["candidate_id"] == "c_upd_1"
        assert single_reqs[-1]["selected"][0]["overrides"]["statement"] == "导出报表按日统计并保留模块筛选"
        drawer.get_by_test_id("drawer-accept").click()
        expect(drawer).to_have_count(0)

        # Escape 关闭抽屉并把焦点还给触发按钮
        page.get_by_test_id("review-search").fill("")
        focus_card = page.locator('[data-cid="c_blocked"]')
        expect(focus_card).to_be_visible()
        focus_card.get_by_test_id("card-detail").click()
        expect(drawer).to_be_visible()
        page.keyboard.press("Escape")
        expect(drawer).to_have_count(0)
        focused = page.evaluate("() => document.activeElement && document.activeElement.getAttribute('data-testid')")
        assert focused == "card-detail", f"focus not returned: {focused}"

        # 原文证据高亮
        page.get_by_test_id("tab-all").click()
        page.get_by_test_id("review-search").fill("支付网关月底联调")
        expect(page.get_by_test_id("material-highlight-pane")).to_have_count(0)
        expect(c_high).not_to_contain_text("支付网关联调需在月底前完成")
        expect(c_high).not_to_contain_text("关联 2")
        page.get_by_test_id("view-original").press("Enter")
        expect(page.get_by_test_id("material-highlight-pane")).to_contain_text("其他背景说明")
        expect(page.get_by_test_id("evidence-mark")).to_have_count(0)
        page.keyboard.press("Escape")
        expect(page.get_by_test_id("view-original")).to_be_focused()
        c_high.click()
        expect(page.get_by_test_id("drawer-ai-advice")).to_have_text("AI 建议")
        page.get_by_test_id("drawer-evidence-button").click()
        page.get_by_test_id("drawer-evidence-locate").first.click()
        expect(page.get_by_test_id("material-highlight-pane")).to_be_visible()
        expect(page.get_by_test_id("evidence-mark").first).not_to_be_empty()

        page.keyboard.press("Escape")
        expect(drawer).to_have_count(0)

        # 关系确认区使用预览标题和 exists 标签
        rel_panel = page.get_by_test_id("relation-confirm")
        expect(rel_panel).to_contain_text("预览新建联调任务 → 已有任务 #9")
        expect(rel_panel.get_by_test_id("relation-exists-tag").filter(has_text="本次新增")).not_to_have_count(0)
        expect(rel_panel.get_by_test_id("relation-exists-tag").filter(has_text="已存在")).not_to_have_count(0)

        # 不采纳 AI 项存在，搜索验证后清空
        page.get_by_test_id("review-search").fill("AI 隔离的无效候选")
        expect(page.locator('[data-cid="c_quar"]').get_by_test_id("card-warning")).to_contain_text("AI 隔离")
        page.get_by_test_id("review-search").fill("")

        # 局部失败保持 accepted 可重试，成功后单独记 appliedIds 且不重复提交
        page.get_by_test_id("tab-all").click()
        expect(page.get_by_test_id("count-accepted")).to_have_text("2")

        apply_btn = page.get_by_test_id("material-apply")
        apply_btn.click()
        expect(page.get_by_test_id("material-apply-receipt")).to_be_visible(timeout=15000)
        assert any(item["candidate_id"] == "c_new_2" and item["decision"] == "rejected" for item in state["decisions"])
        first_apply_ids = [s["candidate_id"] for s in state["apply_requests"][0]["selected"]]
        assert first_apply_ids == ["c_new_1", "c_upd_1"]
        expect(page.get_by_test_id("count-applied")).to_have_text("1")
        expect(page.get_by_test_id("count-accepted")).to_have_text("2")
        applied_ids_saved = page.evaluate(
            "(key) => JSON.parse(localStorage.getItem(key) || '{}').appliedIds",
            f"tm2.materialReview.test.{JOB_ID}",
        )
        assert applied_ids_saved == ["c_new_1"]
        expect(page.get_by_test_id("material-retry-failed")).to_be_visible()

        page.get_by_test_id("material-retry-failed").click()
        expect(page.get_by_test_id("count-applied")).to_have_text("2", timeout=10000)
        second_apply_ids = [s["candidate_id"] for s in state["apply_requests"][1]["selected"]]
        assert second_apply_ids == ["c_upd_1"]
        expect(apply_btn).to_be_disabled()
        expect(page.get_by_test_id("material-action-bar")).not_to_contain_text("失败项保持已采纳可重试")

        # 自动保存不含长原文，前缀使用 test
        page.wait_for_function(
            """() => {
                const el = document.querySelector('[data-testid="autosave-status"]');
                return el && el.getAttribute('data-state') === 'saved';
            }"""
        )
        stored = page.evaluate(
            """(jobId) => {
                const prod = localStorage.getItem('tm2.materialReview.' + jobId);
                const raw = localStorage.getItem('tm2.materialReview.test.' + jobId);
                return { prod, raw, parsed: raw ? JSON.parse(raw) : null };
            }""",
            JOB_ID,
        )
        assert stored["prod"] is None and stored["raw"] and stored["parsed"]
        assert stored["parsed"]["jobId"] == JOB_ID
        assert "text" not in stored["parsed"]
        assert bundle["source_text"] not in stored["raw"]
        assert stored["parsed"]["updatedAt"]
        assert load_last_pointer(page) == JOB_ID

        # 写入部分结果与失败重试后的回执文案（全部成功后累计成功条数等于首次提交数）
        expect(page.get_by_test_id("material-apply-receipt")).to_contain_text("成功 2 条，失败 0 条")

        # 重新加载后通过 last 指针继续上次审阅，草稿与决定不被覆盖
        page.reload()
        expect(page.get_by_test_id("resume-review-bar")).to_be_visible(timeout=20000)
        page.get_by_test_id("resume-last-review").click()
        expect(page.get_by_test_id("review-progress")).to_be_visible(timeout=15000)
        expect(page.get_by_test_id("count-applied")).to_have_text("2", timeout=10000)
        page.get_by_test_id("tab-all").click()
        page.get_by_test_id("review-search").fill("调整导出报表口径-人工修订")
        restored_upd = page.locator('[data-cid="c_upd_1"]')
        expect(restored_upd).to_be_visible()
        restored_upd.get_by_test_id("card-detail").click()
        expect(drawer).to_be_visible()
        expect(drawer.locator('input[data-field="title"]')).to_have_value("调整导出报表口径-人工修订")
        expect(drawer.locator('textarea[data-field="statement"]')).to_have_value("导出报表按日统计并保留模块筛选")
        expect(drawer.get_by_test_id("drawer-target-fieldset")).to_have_attribute("disabled", "")
        expect(drawer.locator('input[data-field="title"]')).to_be_disabled()
        expect(drawer.locator('.req-picker button').first).to_be_disabled()
        expect(drawer.get_by_test_id("drawer-diff")).to_be_visible()
        page.keyboard.press("Escape")
        expect(drawer).to_have_count(0)

        _no_h_overflow(page)
        _run_axe(page, "desktop-review")
        assert errors == [], errors
    finally:
        context.close()


def load_last_pointer(page: Page) -> str:
    raw = page.evaluate("() => localStorage.getItem('tm2.materialReview.test.last')")
    return json.loads(raw)["jobId"]


def test_material_review_resume_running_job_continues_polling(browser, server, review_dist) -> None:
    bundle = _seed_bundle()
    running_id = "job-review-running-resume"
    state = _new_state()
    context = browser.new_context(viewport={"width": 1280, "height": 860}, locale="zh-CN")
    page = context.new_page()
    errors: list[str] = []
    page.on("pageerror", lambda e: errors.append(str(e)))
    _install_routes(page, review_dist, bundle, state)

    running_job = {**bundle["job"], "job_id": running_id, "status": "running", "progress": 0.4, "result": None, "candidates": []}
    finished_job = {**bundle["job"], "job_id": running_id}
    poll_counter = {"n": 0}

    def handle_running_job(route):
        poll_counter["n"] += 1
        payload = running_job if poll_counter["n"] <= 2 else finished_job
        route.fulfill(status=200, content_type="application/json", body=json.dumps({"data": payload, "revision": 7}))

    page.route(f"**/api/v2/ai/jobs/{running_id}", handle_running_job)
    saved = {
        "jobId": running_id,
        "decisions": {"c_new_1": "accepted"},
        "drafts": {"c_new_1": {"title": "恢复中的草稿标题", "extra": {}}},
        "checkedIds": ["c_new_1"],
        "selectedRelationIndices": [],
        "mergedAwayIds": [],
        "mergedLabels": {},
        "mergedEvidences": {},
        "mergedConflicts": {},
        "appliedIds": [],
        "applyResult": None,
        "updatedAt": "2026-12-24T08:00:00.000Z",
    }
    pointer_json = json.dumps({"jobId": running_id, "updatedAt": "2026-12-24T08:00:00.000Z"})
    saved_json = json.dumps(saved, ensure_ascii=False)
    context.add_init_script(
        "localStorage.setItem('tm2.activeEnvironment', 'test');"
        f"localStorage.setItem('tm2.materialReview.test.last', {json.dumps(pointer_json)});"
        f"localStorage.setItem('tm2.materialReview.test.{running_id}', {json.dumps(saved_json)});"
    )
    try:
        page.goto(server["base_url"] + "/ai/material")
        expect(page.get_by_test_id("resume-last-review")).to_be_visible(timeout=20000)
        page.get_by_test_id("resume-last-review").click()
        expect(page.get_by_test_id("material-job-status")).to_have_text("分析中")
        expect(page.get_by_test_id("material-job-status")).to_have_count(0, timeout=10000)
        assert poll_counter["n"] >= 3
        # 恢复的草稿标题与决定优先于 initializeCandidates 默认值
        page.get_by_test_id("tab-all").click()
        page.get_by_test_id("review-search").fill("恢复中的草稿标题")
        card = page.locator('[data-cid="c_new_1"]')
        expect(card).to_be_visible()
        expect(card).to_have_attribute("data-decision", "accepted")
        assert errors == [], errors
    finally:
        context.close()


def test_material_review_390_light_touch_targets_and_reduced_motion(browser, server, review_dist) -> None:
    bundle = _seed_bundle()
    # 超长无空格标题不能撑出横向滚动
    long_title = "超长未断行标题" + "X" * 120
    for c in bundle["candidates"][:3]:
        c["title"] = long_title
        c["data"]["title"] = long_title
    state = _new_state()
    context = browser.new_context(
        viewport={"width": 390, "height": 844},
        locale="zh-CN",
        color_scheme="light",
        reduced_motion="reduce",
    )
    context.add_init_script(
        "localStorage.setItem('tm2.activeEnvironment', 'test'); localStorage.setItem('tm2.theme', 'jade-dark');"
    )
    page = context.new_page()
    errors: list[str] = []
    page.on("pageerror", lambda e: errors.append(str(e)))
    _install_routes(page, review_dist, bundle, state)
    try:
        _open_started_job(page, server["base_url"], bundle["source_text"])
        _no_h_overflow(page)
        expect(page.locator("html")).to_have_attribute("data-theme", "jade")

        first = page.locator('[data-testid="material-decision-card"]').first
        for tid in ("decision-accept", "decision-reject", "card-detail"):
            box = first.get_by_test_id(tid).bounding_box()
            assert box and box["height"] >= 44, f"{tid} touch height {box}"
        check_box = first.locator(".cand-check-label").bounding_box()
        assert check_box and check_box["height"] >= 44 and check_box["width"] >= 44
        for tid in ("tab-pending", "tab-accepted", "tab-rejected"):
            box = page.get_by_test_id(tid).bounding_box()
            assert box and box["height"] >= 44

        detail_btn = first.get_by_test_id("card-detail")
        detail_btn.click()
        drawer = page.locator(".ui-drawer-panel")
        expect(drawer).to_be_visible()
        dbox = drawer.bounding_box()
        assert dbox and dbox["x"] >= -0.5 and dbox["x"] + dbox["width"] <= 390.5
        close_box = drawer.locator(".ui-close-btn").bounding_box()
        assert close_box and abs(close_box["width"] - 28) <= 1 and abs(close_box["height"] - 28) <= 1
        m_title_box = drawer.locator("h2.ui-drawer-title").bounding_box()
        assert m_title_box and close_box["x"] < m_title_box["x"]
        drawer.get_by_test_id("drawer-evidence-button").click()
        pop = page.locator(".ui-popover-panel")
        expect(pop).to_be_visible()
        page.wait_for_timeout(250)
        bounds = pop.bounding_box()
        assert bounds["x"] >= 0 and bounds["x"] + bounds["width"] <= 390
        if os.environ.get("MATERIAL_SHOTS"):
            page.screenshot(path=str(Path(os.environ["MATERIAL_SHOTS"]) / "narrow.png"))
        page.keyboard.press("Escape")
        drawer.locator('[data-read-field="owner"]').click()
        drawer.locator('input[data-field="owner"]').fill("窄屏负责人")
        drawer.get_by_test_id("drawer-edit").click()
        expect(drawer.locator('[data-read-field="owner"]')).to_contain_text("窄屏负责人")
        drawer.get_by_test_id("drawer-accept").scroll_into_view_if_needed()
        abox = drawer.get_by_test_id("drawer-accept").bounding_box()
        assert abox and abox["height"] >= 44
        _no_h_overflow(page)
        page.keyboard.press("Escape")
        expect(drawer).to_have_count(0)
        expect(page.get_by_test_id("count-accepted")).to_have_text("0")

        _no_h_overflow(page)
        _run_axe(page, "mobile-dark-review")
        assert errors == [], errors
    finally:
        context.close()


def test_layered_review_and_evidence(browser, server, review_dist):
    bundle = _seed_bundle()
    state = _new_state()
    main, ref, update, *_ = bundle["candidates"]
    bad = bundle["candidates"][5]
    for c, layer in [(main, "primary"), (ref, "reference"), (update, "primary"), (bad, "isolated")]:
        c.update(layer=layer, layer_reason="原文要求核对月底交付范围")
    for item in bundle["preview"]["items"]:
        item.update(preview_token="token-" + item["candidate_id"],
                    available_fields=["statement", "requester"], can_apply=True,
                    match=dict(reason="同类型标题唯一匹配" if item["operation"] == "update" else "未找到相近记录",
                               operation=item["operation"], target_id="REQ-100", options=[], suggested_fields=["statement"]))
    fact = {"id": "a1", "role": "action", "state": "current", "evidence": main["evidences"][0]}
    topic = {"title": "支付网关交付", "fact_ids": ["a1"], "conclusion": fact["evidence"]["quote"],
             "state": "current", "reason": "月底前完成联调"}
    bundle["job"].update(candidates=[main, ref, update])
    bundle["job"]["result"].update(candidates=[main, ref, update], rejected_candidates=[bad], relations=[],
                                  pipeline_version="layered", analysis=dict(facts=[fact], topics=[topic],
                                                                           incomplete=False, quarantine=[]))
    context = browser.new_context(viewport={"width": 1440, "height": 900}, locale="zh-CN", reduced_motion="reduce")
    context.add_init_script(f"localStorage.setItem('{ENV_KEY}', 'test');")
    page = context.new_page()
    errors = []
    page.on("pageerror", lambda e: errors.append(str(e)))
    _install_routes(page, review_dist, bundle, state)
    try:
        page.goto(server["base_url"] + "/ai/material")
        # Historical layered jobs remain reviewable without exposing a mode selector.
        page.route("**/api/v2/ai/material/jobs?offset=0", lambda route: route.fulfill(json={
            "data": {"items": [dict(job_id=JOB_ID, title="历史分层分析", created_at="2026-12-24T12:00:00Z",
                                     status="succeeded", progress=1)], "more": False}, "revision": 7,
        }))
        page.get_by_role("button", name="刷新", exact=True).click()
        page.get_by_role("button", name="历史分层分析").click()
        expect(page.get_by_test_id("count-pending")).to_have_text("2")
        expect(page.get_by_test_id("layer-reference")).to_contain_text("(1)")
        expect(page.locator(".analysis-topics")).to_be_hidden()
        page.locator(".analysis-block > summary").press("Enter")
        page.locator(".analysis-topics summary").press("Enter")
        page.locator(".fact-jump").press("Enter")
        expect(page.locator("mark.evidence-mark-active")).to_contain_text("月底")
        page.keyboard.press("Escape")
        expect(page.get_by_test_id("material-highlight-pane")).to_have_count(0)
        for width, height, theme in [(1440, 900, "jade"), (1280, 800, "jade-dark"), (1024, 768, "cranberry"),
                                      (800, 600, "cranberry-dark"), (390, 844, "jade")]:
            if width in (1024, 390):
                page.set_viewport_size({"width": 1440, "height": 900})
                expect(page.get_by_test_id("theme-toggle")).to_have_count(0)
                page.evaluate("brand => localStorage.setItem('tm2.theme', brand)", theme)
                page.reload()
                page.get_by_role("button", name="历史分层分析").click()
            page.set_viewport_size({"width": width, "height": height})
            page.emulate_media(color_scheme="dark" if theme.endswith("-dark") else "light")
            _no_h_overflow(page)
            expect(page.locator("html")).to_have_attribute("data-theme", theme)
            _run_axe(page, f"layered {width} {theme}")
            if os.environ.get("MATERIAL_SHOTS"):
                page.screenshot(path=str(Path(os.environ["MATERIAL_SHOTS"]) / f"layered-{width}.png"), full_page=True)
        page.set_viewport_size({"width": 1440, "height": 900})
        page.emulate_media(forced_colors="active")
        _no_h_overflow(page)
        page.emulate_media(forced_colors="none")
        page.get_by_test_id("layer-reference").click()
        expect(page.get_by_test_id("count-pending")).to_have_text("1")
        expect(page.get_by_test_id("batch-accept")).to_have_count(0)
        page.get_by_test_id("card-detail").first.click()
        page.get_by_test_id("drawer-edit").click()
        page.get_by_test_id("toggle-promote").click()
        expect(page.get_by_test_id("toggle-promote")).to_have_text("移回备查")
        page.keyboard.press("Escape")
        expect(page.get_by_test_id("count-pending")).to_have_text("3")
        page.locator('[data-cid="c_upd_1"]').get_by_test_id("card-detail").click()
        page.locator('[data-read-field="operation"]').click()
        expect(page.get_by_test_id("layered-operation")).to_have_value("update")
        _run_axe(page, "layered update drawer")
        banner = page.get_by_test_id("global-test-banner").bounding_box()
        close = page.locator(".mdr-scoped-panel .ui-drawer-close").bounding_box()
        assert close["y"] >= banner["y"] + banner["height"]
        if os.environ.get("MATERIAL_SHOTS"):
            page.screenshot(path=str(Path(os.environ["MATERIAL_SHOTS"]) / "layered-update.png"))
        with page.expect_request(lambda r: r.url.endswith("/ai/material/review-preview")
                                 and r.post_data_json["selected"][0]["candidate_id"] == "c_upd_1") as preview:
            page.locator('[data-confirm-field="statement"]').check()
        assert preview.value.post_data_json["selected"][0]["overrides"]["selected_fields"] == ["statement"]
        page.get_by_test_id("drawer-accept").click()
        page.get_by_test_id("material-apply").click()
        expect(page.get_by_test_id("material-apply-receipt")).to_be_visible()
        assert state["apply_requests"][-1]["selected"][0]["preview_token"] == "token-c_upd_1"
        assert not errors
    finally:
        context.close()


def test_import_history_resume_and_categories(browser, server, review_dist):
    bundle = _seed_bundle()
    state = _new_state()
    context = browser.new_context(viewport={"width": 1280, "height": 800}, locale="zh-CN")
    page = context.new_page()
    _install_routes(page, review_dist, bundle, state)
    page.route("**/api/v2/ai/material/jobs?offset=0", lambda route: route.fulfill(json={
        "data": {"items": [dict(job_id=JOB_ID, title="会议纪要.docx", created_at="2026-12-27T01:00:00Z",
                                 status="succeeded", progress=1)], "more": False}, "revision": 7,
    }))
    try:
        page.goto(server["base_url"] + "/ai/material")
        page.get_by_role("button", name="会议纪要.docx").click()
        expect(page.locator("header").get_by_test_id("view-original")).to_be_visible()
        expect(page.locator("header .ui-back-link")).to_have_attribute("href", "/ai/material")
        expect(page.get_by_text("编辑后重新分析")).to_have_count(0)
        page.locator('[data-review-type="风险"]').click()
        expect(page.locator(".dc-type")).to_have_count(0)
        page.get_by_test_id("operation-filter").select_option("update")
        expect(page.get_by_test_id("clear-review-filter")).to_be_visible()
        page.locator('[data-review-type="全部"]').click()
        expect(page.locator('[data-cid="c_upd_1"] .dc-type')).to_have_text("需求")
        page.get_by_test_id("operation-filter").select_option("create")
        page.locator('[data-review-type="风险"]').click()
        if os.environ.get("MATERIAL_SHOTS"):
            page.screenshot(path=str(Path(os.environ["MATERIAL_SHOTS"]) / "filtered.png"))
        expect(page.locator('[data-cid="c_new_2"]')).to_be_visible()
        expect(page.locator('[data-cid="c_new_1"]')).to_have_count(0)
        page.locator('[data-cid="c_new_2"]').get_by_test_id("decision-reject").click()
        page.get_by_test_id("back-to-import").click()
        expect(page.get_by_test_id("material-text")).to_be_visible()
        expect(page.locator("header .ui-back-link")).to_have_attribute("href", "/")
        page.get_by_role("button", name="会议纪要.docx").click()
        page.get_by_test_id("tab-rejected").click()
        expect(page.locator('[data-cid="c_new_2"]')).to_have_attribute("data-decision", "rejected")
        page.locator('[data-cid="c_new_2"]').get_by_test_id("decision-accept").click()
        expect(page.get_by_test_id("count-accepted")).to_have_text("1")
    finally:
        context.close()


def test_material_review_type_specific_read_and_edit(browser, server, review_dist):
    bundle = _seed_bundle()
    for idx, subtype in enumerate(("decide", "report", "communicate"), start=6):
        candidate = bundle["candidates"][idx]
        candidate["kind"] = bundle["preview"]["items"][idx]["kind"] = "agenda"
        candidate["data"]["agenda_type"] = subtype
    progress = bundle["candidates"][9]
    progress.update(change_type="progress", operation="update")
    progress["data"].update(progress_note="第一轮联调完成", target_id=9)
    bundle["preview"]["items"][9]["operation"] = "update"
    context = browser.new_context(viewport={"width": 1280, "height": 800}, locale="zh-CN")
    page = context.new_page()
    _install_routes(page, review_dist, bundle, _new_state())
    try:
        _open_started_job(page, server["base_url"], bundle["source_text"])
        for idx, label, field in [
            (0, "工作", "detail"), (1, "风险", "desc"), (2, "需求", "statement"),
            (6, "决策", "agenda_type"), (7, "汇报", "agenda_type"),
            (8, "沟通", "agenda_type"), (9, "进展", "progress_note"),
        ]:
            candidate = bundle["candidates"][idx]
            page.get_by_test_id("review-search").fill(candidate["title"])
            card = page.locator(f'[data-cid="{candidate["candidate_id"]}"]')
            expect(card.locator(".dc-type")).to_have_text(label)
            card.get_by_test_id("card-detail").click()
            drawer = page.get_by_test_id("material-decision-drawer-body")
            expect(drawer.get_by_test_id("drawer-read")).to_be_visible()
            drawer.locator(f'[data-read-field="{field}"]').click()
            expect(drawer.locator(f'fieldset [data-field="{field}"]')).to_be_focused()
            if label == "沟通":
                drawer.locator('select[data-field="agenda_type"]').select_option("report")
                expect(card.locator(".dc-type")).to_have_text("汇报")
            page.get_by_test_id("drawer-reject").click()
            expect(drawer).to_have_count(0)
        expect(page.get_by_test_id("count-rejected")).to_have_text("7")
    finally:
        context.close()


def test_material_wheel_scroll_and_refilter(browser, server, review_dist):
    bundle = _seed_bundle()
    for candidate in bundle["candidates"][6::4]:
        candidate["title"] += "核对项目负责人、同步范围和报表覆盖模块，确认交付节点。" * 3
    page = browser.new_page(viewport={"width": 1440, "height": 900})
    errors = []
    page.on("pageerror", lambda error: errors.append(str(error)))
    _install_routes(page, review_dist, bundle, _new_state())
    try:
        _open_started_job(page, server["base_url"], bundle["source_text"])
        viewport = page.get_by_test_id("candidate-list")
        first = page.locator('[data-cid="c_new_1"]')
        first.locator(".cand-checkbox").check()
        viewport.hover()
        for _ in range(20):
            page.mouse.wheel(0, 250)
        expect(first).to_have_count(0)
        page.wait_for_function("""() => {
            const list = document.querySelector('.candidate-list');
            const rows = [...list.querySelectorAll('.virtual-row')].map(row => row.getBoundingClientRect());
            const box = list.getBoundingClientRect();
            return list.scrollTop > 4000 && rows.length > 0 && rows.length < 20 &&
                rows[0].top <= box.top && rows.at(-1).bottom >= box.bottom &&
                rows.every((row, i) => !i || Math.abs(row.top - rows[i-1].bottom) <= 1);
        }""", timeout=5000)
        for _ in range(20):
            page.mouse.wheel(0, -250)
        expect(first.locator(".cand-checkbox")).to_be_checked()
        page.mouse.wheel(0, 3000)
        expect(first).to_have_count(0)
        search = page.get_by_test_id("review-search")
        for suffix in ("109", "008"):
            search.fill("批量跟进事项" + suffix)
            expect(viewport.locator("[data-cid]")).to_have_count(1)
            expect(viewport.locator(f'[data-cid="bulk-{suffix}"]')).to_be_in_viewport()
            assert viewport.evaluate("el => el.scrollTop") == 0
        assert not errors
    finally:
        page.close()
