"""可重复执行的二级独立页 Header 与共享浮层浏览器审核。

仅使用 conftest.py 的独立临时测试库与随机端口子进程，截图与 JSON 默认输出到
UI验收/macOS-HIG/page-shell/（可通过环境变量 TM2_SHELL_AUDIT_DIR 指定其他输出目录）。
"""

from __future__ import annotations

import json
import os
import uuid
from datetime import date
from pathlib import Path

import httpx
import pytest
from playwright.sync_api import Browser, Page, expect

ROOT = Path(__file__).resolve().parents[2]
EVIDENCE_DIR = Path(os.environ["TM2_SHELL_AUDIT_DIR"]) if os.environ.get("TM2_SHELL_AUDIT_DIR") else ROOT / "UI验收" / "macOS-HIG" / "page-shell"
AXE_JS = (ROOT / "web" / "node_modules" / "axe-core" / "axe.min.js").read_text(encoding="utf-8")

PAGES = [
    ("/board", "board", "工作看板"),
    ("/requirements", "requirements", "需求管理"),
    ("/reports", "reports", "周报中心"),
    ("/settings", "settings", "配置中心"),
]
VIEWPORTS = [
    (1440, 900),
    (1280, 800),
    (1024, 768),
    (800, 600),
    (390, 844),
]
BRAND_COMBOS = [
    ("jade", "light", "jade"),
    ("jade", "dark", "jade-dark"),
    ("cranberry", "light", "cranberry"),
    ("cranberry", "dark", "cranberry-dark"),
]

BASELINE_REFS = [
    "UI验收/macOS-HIG/看板-浅色.png",
    "UI验收/macOS-HIG/配置-浅色.png",
    "UI验收/macOS-HIG/before/",
    "UI验收/macOS-HIG/audit-before.json",
]


class SeedApi:
    def __init__(self, base_url: str) -> None:
        self.base = base_url
        self.client = httpx.Client(base_url=base_url, trust_env=False, timeout=20.0)
        sess = self.client.get("/api/v2/session").json()["data"]
        self.rev = int(sess.get("revision") or 0)
        self.client.headers.update(
            {
                "X-CSRF-Token": sess["csrf_token"],
                "X-Requested-With": "XMLHttpRequest",
                "Origin": self.base,
            }
        )

    def post(self, path: str, body: dict, match: bool = False) -> dict:
        headers = {"Idempotency-Key": uuid.uuid4().hex}
        if match:
            headers["If-Match"] = f'"rev-{self.rev}"'
        resp = self.client.post(path, json=body, headers=headers)
        payload = resp.json()
        if isinstance(payload.get("revision"), int):
            self.rev = payload["revision"]
        assert resp.status_code in (200, 201), f"{path} -> {resp.status_code}: {payload}"
        return payload["data"]

    def close(self) -> None:
        self.client.close()


@pytest.fixture(scope="module")
def seed(server) -> dict:
    api = SeedApi(server["base_url"])
    mod = api.post("/api/v2/modules", {"name": f"UI审核示例模块{uuid.uuid4().hex[:4]}"})
    stage = api.post(
        "/api/v2/stages",
        {
            "module_id": mod["id"],
            "stage_key": "dev",
            "name": "开发实施",
            "plan_start": "2026-12-01",
            "plan_end": "2026-12-31",
        },
    )
    api.post(
        "/api/v2/records",
        {
            "kind": "task",
            "data": {
                "module_id": mod["id"],
                "stage_id": stage["id"],
                "title": "核心页面骨架联调",
                "owner": "林工",
                "detail": "验证标题行与工具栏对齐",
                "due_date": "2026-12-30",
                "plan_start": "2026-12-10",
                "status": "doing",
            },
        },
    )
    api.post(
        "/api/v2/records",
        {
            "kind": "risk",
            "data": {
                "module_id": mod["id"],
                "stage_id": stage["id"],
                "title": "外部接口排期风险",
                "owner": "王工",
                "desc": "外部依赖交付时间存在不确定性",
                "due": "2027-01-05",
                "status": "open",
            },
        },
    )
    links = list(api.client.get("/api/v2/requirements").json()["data"]["links"])
    for title, st, ver in (("批量导出评审记录", "review", ""), ("移动审批支持离线", "scheduled", "V3.5")):
        item = {
            "id": "R" + uuid.uuid4().hex[:10].upper(),
            "title": title,
            "requester": "产品部",
            "proposed_at": date.today().isoformat(),
            "description": "审核用示例需求背景与验收说明",
            "status": st,
            "version": ver,
            "reason": "",
            "module_id": mod["id"],
        }
        api.post("/api/v2/requirements/save", {"item": item, "links": links, "create": True}, match=True)
    yield {"base_url": server["base_url"], "module_id": mod["id"]}
    api.close()


class AuditStore:
    def __init__(self, base_url: str, db_path: str) -> None:
        self.base_url = base_url
        self.db_path = db_path
        self.checks: list[dict] = []
        self.axe_results: list[dict] = []
        self.screenshots: list[str] = []
        EVIDENCE_DIR.mkdir(parents=True, exist_ok=True)

    def add_check(
        self,
        category: str,
        name: str,
        measured: dict,
        conditions: dict[str, bool],
        *,
        target: str | None = None,
        viewport: dict | None = None,
    ) -> dict:
        norm_conditions = {k: bool(v) for k, v in conditions.items()}
        entry = {
            "name": name,
            "category": category,
            "target": target,
            "viewport": viewport,
            "measured": measured,
            "conditions": norm_conditions,
            "passed": all(norm_conditions.values()),
        }
        self.checks.append(entry)
        return entry

    def add_axe(self, label: str, target: str, measured: dict, violations: list[dict], *, related: bool = True) -> dict:
        entry = {
            "name": f"axe:{label}",
            "category": "axe",
            "target": target,
            "measured": measured,
            "violations_count": len(violations),
            "violations": violations,
            "passed": len(violations) == 0,
            "blocks_related_audit": bool(related),
        }
        self.axe_results.append(entry)
        return entry

    def add_screenshot(self, filename: str) -> str:
        rel = f"UI验收/macOS-HIG/page-shell/{filename}"
        if rel not in self.screenshots:
            self.screenshots.append(rel)
        return rel

    def summary(self) -> dict:
        failed_checks = [c["name"] for c in self.checks if not c["passed"]]
        blocking_axe = [a for a in self.axe_results if a["blocks_related_audit"] and not a["passed"]]
        nonblocking_axe = [a for a in self.axe_results if not a["blocks_related_audit"] and not a["passed"]]
        return {
            "checks_total": len(self.checks),
            "checks_passed": sum(1 for c in self.checks if c["passed"]),
            "checks_failed": len(failed_checks),
            "failed_check_names": failed_checks,
            "axe_runs_total": len(self.axe_results),
            "axe_clean_runs": sum(1 for a in self.axe_results if a["passed"]),
            "axe_runs_with_violations": len(self.axe_results) - sum(1 for a in self.axe_results if a["passed"]),
            "axe_total_violations": sum(a["violations_count"] for a in self.axe_results),
            "related_axe_failed_targets": [a["target"] for a in blocking_axe],
            "unrelated_recorded_axe_targets": [a["target"] for a in nonblocking_axe],
            "unrelated_recorded_axe_unique_rules": sorted({v["id"] for a in nonblocking_axe for v in a["violations"]}),
            "screenshots_registered": len(self.screenshots),
        }

    def flush(self) -> None:
        summary = self.summary()
        meta = {
            "base_url": self.base_url,
            "db_path": self.db_path,
            "db_isolation": "tests/e2e/conftest.py 独立临时库 .runtime/e2e-state/<uuid>/db/board.sqlite3，随机端口子进程",
            "baseline_reference_paths_only": [p for p in BASELINE_REFS if (ROOT / p).exists()],
        }
        (EVIDENCE_DIR / "audit.json").write_text(
            json.dumps(
                {
                    "meta": meta,
                    "summary": summary,
                    "screenshots": self.screenshots,
                    "checks": self.checks,
                    "axe": self.axe_results,
                },
                ensure_ascii=False,
                indent=2,
            ),
            encoding="utf-8",
        )
        (EVIDENCE_DIR / "accessibility.json").write_text(
            json.dumps(
                {
                    "summary": {
                        "axe_runs_total": summary["axe_runs_total"],
                        "axe_clean_runs": summary["axe_clean_runs"],
                        "axe_total_violations": summary["axe_total_violations"],
                        "related_axe_failed_targets": summary["related_axe_failed_targets"],
                        "unrelated_recorded_axe_targets": summary["unrelated_recorded_axe_targets"],
                    },
                    "axe_results": self.axe_results,
                    "assistive_checks": [c for c in self.checks if c["category"] in ("motion", "assistive")],
                },
                ensure_ascii=False,
                indent=2,
            ),
            encoding="utf-8",
        )
        (EVIDENCE_DIR / "interaction.json").write_text(
            json.dumps(
                {
                    "summary": summary,
                    "interaction_checks": [
                        c for c in self.checks if c["category"] in ("overlay", "long-body", "dirty-guard", "focus-lock", "motion")
                    ],
                },
                ensure_ascii=False,
                indent=2,
            ),
            encoding="utf-8",
        )


@pytest.fixture(scope="module", name="store")
def audit_store(server, seed) -> AuditStore:
    store = AuditStore(server["base_url"], server.get("db_path") and str(server["db_path"]))
    yield store
    store.flush()


def _assert_checks(store: AuditStore, before_count: int) -> None:
    store.flush()
    batch = store.checks[before_count:]
    failed = [c for c in batch if not c["passed"]]
    assert not failed, json.dumps(
        [{"name": c["name"], "failed_conditions": [k for k, v in c["conditions"].items() if not v], "measured": c["measured"]} for c in failed],
        ensure_ascii=False,
        indent=2,
    )


def _new_page(browser: Browser, store: AuditStore, width: int = 1440, height: int = 900, brand: str = "jade", scheme: str = "light") -> tuple[object, Page]:
    context = browser.new_context(viewport={"width": width, "height": height}, locale="zh-CN", color_scheme=scheme)
    context.add_init_script(script=f"localStorage.setItem('tm2.theme', {json.dumps(brand)});")
    context.add_init_script(script=AXE_JS)
    context.route(
        "**/api/v2/environment",
        lambda route: route.fulfill(
            status=200,
            json={"data": {"environment": "production", "label": "生产环境", "switchable": True, "active_db": "board.sqlite3", "production_db": "board.sqlite3", "test_db": "test.sqlite3", "test_db_exists": False}, "revision": 1},
        ) if route.request.method == "GET" else route.abort(),
    )
    page = context.new_page()
    return context, page


def _open_app_page(page: Page, store: AuditStore, path: str, slug: str) -> None:
    page.goto(store.base_url + path, wait_until="domcontentloaded")
    page.locator("h1").first.wait_for(state="visible", timeout=15000)
    if path == "/board":
        expect(page.locator('[data-testid="kanban-view"]')).to_have_attribute("data-loading", "false", timeout=15000)
    elif path == "/requirements":
        page.wait_for_function(
            "() => !Array.from(document.querySelectorAll('.req-v1-page .empty')).some(e => e.textContent.includes('正在加载'))",
            timeout=15000,
        )
        expect(page.locator(".req-tabs-bar #add")).to_be_visible()
        expect(page.locator("#count")).to_have_count(0)
    elif path == "/reports":
        page.locator('[data-testid="report-empty"], [data-testid="recent-runs"]').first.wait_for(state="visible", timeout=15000)
    elif path == "/settings":
        expect(page.locator(".settings-header .ui-page-header-icon.settings-brand-mark")).to_be_visible()
        expect(page.locator("#settings-project")).to_have_count(0)
        expect(page.locator("#environment-switch")).to_be_visible(timeout=15000)
        page.locator('#environment-switch button[aria-pressed="true"]').wait_for(state="attached", timeout=10000)
    page.evaluate("() => document.fonts ? document.fonts.ready.then(() => true) : true")
    page.wait_for_timeout(350)


def _run_axe(page: Page, store: AuditStore, label: str, target_desc: str, selector: str | None, brand: str, scheme: str, *, related: bool = True) -> dict:
    if selector is None:
        violations = page.evaluate(
            """() => window.axe.run(document, { resultTypes: ['violations'] }).then(r => r.violations.map(v => ({
              id: v.id, impact: v.impact, help: v.help, helpUrl: v.helpUrl,
              nodes: v.nodes.map(n => ({ target: n.target, html: (n.html || '').slice(0, 240), failureSummary: n.failureSummary }))
            })))"""
        )
    else:
        violations = page.evaluate(
            """(sel) => window.axe.run(document.querySelector(sel), { resultTypes: ['violations'] }).then(r => r.violations.map(v => ({
              id: v.id, impact: v.impact, help: v.help, helpUrl: v.helpUrl,
              nodes: v.nodes.map(n => ({ target: n.target, html: (n.html || '').slice(0, 240), failureSummary: n.failureSummary }))
            })))""",
            selector,
        )
    measured = {
        "brand": brand,
        "color_scheme": scheme,
        "data_theme": page.evaluate("document.documentElement.dataset.theme"),
        "violations_count": len(violations),
        "rule_ids": sorted({v["id"] for v in violations}),
    }
    return store.add_axe(label, target_desc, measured, violations, related=related)


def test_01_header_matrix_jade_light(browser, store: AuditStore) -> None:
    context, page = _new_page(browser, store, brand="jade", scheme="light")
    before = len(store.checks)
    try:
        positions_by_w: dict[int, dict[str, tuple[float, float, float, float]]] = {}
        for w, h in VIEWPORTS:
            positions_by_w[w] = {}
            for path, slug, title_text in PAGES:
                page.set_viewport_size({"width": w, "height": h})
                _open_app_page(page, store, path, slug)
                m = page.evaluate(
                    """() => {
                      const header = document.querySelector('.ui-page-header');
                      const main = header.querySelector('.ui-page-header-main');
                      const h1s = Array.from(document.querySelectorAll('h1'));
                      const h1 = main.querySelector('h1');
                      const back = main.querySelector('.ui-back-link');
                      const pcs = getComputedStyle(header);
                      const mcs = getComputedStyle(main);
                      const hcs = getComputedStyle(h1);
                      const bcs = getComputedStyle(back);
                      const br = back.getBoundingClientRect();
                      const mainR = main.getBoundingClientRect();
                      let backOverlapMax = 0;
                      for (const child of Array.from(main.children)) {
                        if (child === back || child.contains(back)) continue;
                        const cr = child.getBoundingClientRect();
                        const ox = Math.max(0, Math.min(br.right, cr.right) - Math.max(br.left, cr.left));
                        const oy = Math.max(0, Math.min(br.bottom, cr.bottom) - Math.max(br.top, cr.top));
                        backOverlapMax = Math.max(backOverlapMax, ox * oy);
                      }
                      const rect = el => { const r = el.getBoundingClientRect(); return { w: r.width, h: r.height, x: r.x, y: r.y }; };
                      const csOf = el => { const cs = getComputedStyle(el); return { h: el.getBoundingClientRect().height, pl: cs.paddingLeft, pr: cs.paddingRight, font: cs.fontSize, lh: cs.lineHeight }; };
                      const shell = document.querySelector('.ui-page-header-shell');
                      const scs = getComputedStyle(shell);
                      const shellR = shell.getBoundingClientRect();
                      const icon = main.querySelector(':scope > .ui-page-header-icon');
                      const iconSvg = icon ? icon.querySelector('svg') : null;
                      const ctxInfo = main.querySelector('.group-switch');
                      const filters = document.querySelector('.kanban-view > .kanban-filters');
                      const reqPanel = document.querySelector('.req-v1-page main > .panel');
                      const repCard = document.querySelector('.rep-v1-page main .gen-card');
                      const firstBodyEl = filters || reqPanel || repCard;
                      return {
                        h1Count: h1s.length,
                        h1Text: h1 ? h1.textContent.trim() : '',
                        h1InMain: main.contains(h1),
                        dataTheme: document.documentElement.dataset.theme,
                        pad: [pcs.paddingTop, pcs.paddingRight, pcs.paddingBottom, pcs.paddingLeft],
                        innerFullWidth: !header.classList.contains('settings-width') && !header.classList.contains('rep-shell') && !header.classList.contains('req-header-inner')
                          && Math.abs(header.getBoundingClientRect().left) <= 1 && Math.abs(header.getBoundingClientRect().width - window.innerWidth) <= 1,
                        iconX: icon ? icon.getBoundingClientRect().x : -1,
                        h1X: h1 ? h1.getBoundingClientRect().x : -1,
                        backRight: br.right,
                        mainMinH: mcs.minHeight, mainColGap: mcs.columnGap, mainRowGap: mcs.rowGap, mainAlign: mcs.alignItems, mainWrap: mcs.flexWrap,
                        mainFont: mcs.fontSize, mainLine: mcs.lineHeight,
                        h1Font: hcs.fontSize, h1Line: hcs.lineHeight, h1Weight: hcs.fontWeight, h1MarginTop: hcs.marginTop,
                        contextFont: ctxInfo ? getComputedStyle(ctxInfo).fontSize : mcs.fontSize,
                        contextLine: ctxInfo ? getComputedStyle(ctxInfo).lineHeight : mcs.lineHeight,
                        backH: br.height, backPL: bcs.paddingLeft, backPR: bcs.paddingRight, backHref: back.getAttribute('href'),
                        backLastDirect: main.lastElementChild === back,
                        directBackCount: main.querySelectorAll(':scope > .ui-back-link').length,
                        shellTag: shell.tagName,
                        shellPos: scs.position, shellTop: scs.top, shellBorderB: scs.borderBottomWidth,
                        shellBg: scs.backgroundColor, shellBlur: scs.backdropFilter,
                        shellFullBleed: Math.abs(shellR.left) <= 1 && Math.abs(shellR.width - window.innerWidth) <= 1,
                        iconFirst: main.firstElementChild === icon,
                        iconW: icon ? icon.getBoundingClientRect().width : 0, iconH: icon ? icon.getBoundingClientRect().height : 0,
                        iconSvgW: iconSvg ? iconSvg.getBoundingClientRect().width : 0, iconSvgH: iconSvg ? iconSvg.getBoundingClientRect().height : 0,
                        iconAriaHidden: icon ? icon.getAttribute('aria-hidden') : null,
                        brandCompat: icon ? icon.classList.contains('settings-brand-mark') : false,
                        noCount: !document.getElementById('count'),
                        noSettingsProject: !document.getElementById('settings-project'),
                        bodyGapFromShell: firstBodyEl ? firstBodyEl.getBoundingClientRect().top - shellR.bottom : null,
                        addStyle: document.querySelector('#add') ? csOf(document.querySelector('#add')) : null,
                        aiLinkStyle: document.querySelector('.req-ai-link') ? csOf(document.querySelector('.req-ai-link')) : null,
                        groupSwitchH: document.querySelector('.group-switch') ? document.querySelector('.group-switch').getBoundingClientRect().height : null,
                        envSwitchH: document.querySelector('#environment-switch') ? document.querySelector('#environment-switch').getBoundingClientRect().height : null,
                        noHeaderToolbar: !document.querySelector('.ui-page-header-toolbar'),
                        boardFiltersOutside: !!filters && !shell.contains(filters) && filters.parentElement === document.querySelector('.kanban-view'),
                        reqActionsInTabsBar: (() => {
                          const bar = document.querySelector('.req-tabs-bar');
                          const acts = bar ? bar.querySelector(':scope > .req-header-actions') : null;
                          return !!bar && bar.children[0] === bar.querySelector('nav#tabs') && !!acts && acts.contains(document.getElementById('add')) && acts.contains(document.querySelector('.req-ai-link')) && !header.contains(acts);
                        })(),
                        settingsHeaderPos: document.querySelector('.settings-header') ? getComputedStyle(document.querySelector('.settings-header')).position : null,
                        settingsNavRole: document.getElementById('settings-nav') ? document.getElementById('settings-nav').getAttribute('role') : null,
                        settingsLinksRole: document.querySelector('#settings-nav .settings-links') ? document.querySelector('#settings-nav .settings-links').getAttribute('role') : null,
                        settingsLinksLabel: document.querySelector('#settings-nav .settings-links') ? document.querySelector('#settings-nav .settings-links').getAttribute('aria-label') : null,
                        settingsLinksOrient: document.querySelector('#settings-nav .settings-links') ? document.querySelector('#settings-nav .settings-links').getAttribute('aria-orientation') : null,
                        settingsMainRole: document.querySelector('main.settings-v1-content') ? document.querySelector('main.settings-v1-content').getAttribute('role') : null,
                        settingsMainTag: document.querySelector('main.settings-v1-content') ? document.querySelector('main.settings-v1-content').tagName : null,
                        settingsTabpanelCount: document.querySelector('main.settings-v1-content') ? document.querySelector('main.settings-v1-content').querySelectorAll(':scope > [role="tabpanel"]').length : -1,
                        settingsTabCount: document.querySelectorAll('#settings-nav [role="tab"]').length,
                        settingsSelectedTabs: document.querySelectorAll('#settings-nav [role="tab"][aria-selected="true"]').length,
                        settingsTabpanelWidthDelta: (() => {
                          const mEl = document.querySelector('main.settings-v1-content');
                          const w = mEl ? mEl.querySelector(':scope > [role="tabpanel"]') : null;
                          if (!mEl || !w) return null;
                          const wcs = getComputedStyle(w);
                          return { dw: Math.abs(w.getBoundingClientRect().width - mEl.getBoundingClientRect().width), display: wcs.display, rowGap: wcs.rowGap };
                        })(),
                        topDeltaFromPageOrBanner: (() => {
                          const b = document.querySelector('[data-testid="global-test-banner"], .global-test-banner');
                          const bottom = b && mainR.top >= b.getBoundingClientRect().bottom - 1 ? b.getBoundingClientRect().bottom : 0;
                          return mainR.top - bottom;
                        })(),
                        scrollW: document.documentElement.scrollWidth, innerW: window.innerWidth,
                        backRect: rect(back), h1Top: h1.getBoundingClientRect().top, mainRect: { w: mainR.width, h: mainR.height },
                        backPos: bcs.position, backOverlapMax,
                      };
                    }"""
                )
                expected_pad = ["24px", "24px", "16px", "24px"] if w > 800 else ["14px", "16px", "12px", "16px"]
                expected_pad_top = 24 if w > 800 else 14
                conditions: dict[str, bool] = {
                    "single_h1": m["h1Count"] == 1 and m["h1InMain"],
                    "h1_text": m["h1Text"] == title_text,
                    "jade_light": m["dataTheme"] == "jade",
                    "header_padding": m["pad"] == expected_pad,
                    "header_inner_full_width": m["innerFullWidth"],
                    "header_top_offset": abs(m["topDeltaFromPageOrBanner"] - expected_pad_top) <= 1.5,
                    "main_min_h_32": m["mainMinH"] == "32px",
                    "gaps_8_4": m["mainColGap"] == "8px" and m["mainRowGap"] == "4px",
                    "h1_20_28_600": (m["h1Font"], m["h1Line"], m["h1Weight"], m["h1MarginTop"]) == ("20px", "28px", "600", "0px"),
                    "context_13_20": (m["contextFont"], m["contextLine"]) == ("13px", "20px"),
                    "back_32_8_href": abs(m["backH"] - 32) <= 1 and m["backPL"] == "8px" and m["backPR"] == "8px" and m["backHref"] == "/",
                    "back_last_direct_child": m["backLastDirect"] and m["directBackCount"] == 1,
                    "glass_shell_sticky_full_bleed": (
                        m["shellPos"] == "sticky" and m["shellTop"] == "0px" and m["shellBorderB"] == "1px"
                        and m["shellFullBleed"] and m["shellBg"] not in ("rgba(0, 0, 0, 0)", "transparent")
                        and "blur(" in m["shellBlur"]
                    ),
                    "header_icon_30_svg_18_hidden_first": (
                        m["iconFirst"] and m["iconAriaHidden"] == "true"
                        and abs(m["iconW"] - 30) <= 1 and abs(m["iconH"] - 30) <= 1
                        and abs(m["iconSvgW"] - 18) <= 1 and abs(m["iconSvgH"] - 18) <= 1
                    ),
                    "no_h_overflow": m["scrollW"] <= m["innerW"],
                }
                if path != "/settings":
                    conditions["body_gap_16_from_shell"] = m["bodyGapFromShell"] is not None and abs(m["bodyGapFromShell"] - 16) <= 1.5
                if path == "/board":
                    conditions["board_toolbar_outside_shell"] = m["boardFiltersOutside"] and m["noHeaderToolbar"]
                    conditions["board_group_switch_32"] = m["groupSwitchH"] is not None and abs(m["groupSwitchH"] - 32) <= 1
                if path == "/requirements":
                    conditions["req_actions_32_8_in_tabs_bar"] = (
                        m["reqActionsInTabsBar"] and m["noCount"] and m["noHeaderToolbar"]
                        and m["addStyle"] is not None
                        and abs(m["addStyle"]["h"] - 32) <= 1
                        and m["addStyle"]["pl"] == "8px"
                        and m["aiLinkStyle"] is not None
                        and abs(m["aiLinkStyle"]["h"] - 32) <= 1
                    )
                if path == "/settings":
                    conditions["settings_env_32"] = m["envSwitchH"] is not None and abs(m["envSwitchH"] - 32) <= 1
                    conditions["settings_sticky_all_viewports"] = m["settingsHeaderPos"] == "sticky"
                    conditions["settings_brand_compat_no_project"] = m["brandCompat"] and m["noSettingsProject"]
                    conditions["settings_landmark_roles"] = (
                        m["settingsNavRole"] is None
                        and m["settingsLinksRole"] == "tablist"
                        and m["settingsLinksLabel"] == "配置分组"
                        and m["settingsLinksOrient"] == "vertical"
                        and m["settingsMainTag"] == "MAIN"
                        and m["settingsMainRole"] is None
                        and m["settingsTabpanelCount"] == 1
                        and m["settingsTabCount"] > 0
                        and m["settingsSelectedTabs"] == 1
                    )
                    tpw = m["settingsTabpanelWidthDelta"]
                    conditions["settings_tabpanel_no_extra_spacing"] = bool(tpw) and tpw["dw"] <= 1 and tpw["display"] == "flex" and tpw["rowGap"] in ("normal", "0px")

                positions_by_w[w][path] = (m["iconX"], m["h1X"], m["backRight"], m["backRect"]["y"] - m["h1Top"], m["backOverlapMax"], m["backPos"], m["mainWrap"])
                store.add_check(
                    "header-matrix",
                    f"{path}@{w}x{h}",
                    m,
                    conditions,
                    target=path,
                    viewport={"width": w, "height": h},
                )
                shot = f"{slug}-jade-light-{w}x{h}.png"
                page.screenshot(path=str(EVIDENCE_DIR / shot), full_page=False, animations="disabled")
                store.add_screenshot(shot)
            expected_pad_x = 24 if w > 800 else 16
            vals = list(positions_by_w[w].values())
            aligned_conditions = {
                "icon_x_same": max(v[0] for v in vals) - min(v[0] for v in vals) <= 1,
                "h1_x_same": max(v[1] for v in vals) - min(v[1] for v in vals) <= 1,
                "back_right_same": max(v[2] for v in vals) - min(v[2] for v in vals) <= 1,
                "icon_x_matches_pad": all(abs(v[0] - expected_pad_x) <= 1 for v in vals),
                "back_right_matches_pad": all(abs(v[2] - (w - expected_pad_x)) <= 1 for v in vals),
            }
            aligned_conditions["back_natural_flow_no_overlap"] = all(
                v[4] <= 1 and v[5] != "absolute" and v[6] == "wrap" for v in vals
            )
            store.add_check(
                "header-matrix",
                f"四页 Header 水平几何一致@{w}x{h}",
                {"positions": positions_by_w[w], "expectedPadX": expected_pad_x},
                aligned_conditions,
                viewport={"width": w, "height": h},
            )
    finally:
        _assert_checks(store, before)
        context.close()


def test_02_brand_color_matrix_and_axe(browser, store: AuditStore) -> None:
    before_checks = len(store.checks)
    before_axe = len(store.axe_results)
    try:
        for brand, scheme, expected_theme in BRAND_COMBOS:
            context, page = _new_page(browser, store, brand=brand, scheme=scheme)
            try:
                for path, slug, _title in PAGES:
                    page.set_viewport_size({"width": 1440, "height": 900})
                    _open_app_page(page, store, path, slug)
                    m = page.evaluate(
                        """() => {
                          const main = document.querySelector('.ui-page-header-main');
                          const back = main.querySelector('.ui-back-link');
                          const bcs = getComputedStyle(back);
                          const btn = document.querySelector('[data-testid="kanban-new-btn"]')
                            || document.querySelector('#add')
                            || document.querySelector('[data-testid="generate-weekly-btn"]')
                            || document.querySelector('#environment-switch button[aria-pressed="true"]')
                            || document.querySelector('#environment-switch button');
                          const bbtn = btn ? getComputedStyle(btn) : null;
                          return {
                            dataTheme: document.documentElement.dataset.theme,
                            primaryVar: getComputedStyle(document.documentElement).getPropertyValue('--primary').trim(),
                            backColor: bcs.color, backBg: bcs.backgroundColor,
                            backVisible: back.getBoundingClientRect().height >= 31,
                            mainActionSelector: btn ? (btn.getAttribute('data-testid') || btn.id || btn.textContent.trim()) : null,
                            mainActionColor: bbtn ? bbtn.color : null,
                            mainActionBg: bbtn ? bbtn.backgroundColor : null,
                            mainActionVisible: btn ? (btn.getBoundingClientRect().height > 0 && getComputedStyle(btn).visibility !== 'hidden') : false,
                          };
                        }"""
                    )
                    if brand == "jade" and scheme == "light":
                        shot_rel = f"UI验收/macOS-HIG/page-shell/{slug}-jade-light-1440x900.png"
                        assert (ROOT / shot_rel).is_file(), shot_rel
                    else:
                        shot_name = f"brand-{slug}-{brand}-{scheme}-1440x900.png"
                        page.screenshot(path=str(EVIDENCE_DIR / shot_name), full_page=False, animations="disabled")
                        shot_rel = store.add_screenshot(shot_name)
                    store.add_check(
                        "brand-matrix",
                        f"{path} 品牌与外观 {brand}/{scheme}",
                        {**m, "screenshot": shot_rel},
                        {
                            "theme_attr": m["dataTheme"] == expected_theme,
                            "back_visible": m["backVisible"] and m["backColor"] != m["backBg"],
                            "main_action_visible": m["mainActionVisible"] and bool(m["mainActionBg"]),
                        },
                        target=path,
                        viewport={"width": 1440, "height": 900},
                    )
                    _run_axe(page, store, f"{path} Header 范围@{brand}-{scheme}", f"{path} .ui-page-header ({brand}/{scheme})", ".ui-page-header", brand, scheme, related=True)
                    _run_axe(page, store, f"{path} 全页@{brand}-{scheme}", f"{path} document ({brand}/{scheme})", None, brand, scheme, related=True)

                page.goto(store.base_url + "/dev/components", wait_until="domcontentloaded")
                page.get_by_test_id("open-drawer-md").wait_for(state="visible")
                page.wait_for_timeout(300)
                for kind, open_sel, panel_sel in (
                    ("drawer", '[data-testid="open-drawer-md"]', ".ui-drawer-panel"),
                    ("dialog", '[data-testid="open-dialog-md"]', ".ui-dialog-panel"),
                    ("alert", '[data-testid="open-demo-alert"]', '[role="alertdialog"]'),
                ):
                    page.locator(open_sel).click()
                    page.locator(panel_sel).wait_for(state="visible")
                    page.wait_for_timeout(350)
                    footer_m = page.evaluate(
                        """(sel) => {
                          const p = document.querySelector(sel);
                          const f = p.querySelector('.ui-dialog-footer, .ui-drawer-footer');
                          if (!f) return { hasFooter: false };
                          const fcs = getComputedStyle(f);
                          const btns = Array.from(f.querySelectorAll('button')).map(b => {
                            const cs = getComputedStyle(b); const r = b.getBoundingClientRect();
                            return { text: b.textContent.trim(), bg: cs.backgroundColor, color: cs.color, h: r.height, x: r.x, visible: r.width > 0 && r.height > 0 };
                          });
                          return { hasFooter: true, bg: fcs.backgroundColor, borderTop: fcs.borderTopWidth, minH: fcs.minHeight, wrap: fcs.flexWrap, buttons: btns };
                        }""",
                        panel_sel,
                    )
                    danger_btns = [b for b in footer_m.get("buttons", []) if "删除" in b["text"] or "放弃" in b["text"]]
                    store.add_check(
                        "brand-overlay-chrome",
                        f"{kind} 底栏与按钮可见 {brand}/{scheme}",
                        footer_m,
                        {
                            "footer_visible_solid": bool(footer_m.get("hasFooter")) and footer_m.get("wrap") == "nowrap",
                            "cancel_and_primary_visible": len(footer_m.get("buttons", [])) >= 2 and all(b["visible"] for b in footer_m.get("buttons", [])),
                            "danger_visible_when_present": (not danger_btns and kind != "drawer") or all(b["visible"] for b in danger_btns),
                        },
                        target=f"{kind}@{brand}-{scheme}",
                        viewport={"width": 1440, "height": 900},
                    )
                    _run_axe(page, store, f"{kind}@{brand}-{scheme}", f"{kind} 打开态 ({brand}/{scheme})", panel_sel, brand, scheme)
                    if kind == "alert":
                        page.keyboard.press("Escape")
                    else:
                        page.locator(f"{panel_sel} .ui-close-btn").click()
                    page.locator(panel_sel).wait_for(state="detached", timeout=5000)
                    page.wait_for_timeout(120)
            finally:
                context.close()
    finally:
        store.flush()
    batch_checks = store.checks[before_checks:]
    batch_axe = store.axe_results[before_axe:]
    failed_checks = [c for c in batch_checks if not c["passed"]]
    failed_axe = [a for a in batch_axe if a["blocks_related_audit"] and not a["passed"]]
    assert not failed_checks, json.dumps(failed_checks, ensure_ascii=False, indent=2)[:4000]
    assert not failed_axe, json.dumps(
        [{"target": a["target"], "count": a["violations_count"], "rules": a["measured"]["rule_ids"], "violations": a["violations"]} for a in failed_axe],
        ensure_ascii=False,
        indent=2,
    )[:8000]


def test_03_overlays_sizes_and_alert(browser, store: AuditStore) -> None:
    context, page = _new_page(browser, store)
    before = len(store.checks)
    try:
        page.goto(store.base_url + "/dev/components", wait_until="domcontentloaded")
        page.get_by_test_id("open-drawer-sm").wait_for(state="visible")
        page.wait_for_timeout(350)

        for tier, expected_w in (("sm", 400), ("md", 560), ("lg", 720)):
            page.get_by_test_id(f"open-drawer-{tier}").click()
            page.locator(".ui-drawer-panel").wait_for(state="visible")
            page.wait_for_timeout(280)
            m = page.evaluate(
                """() => {
                  const p = document.querySelector('.ui-drawer-panel');
                  const h = p.querySelector('.ui-drawer-header');
                  const title = h.querySelector('h2.ui-drawer-title');
                  const close = h.querySelector('.ui-close-btn');
                  const body = p.querySelector('.ui-drawer-body');
                  const f = p.querySelector('.ui-drawer-footer');
                  const pcs = getComputedStyle(p), hcs = getComputedStyle(h), tcs = getComputedStyle(title), fcs = getComputedStyle(f);
                  const r = el => { const b = el.getBoundingClientRect(); return { x: b.x, y: b.y, top: b.top, w: b.width, h: b.height, right: b.right, bottom: b.bottom }; };
                  const buttons = Array.from(f.querySelectorAll('button')).map(b => ({ ...r(b), testid: b.getAttribute('data-testid') }));
                  return {
                    width: p.getBoundingClientRect().width, height: p.getBoundingClientRect().height,
                    maxWidth: parseFloat(pcs.maxWidth), maxWIsVw: pcs.maxWidth,
                    headerMinH: hcs.minHeight, headerActualH: h.getBoundingClientRect().height,
                    headerPadL: hcs.paddingLeft, headerPadR: hcs.paddingRight,
                    titleFont: tcs.fontSize, titleLine: tcs.lineHeight,
                    closeFirst: h.firstElementChild === close, closeSize: { w: r(close).w, h: r(close).h },
                    closeLeftOfTitle: r(close).x < r(title).x,
                    headerDomOrder: Array.from(h.children).map(c => c.className.toString().split(' ')[0]),
                    footerMinH: fcs.minHeight, footerActualH: r(f).h, footerWrap: fcs.flexWrap,
                    footerPadT: fcs.paddingTop, footerPadB: fcs.paddingBottom, footerPadL: fcs.paddingLeft, footerGap: fcs.columnGap,
                    footerShadow: fcs.boxShadow, footerBorderTop: fcs.borderTopWidth,
                    footerLast: p.lastElementChild === f, footerOutsideBody: !body.contains(f),
                    bodyBottom: r(body).bottom, footerTop: r(f).top, bodyAboveFooter: r(body).bottom <= r(f).top + 1,
                    buttons,
                    singleRowButtons: buttons.every(b => Math.abs((b.y + b.h / 2) - (buttons[0].y + buttons[0].h / 2)) <= 2),
                    dangerLeftGap: buttons[1].x - buttons[0].right,
                  };
                }"""
            )
            m["viewportW"] = page.evaluate("window.innerWidth")
            store.add_check(
                "overlay",
                f"Drawer {tier} 桌面尺寸与底栏结构",
                m,
                {
                    "width_tier": abs(m["width"] - expected_w) <= 1,
                    "height_100dvh": abs(m["height"] - 900) <= 1,
                    "header_60_20": m["headerMinH"] == "60px" and m["headerActualH"] >= 59.5 and m["headerPadL"] == "20px" and m["headerPadR"] == "20px",
                    "title_16_24": m["titleFont"] == "16px" and m["titleLine"] == "24px",
                    "close_first_28_left": m["closeFirst"] and m["closeLeftOfTitle"] and abs(m["closeSize"]["w"] - 28) <= 1 and abs(m["closeSize"]["h"] - 28) <= 1,
                    "footer_64_12_20_8_nowrap": m["footerMinH"] == "64px" and m["footerActualH"] >= 63.5 and m["footerWrap"] == "nowrap" and m["footerPadT"] == "12px" and m["footerPadB"] == "12px" and m["footerPadL"] == "20px" and m["footerGap"] == "8px",
                    "footer_fixed_outside_body": m["footerLast"] and m["footerOutsideBody"] and m["bodyAboveFooter"],
                    "danger_cancel_primary_order": [b["testid"] for b in m["buttons"]] == ["drawer-danger-btn", "drawer-cancel-btn", "drawer-primary-btn"] and m["singleRowButtons"] and m["dangerLeftGap"] > 20,
                    "shadow_and_border": m["footerBorderTop"] != "0px" and m["footerShadow"] != "none",
                },
                target=f"drawer-{tier}",
                viewport={"width": 1440, "height": 900},
            )
            shot = f"overlay-drawer-{tier}-1440x900.png"
            page.screenshot(path=str(EVIDENCE_DIR / shot), full_page=False, animations="disabled")
            store.add_screenshot(shot)

            page.set_viewport_size({"width": 390, "height": 844})
            page.wait_for_timeout(220)
            narrow = page.evaluate(
                """() => { const p = document.querySelector('.ui-drawer-panel'); const r = p.getBoundingClientRect(); return { x: r.x, w: r.width, right: r.right, innerW: window.innerWidth, scrollW: document.documentElement.scrollWidth }; }"""
            )
            store.add_check(
                "overlay",
                f"Drawer {tier} 390px 最大视口约束",
                narrow,
                {"fits_width": narrow["x"] >= -1 and narrow["right"] <= narrow["innerW"] + 1 and narrow["w"] <= narrow["innerW"] + 1, "no_page_h_overflow": narrow["scrollW"] <= narrow["innerW"]},
                target=f"drawer-{tier}@390",
                viewport={"width": 390, "height": 844},
            )
            page.set_viewport_size({"width": 1440, "height": 900})
            page.wait_for_timeout(180)
            page.locator(".ui-drawer-panel .ui-close-btn").click()
            page.locator(".ui-drawer-panel").wait_for(state="detached", timeout=5000)
            page.wait_for_timeout(120)

        for tier, expected_w in (("sm", 400), ("md", 560), ("lg", 720), ("xl", 880)):
            page.get_by_test_id(f"open-dialog-{tier}").click()
            page.locator(".ui-dialog-panel").wait_for(state="visible")
            page.wait_for_timeout(280)
            m = page.evaluate(
                """() => {
                  const p = document.querySelector('.ui-dialog-panel');
                  const h = p.querySelector('.ui-dialog-header');
                  const title = h.querySelector('h2.ui-dialog-title');
                  const close = h.querySelector('.ui-close-btn');
                  const body = p.querySelector('.ui-dialog-body');
                  const f = p.querySelector('.ui-dialog-footer');
                  const pcs = getComputedStyle(p), hcs = getComputedStyle(h), tcs = getComputedStyle(title), fcs = getComputedStyle(f);
                  const r = el => { const b = el.getBoundingClientRect(); return { x: b.x, y: b.y, w: b.width, h: b.height, right: b.right, bottom: b.bottom }; };
                  return {
                    width: r(p).w, maxHComputed: pcs.maxHeight, maxHPx: parseFloat(pcs.maxHeight), innerH: window.innerHeight,
                    headerMinH: hcs.minHeight, headerPadL: hcs.paddingLeft, titleFont: tcs.fontSize, titleLine: tcs.lineHeight,
                    closeLast: h.lastElementChild === close, closeRightOfTitle: r(close).x > r(title).x,
                    closeSize: { w: r(close).w, h: r(close).h },
                    footerMinH: fcs.minHeight, footerWrap: fcs.flexWrap, footerGap: fcs.columnGap, footerPadL: fcs.paddingLeft,
                    footerOutsideBody: !body.contains(f), footerFixed: f.parentElement === p,
                    role: p.getAttribute('role'), ariaModal: p.getAttribute('aria-modal'),
                  };
                }"""
            )
            store.add_check(
                "overlay",
                f"Dialog {tier} 尺寸、关闭与视口约束",
                m,
                {
                    "width_tier": abs(m["width"] - expected_w) <= 1,
                    "max_height_48": m["maxHPx"] <= m["innerH"] - 48 + 0.5 and abs(m["maxHPx"] - (m["innerH"] - 48)) <= 1,
                    "header_60_20_title16_24": m["headerMinH"] == "60px" and m["headerPadL"] == "20px" and m["titleFont"] == "16px" and m["titleLine"] == "24px",
                    "close_last_right_28": m["closeLast"] and m["closeRightOfTitle"] and abs(m["closeSize"]["w"] - 28) <= 1,
                    "footer_64_nowrap": m["footerMinH"] == "64px" and m["footerWrap"] == "nowrap" and m["footerGap"] == "8px" and m["footerPadL"] == "20px" and m["footerOutsideBody"] and m["footerFixed"],
                    "aria_dialog": m["role"] == "dialog" and m["ariaModal"] == "true",
                },
                target=f"dialog-{tier}",
                viewport={"width": 1440, "height": 900},
            )
            shot = f"overlay-dialog-{tier}-1440x900.png"
            page.screenshot(path=str(EVIDENCE_DIR / shot), full_page=False, animations="disabled")
            store.add_screenshot(shot)

            page.set_viewport_size({"width": 390, "height": 844})
            page.wait_for_timeout(200)
            narrow = page.evaluate(
                """() => { const r = document.querySelector('.ui-dialog-panel').getBoundingClientRect(); return { x: r.x, right: r.right, w: r.width, innerW: window.innerWidth, scrollW: document.documentElement.scrollWidth }; }"""
            )
            store.add_check(
                "overlay",
                f"Dialog {tier} 390px 左右 16px 边距",
                narrow,
                {
                    "left_margin_16": narrow["x"] >= 15 and abs(narrow["x"] - 16) <= 1,
                    "right_margin_16": narrow["right"] <= narrow["innerW"] - 15 and abs(narrow["right"] - (narrow["innerW"] - 16)) <= 1,
                    "no_page_h_overflow": narrow["scrollW"] <= narrow["innerW"],
                },
                target=f"dialog-{tier}@390",
                viewport={"width": 390, "height": 844},
            )
            page.set_viewport_size({"width": 1440, "height": 900})
            page.wait_for_timeout(180)
            page.locator(".ui-dialog-panel .ui-close-btn").click()
            page.locator(".ui-dialog-panel").wait_for(state="detached", timeout=5000)
            page.wait_for_timeout(120)

        # Alert 行为
        section = page.get_by_test_id("dev-overlay-examples")
        page.get_by_test_id("open-demo-alert").click()
        alert_loc = page.get_by_role("alertdialog", name="确认删除示例项")
        alert_loc.wait_for(state="visible")
        page.wait_for_timeout(280)
        alert_m = page.evaluate(
            """() => {
              const a = document.querySelector('[role="alertdialog"]');
              const h = a.querySelector('.ui-dialog-header');
              return { w: a.getBoundingClientRect().width, closeCount: a.querySelectorAll('.ui-close-btn').length, role: a.getAttribute('role'), ariaModal: a.getAttribute('aria-modal'), headerChildren: h.children.length, hasCancel: !!Array.from(a.querySelectorAll('button')).find(b => b.textContent.trim() === '取消'), hasResult: !!document.querySelector('[data-testid="demo-alert-confirm"]') };
            }"""
        )
        store.add_check("overlay", "Alert 400px 无叉号与明确按钮", alert_m, {
            "width_400": abs(alert_m["w"] - 400) <= 1,
            "no_close_x": alert_m["closeCount"] == 0,
            "alert_role_modal": alert_m["role"] == "alertdialog" and alert_m["ariaModal"] == "true",
            "explicit_cancel_result": alert_m["hasCancel"] and alert_m["hasResult"],
        }, target="alert")
        shot = "overlay-alert-1440x900.png"
        page.screenshot(path=str(EVIDENCE_DIR / shot), full_page=False, animations="disabled")
        store.add_screenshot(shot)

        before_action = section.get_attribute("data-demo-action")
        page.mouse.click(8, 300)
        page.wait_for_timeout(200)
        still_visible = alert_loc.is_visible()
        store.add_check("overlay", "Alert 遮罩点击不关闭", {"still_visible": still_visible}, {"overlay_keeps_open": still_visible}, target="alert")
        page.keyboard.press("Escape")
        alert_loc.wait_for(state="detached", timeout=5000)
        page.wait_for_timeout(150)
        after_esc_action = section.get_attribute("data-demo-action")
        store.add_check(
            "overlay",
            "Alert Escape 等同取消",
            {"action_before": before_action, "action_after_escape": after_esc_action},
            {"no_result_on_escape": before_action == after_esc_action},
            target="alert",
        )

        # 取消按钮与 Escape 效果一致（不执行结果）
        page.get_by_test_id("open-demo-alert").click()
        alert_loc.wait_for(state="visible")
        page.get_by_test_id("demo-alert-cancel").click()
        alert_loc.wait_for(state="detached", timeout=5000)
        page.wait_for_timeout(150)
        after_cancel_action = section.get_attribute("data-demo-action")
        store.add_check(
            "overlay",
            "Alert 取消按钮不执行结果",
            {"action_after_escape": after_esc_action, "action_after_cancel": after_cancel_action},
            {"cancel_equals_escape": after_cancel_action == after_esc_action},
            target="alert",
        )
    finally:
        _assert_checks(store, before)
        context.close()


def test_04_long_body_dirty_guard_and_focus_lock(browser, store: AuditStore) -> None:
    context, page = _new_page(browser, store)
    before = len(store.checks)
    try:
        page.goto(store.base_url + "/dev/components", wait_until="domcontentloaded")
        page.get_by_test_id("open-long-drawer").wait_for(state="visible")
        page.wait_for_timeout(350)

        long_trigger = page.get_by_test_id("open-long-drawer")
        long_trigger.focus()
        long_trigger.click()
        page.locator(".ui-drawer-panel").wait_for(state="visible")
        page.wait_for_timeout(280)

        lock_open = page.evaluate("() => ({ overflow: document.body.style.overflow, appInert: document.getElementById('app').hasAttribute('inert'), ariaModal: document.querySelector('.ui-drawer-panel').getAttribute('aria-modal') })")
        store.add_check(
            "focus-lock",
            "Drawer 打开锁定 body 滚动并设置 #app inert",
            lock_open,
            {"body_locked": lock_open["overflow"] == "hidden", "app_inert": lock_open["appInert"] and lock_open["ariaModal"] == "true"},
            target="long-body-drawer",
        )

        # Tab 焦点约束循环：连续按 24 次 Tab 均不离开抽屉面板
        outside_count = 0
        for _ in range(24):
            page.keyboard.press("Tab")
            inside = page.evaluate("() => document.querySelector('.ui-drawer-panel').contains(document.activeElement)")
            if not inside:
                outside_count += 1
        store.add_check("focus-lock", "Tab 焦点约束在抽屉内循环", {"outside_hits": outside_count}, {"focus_trapped": outside_count == 0}, target="long-body-drawer")

        non_occlusion = page.evaluate(
            """() => {
              const p = document.querySelector('.ui-drawer-panel');
              const body = p.querySelector('.ui-drawer-body');
              const f = p.querySelector('.ui-drawer-footer');
              const input = document.getElementById('long-body-last-input');
              const footerTopBefore = f.getBoundingClientRect().top;
              body.scrollTop = body.scrollHeight;
              input.focus({ preventScroll: false });
              const ir = input.getBoundingClientRect(), fr = f.getBoundingClientRect(), br = body.getBoundingClientRect();
              return {
                activeIsInput: document.activeElement === input,
                inputTop: ir.top, inputBottom: ir.bottom, bodyTop: br.top, bodyBottom: br.bottom, footerTop: fr.top,
                footerFixedDuringScroll: Math.abs(footerTopBefore - fr.top) <= 1,
                insideBodyViewport: ir.top >= br.top - 1 && ir.bottom <= br.bottom + 1,
                inputAboveFooter: ir.bottom <= fr.top + 1,
              };
            }"""
        )
        store.add_check("long-body", "长正文滚到底聚焦末尾输入不被底栏遮挡", non_occlusion, {
            "active_input": non_occlusion["activeIsInput"],
            "input_above_footer": non_occlusion["inputAboveFooter"],
            "fully_visible_in_body": non_occlusion["insideBodyViewport"],
            "footer_stays_fixed": non_occlusion["footerFixedDuringScroll"],
        }, target="long-body-drawer")
        shot = "overlay-long-body-bottom-focus.png"
        page.screenshot(path=str(EVIDENCE_DIR / shot), full_page=False)
        store.add_screenshot(shot)

        page.keyboard.press("Escape")
        page.locator(".ui-drawer-panel").wait_for(state="detached", timeout=5000)
        page.wait_for_timeout(180)
        after_close = page.evaluate(
            """() => ({
              overflow: document.body.style.overflow,
              appInert: document.getElementById('app') ? document.getElementById('app').hasAttribute('inert') : null,
              activeTestId: document.activeElement ? document.activeElement.getAttribute('data-testid') : null,
            })"""
        )
        store.add_check("focus-lock", "Drawer Escape 关闭后恢复滚动锁与焦点返回触发器", after_close, {
            "overflow_restored": after_close["overflow"] != "hidden",
            "app_inert_restored": after_close["appInert"] is False,
            "focus_returned_to_trigger": after_close["activeTestId"] == "open-long-drawer",
        }, target="long-body-drawer")

        # Dirty guard 全流程
        drawer_sel = ".ui-drawer-panel"
        alert_sel = '[role="alertdialog"]'
        draft_val = "未保存的新草稿标题"

        page.get_by_test_id("open-dirty-drawer").click()
        page.locator(drawer_sel).wait_for(state="visible")
        page.wait_for_timeout(260)
        page.locator(f"{drawer_sel} .ui-close-btn").click()
        page.locator(drawer_sel).wait_for(state="detached", timeout=5000)
        page.wait_for_timeout(120)
        store.add_check("dirty-guard", "无修改时关闭叉号直接关闭不弹确认", {"drawer_count": page.locator(drawer_sel).count(), "alert_count": page.locator(alert_sel).count()}, {"closed_clean": page.locator(drawer_sel).count() == 0 and page.locator(alert_sel).count() == 0}, target="dirty-drawer")

        # 1) Escape 在抽屉上直接触发 dirty guard
        page.get_by_test_id("open-dirty-drawer").click()
        page.locator(drawer_sel).wait_for(state="visible")
        page.locator("input#dirty-draft-input").fill(draft_val)
        page.keyboard.press("Escape")
        page.locator(alert_sel).wait_for(state="visible")
        page.wait_for_timeout(200)
        s1 = page.evaluate(
            """(draft) => {
              const d = document.querySelector('.ui-drawer-panel');
              const a = document.querySelector('[role="alertdialog"]');
              return { drawerOpen: !!d, alertOpen: !!a, inputValue: document.getElementById('dirty-draft-input').value === draft, guardCancel: !!a.querySelector('[data-testid="dirty-guard-cancel"]'), guardDiscard: !!a.querySelector('[data-testid="dirty-guard-discard"]') };
            }""",
            draft_val,
        )
        store.add_check("dirty-guard", "未保存时按 Escape 弹出确认而不直接丢弃", s1, {
            "drawer_kept_open": s1["drawerOpen"],
            "alert_shown": s1["alertOpen"],
            "draft_preserved": s1["inputValue"],
            "guard_buttons": s1["guardCancel"] and s1["guardDiscard"],
        }, target="dirty-drawer")
        shot = "overlay-dirty-guard-confirm.png"
        page.screenshot(path=str(EVIDENCE_DIR / shot), full_page=False, animations="disabled")
        store.add_screenshot(shot)

        # 2) Alert 打开时再按 Escape 只关闭栈顶 Alert，draft 保留且焦点回到抽屉内
        page.keyboard.press("Escape")
        page.locator(alert_sel).wait_for(state="detached", timeout=5000)
        page.wait_for_timeout(200)
        s2 = page.evaluate(
            """(draft) => ({
              drawerOpen: !!document.querySelector('.ui-drawer-panel'),
              alertOpen: !!document.querySelector('[role="alertdialog"]'),
              inputValue: document.getElementById('dirty-draft-input').value === draft,
              focusInsideDrawer: document.querySelector('.ui-drawer-panel').contains(document.activeElement),
              activeTag: document.activeElement ? (document.activeElement.tagName + ':' + (document.activeElement.getAttribute('aria-label') || document.activeElement.id || document.activeElement.textContent.trim().slice(0, 12))) : null,
            })""",
            draft_val,
        )
        store.add_check("dirty-guard", "栈顶 Alert 的 Escape 等同取消并恢复抽屉内焦点", s2, {
            "drawer_still_open": s2["drawerOpen"] and not s2["alertOpen"],
            "draft_kept": s2["inputValue"],
            "focus_back_in_drawer": s2["focusInsideDrawer"],
        }, target="dirty-drawer")

        # 3) 遮罩点击触发同一 guard，点取消保留草稿
        page.mouse.click(60, 450)
        page.locator(alert_sel).wait_for(state="visible")
        page.locator('[data-testid="dirty-guard-cancel"]').click()
        page.locator(alert_sel).wait_for(state="detached", timeout=5000)
        page.wait_for_timeout(160)
        s3 = page.evaluate(
            """(draft) => ({ drawerOpen: !!document.querySelector('.ui-drawer-panel'), inputKept: document.getElementById('dirty-draft-input').value === draft })""",
            draft_val,
        )
        store.add_check("dirty-guard", "遮罩点击触发 dirty guard 且取消保留草稿", s3, {"guard_from_overlay_and_cancel_kept": s3["drawerOpen"] and s3["inputKept"]}, target="dirty-drawer")

        # 4) 左上关闭叉号同样触发 guard，确认放弃后关闭并还原草稿
        page.locator(f"{drawer_sel} .ui-close-btn").click()
        page.locator(alert_sel).wait_for(state="visible")
        page.locator('[data-testid="dirty-guard-discard"]').click()
        page.locator(alert_sel).wait_for(state="detached", timeout=5000)
        page.locator(drawer_sel).wait_for(state="detached", timeout=5000)
        page.wait_for_timeout(180)
        s4 = page.evaluate(
            "() => ({ drawerOpen: !!document.querySelector('.ui-drawer-panel'), alertOpen: !!document.querySelector('[role=\"alertdialog\"]'), overflow: document.body.style.overflow, appInert: document.getElementById('app').hasAttribute('inert'), action: document.querySelector('[data-testid=\"dev-overlay-examples\"]').dataset.demoAction })"
        )
        store.add_check("dirty-guard", "左上关闭叉号触发 guard 且放弃后完全关闭并释放锁", s4, {
            "both_closed": not s4["drawerOpen"] and not s4["alertOpen"],
            "lock_released": s4["overflow"] != "hidden" and not s4["appInert"],
            "discard_recorded": s4["action"] == "dirty-discarded",
        }, target="dirty-drawer")

        # 5) 保存草稿走主操作直接关闭且不弹确认
        page.get_by_test_id("open-dirty-drawer").click()
        page.locator(drawer_sel).wait_for(state="visible")
        page.locator("input#dirty-draft-input").fill("已保存的草稿标题")
        page.locator('[data-testid="dirty-save-btn"]').click()
        page.locator(drawer_sel).wait_for(state="detached", timeout=5000)
        page.wait_for_timeout(150)
        s5 = page.evaluate(
            "() => ({ savedDraft: document.querySelector('[data-testid=\"dev-overlay-examples\"]').dataset.savedDraft, alertOpen: !!document.querySelector('[role=\"alertdialog\"]'), overflow: document.body.style.overflow })"
        )
        store.add_check("dirty-guard", "保存主操作不弹确认并保存草稿", s5, {
            "saved_value": s5["savedDraft"] == "已保存的草稿标题",
            "no_guard_alert": not s5["alertOpen"],
            "lock_released": s5["overflow"] != "hidden",
        }, target="dirty-drawer")
    finally:
        _assert_checks(store, before)
        context.close()


def _motion_probe(page: Page) -> dict:
    return page.evaluate(
        """() => {
          const ms = v => String(v).split(',').map(s => parseFloat(s.trim()) * 1000);
          const props = v => String(v).split(',').map(s => s.trim()).filter(Boolean);
          function measureDrawer(cls) {
            const el = document.createElement('aside');
            el.className = 'glass-surface ui-drawer-panel ' + cls;
            el.style.cssText = 'visibility:hidden;pointer-events:none;';
            document.body.appendChild(el);
            const cs = getComputedStyle(el);
            const r = { durationsMs: ms(cs.transitionDuration), props: props(cs.transitionProperty), transform: cs.transform, opacity: cs.opacity };
            el.remove();
            return r;
          }
          function measureDialog(cls) {
            const wrap = document.createElement('div');
            wrap.className = cls;
            const inner = document.createElement('div');
            inner.className = 'glass-surface ui-dialog-panel';
            inner.style.cssText = 'visibility:hidden;';
            wrap.appendChild(inner);
            document.body.appendChild(wrap);
            const cs = getComputedStyle(inner);
            const r = { durationsMs: ms(cs.transitionDuration), props: props(cs.transitionProperty), transform: cs.transform, opacity: cs.opacity };
            wrap.remove();
            return r;
          }
          return {
            drawerEnter: measureDrawer('drawer-panel-enter-active drawer-panel-enter-from'),
            drawerLeave: measureDrawer('drawer-panel-leave-active drawer-panel-leave-to'),
            dialogEnter: measureDialog('ui-dialog-enter-active ui-dialog-enter-from'),
            dialogLeave: measureDialog('ui-dialog-leave-active ui-dialog-leave-to'),
          };
        }"""
    )


def _tx_of(transform: str) -> float:
    if transform == "none" or not transform.startswith("matrix"):
        return 0.0
    parts = transform.strip("matrix() ").split(",")
    return float(parts[4]) if len(parts) >= 6 else 0.0


def _ty_of(transform: str) -> float:
    if transform == "none" or not transform.startswith("matrix"):
        return 0.0
    parts = transform.strip("matrix() ").split(",")
    return float(parts[5]) if len(parts) >= 6 else 0.0


def test_05_motion_and_assistive_modes(browser, store: AuditStore) -> None:
    context, page = _new_page(browser, store)
    before = len(store.checks)
    try:
        page.goto(store.base_url + "/dev/components", wait_until="domcontentloaded")
        page.get_by_test_id("open-drawer-md").wait_for(state="visible")
        page.wait_for_timeout(350)

        normal = _motion_probe(page)
        normal_cond: dict[str, bool] = {}
        for key, dur, axis, expect_offset in (
            ("drawerEnter", 200, "x", 16),
            ("drawerLeave", 160, "x", 16),
            ("dialogEnter", 200, "y", 4),
            ("dialogLeave", 160, "y", 4),
        ):
            p = normal[key]
            off = _tx_of(p["transform"]) if axis == "x" else _ty_of(p["transform"])
            normal_cond[f"{key}_duration"] = len(p["durationsMs"]) > 0 and all(abs(d - dur) <= 0.5 for d in p["durationsMs"])
            normal_cond[f"{key}_props_only_opacity_transform"] = set(p["props"]) == {"opacity", "transform"}
            normal_cond[f"{key}_offset"] = abs(off - expect_offset) <= 0.5 and p["opacity"] == "0"
        store.add_check("motion", "Drawer/Dialog enter 200ms leave 160ms 仅 opacity/transform", normal, normal_cond, target="ui-overlays")

        # 真实运行时的 Web Animations 实测：点击打开立即采样正在运行的过渡
        page.get_by_test_id("open-drawer-lg").click()
        page.wait_for_function(
            "() => { const el = document.querySelector('.ui-drawer-panel'); return el && el.getAnimations().filter(a => !!a.transitionProperty).length >= 2; }",
            timeout=3000,
        )
        live_enter = page.evaluate(
            """() => document.querySelector('.ui-drawer-panel').getAnimations().filter(a => !!a.transitionProperty).map(a => ({ property: a.transitionProperty, duration: a.effect.getComputedTiming().duration }))"""
        )
        page.wait_for_timeout(260)
        page.locator(".ui-drawer-panel .ui-close-btn").click()
        page.wait_for_function(
            "() => { const el = document.querySelector('.ui-drawer-panel'); return el && el.getAnimations().filter(a => !!a.transitionProperty).length >= 2; }",
            timeout=3000,
        )
        live_leave = page.evaluate(
            """() => { const el = document.querySelector('.ui-drawer-panel'); return el ? el.getAnimations().filter(a => !!a.transitionProperty).map(a => ({ property: a.transitionProperty, duration: a.effect.getComputedTiming().duration })) : []; }"""
        )
        page.locator(".ui-drawer-panel").wait_for(state="detached", timeout=5000)
        enter_durs = [float(a["duration"]) for a in live_enter]
        leave_durs = [float(a["duration"]) for a in live_leave]
        store.add_check(
            "motion",
            "运行时 Drawer 面板 Web Animations 过渡时长",
            {"enter": live_enter, "leave": live_leave},
            {
                "enter_running_200": len(enter_durs) > 0 and all(abs(d - 200) <= 0.5 for d in enter_durs),
                "leave_running_160": len(leave_durs) > 0 and all(abs(d - 160) <= 0.5 for d in leave_durs),
                "props_only_opacity_transform": {a["property"] for a in live_enter + live_leave} == {"opacity", "transform"},
            },
            target="ui-drawer-live",
        )

        # Reduce Motion（系统媒体与根类两种路径）
        page.emulate_media(reduced_motion="reduce")
        page.wait_for_timeout(120)
        rm_media = _motion_probe(page)
        page.evaluate("document.documentElement.classList.add('reduce-motion')")
        rm_class = _motion_probe(page)
        page.evaluate("document.documentElement.classList.remove('reduce-motion')")
        for label, data in (("系统 prefers-reduced-motion", rm_media), ("根类 .reduce-motion", rm_class)):
            conds: dict[str, bool] = {}
            for key in ("drawerEnter", "drawerLeave", "dialogEnter", "dialogLeave"):
                d = data[key]
                conds[f"{key}_le_1ms"] = len(d["durationsMs"]) > 0 and all(v <= 1.001 for v in d["durationsMs"])
                conds[f"{key}_no_offset"] = d["transform"] == "none"
            store.add_check("motion", f"Reduce Motion（{label}）<=1ms 且无位移", data, conds, target=label)
        page.emulate_media(reduced_motion="no-preference")

        # Reduce Transparency：CDP 模拟真实媒体特性，并在结束后复位验证模糊恢复
        page.goto(store.base_url + "/settings", wait_until="domcontentloaded")
        expect(page.locator("#environment-switch")).to_be_visible()
        page.wait_for_timeout(350)
        cdp = context.new_cdp_session(page)
        cdp.send("Emulation.setEmulatedMedia", {"features": [{"name": "prefers-reduced-transparency", "value": "reduce"}]})
        page.wait_for_timeout(150)
        rt = page.evaluate(
            """() => {
              const rootCs = getComputedStyle(document.documentElement);
              const header = document.querySelector('.settings-header');
              const hcs = getComputedStyle(header);
              return {
                mediaMatches: matchMedia('(prefers-reduced-transparency: reduce)').matches,
                glassStrongVar: rootCs.getPropertyValue('--glass-strong').trim(),
                surfaceVar: rootCs.getPropertyValue('--surface').trim(),
                headerBg: hcs.backgroundColor, headerBlur: hcs.backdropFilter,
              };
            }"""
        )
        store.add_check("assistive", "Reduce Transparency 下配置吸顶实底回退", rt, {
            "media_active": rt["mediaMatches"],
            "glass_token_solid": rt["glassStrongVar"] == rt["surfaceVar"],
            "header_no_blur": rt["headerBlur"] == "none" or rt["headerBlur"] == "",
        }, target="/settings")
        page.goto(store.base_url + "/dev/components", wait_until="domcontentloaded")
        page.get_by_test_id("open-dialog-md").wait_for(state="visible")
        page.get_by_test_id("open-dialog-md").click()
        page.locator(".ui-dialog-panel").wait_for(state="visible")
        page.wait_for_timeout(260)
        rt_dialog = page.evaluate(
            """() => {
              const p = document.querySelector('.ui-dialog-panel');
              const cs = getComputedStyle(p);
              return { bg: cs.backgroundColor, blur: cs.backdropFilter, rgba: cs.backgroundColor.startsWith('rgba') };
            }"""
        )
        store.add_check("assistive", "Reduce Transparency 下 Dialog 面板实底无模糊", rt_dialog, {
            "no_blur": rt_dialog["blur"] == "none" or rt_dialog["blur"] == "",
            "opaque_bg": not rt_dialog["rgba"],
        }, target="dialog-reduce-transparency")
        shot = "assistive-reduced-transparency-dialog.png"
        page.screenshot(path=str(EVIDENCE_DIR / shot), full_page=False)
        store.add_screenshot(shot)
        page.locator(".ui-dialog-panel .ui-close-btn").click()
        page.locator(".ui-dialog-panel").wait_for(state="detached", timeout=5000)
        cdp.send("Emulation.setEmulatedMedia", {"features": [{"name": "prefers-reduced-transparency", "value": ""}]})
        page.get_by_test_id("open-dialog-md").click()
        page.locator(".ui-dialog-panel").wait_for(state="visible")
        page.wait_for_timeout(260)
        blur_restored = page.evaluate("() => getComputedStyle(document.querySelector('.ui-dialog-panel')).backdropFilter")
        store.add_check("assistive", "关闭 Reduce Transparency 后玻璃模糊恢复", {"backdropFilter": blur_restored}, {"blur_restored": "blur(" in blur_restored}, target="dialog-default-glass")
        page.locator(".ui-dialog-panel .ui-close-btn").click()
        page.locator(".ui-dialog-panel").wait_for(state="detached", timeout=5000)

        # Forced Colors active：环境分段选中 Highlight 外框、焦点可见、控件可见
        page.emulate_media(forced_colors="active")
        page.goto(store.base_url + "/settings", wait_until="domcontentloaded")
        expect(page.locator("#environment-switch")).to_be_visible()
        page.wait_for_timeout(300)
        fc_settings = page.evaluate(
            """() => {
              const activeBtn = document.querySelector('#environment-switch button[aria-pressed="true"]');
              const cs = getComputedStyle(activeBtn);
              const back = document.querySelector('.settings-header .ui-back-link');
              const br = back.getBoundingClientRect();
              return {
                mediaActive: matchMedia('(forced-colors: active)').matches,
                outlineStyle: cs.outlineStyle, outlineWidth: cs.outlineWidth, outlineColor: cs.outlineColor,
                backVisible: br.width > 0 && br.height > 0, backColor: getComputedStyle(back).color,
                envH: document.getElementById('environment-switch').getBoundingClientRect().height,
              };
            }"""
        )
        store.add_check("assistive", "forced-colors 下分段选中项外框与返回可见", fc_settings, {
            "media_active": fc_settings["mediaActive"],
            "outline_solid_2px": fc_settings["outlineStyle"] == "solid" and float(fc_settings["outlineWidth"].replace("px", "")) >= 2,
            "back_visible": fc_settings["backVisible"],
            "env_control_visible": abs(fc_settings["envH"] - 32) <= 1,
        }, target="/settings")

        page.goto(store.base_url + "/dev/components", wait_until="domcontentloaded")
        page.get_by_test_id("open-dialog-md").wait_for(state="visible")
        page.keyboard.press("Tab")
        page.get_by_test_id("open-dialog-md").click()
        page.locator(".ui-dialog-panel").wait_for(state="visible")
        page.wait_for_timeout(260)
        fc_dialog = page.evaluate(
            """() => {
              const p = document.querySelector('.ui-dialog-panel');
              const close = p.querySelector('.ui-close-btn');
              const svg = close.querySelector('svg').getBoundingClientRect();
              return { closeColor: getComputedStyle(close).color, svgW: svg.width, svgH: svg.height, closeVisible: close.getBoundingClientRect().width === 28 };
            }"""
        )
        page.locator(".ui-dialog-panel .ui-close-btn").focus()
        page.keyboard.press("Tab")
        page.keyboard.press("Shift+Tab")
        focus_style = page.evaluate(
            """() => { const el = document.activeElement; const cs = getComputedStyle(el); return { insideDialog: document.querySelector('.ui-dialog-panel').contains(el), tag: el.tagName, outlineStyle: cs.outlineStyle, outlineWidth: cs.outlineWidth }; }"""
        )
        store.add_check("assistive", "forced-colors 下对话框叉号与键盘焦点可见", {"close": fc_dialog, "focus": focus_style}, {
            "close_28_svg16": fc_dialog["closeVisible"] and abs(fc_dialog["svgW"] - 16) <= 0.5 and abs(fc_dialog["svgH"] - 16) <= 0.5,
            "focus_inside_dialog": focus_style["insideDialog"],
            "focus_outline_visible": focus_style["outlineStyle"] != "none" and float(focus_style["outlineWidth"].replace("px", "")) > 0,
        }, target="dialog-forced-colors")
        shot = "assistive-forced-colors-dialog.png"
        page.screenshot(path=str(EVIDENCE_DIR / shot), full_page=False)
        store.add_screenshot(shot)
        page.emulate_media(forced_colors="none")
    finally:
        _assert_checks(store, before)
        context.close()


def test_06_axe_targeted_scope(browser, store: AuditStore) -> None:
    """核对四页全文档 + 代表 Drawer/Dialog/Alert axe 全部零违规，确保 audit.json 无未通过项。"""

    context, page = _new_page(browser, store, brand="jade", scheme="light")
    try:
        for path, slug, _title in PAGES:
            _open_app_page(page, store, path, slug)
            entry = _run_axe(page, store, f"{path} 全文档终检", f"{path} document", None, "jade", "light", related=True)
            assert entry["passed"], json.dumps(entry["violations"], ensure_ascii=False, indent=2)

        page.goto(store.base_url + "/dev/components", wait_until="domcontentloaded")
        page.get_by_test_id("open-drawer-md").wait_for(state="visible")
        for kind, open_sel, panel_sel in (
            ("drawer", '[data-testid="open-drawer-md"]', ".ui-drawer-panel"),
            ("dialog", '[data-testid="open-dialog-lg"]', ".ui-dialog-panel"),
            ("alert", '[data-testid="open-demo-alert"]', '[role="alertdialog"]'),
        ):
            page.locator(open_sel).click()
            page.locator(panel_sel).wait_for(state="visible")
            page.wait_for_timeout(320)
            entry = _run_axe(page, store, f"representative {kind} jade-light", f"代表 {kind} (jade/light)", panel_sel, "jade", "light", related=True)
            assert entry["passed"], json.dumps(entry["violations"], ensure_ascii=False, indent=2)
            if kind == "alert":
                page.keyboard.press("Escape")
            else:
                page.locator(f"{panel_sel} .ui-close-btn").click()
            page.locator(panel_sel).wait_for(state="detached", timeout=5000)
            page.wait_for_timeout(120)
    finally:
        store.flush()
        context.close()
    summary = store.summary()
    assert summary["axe_runs_with_violations"] == 0 and summary["axe_total_violations"] == 0, json.dumps(summary, ensure_ascii=False, indent=2)
