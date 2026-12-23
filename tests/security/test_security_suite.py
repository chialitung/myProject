from __future__ import annotations

import socket
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.api.ai import get_ai_gateway_dep
from app.api.data_mgmt import router as data_mgmt_router
from app.errors import AppError
from app.main import DIST_DIR, create_app
from app.modules.ai.errors import AiProviderError
from app.modules.ai.gateway import AiGateway, FakeProvider
from app.modules.migration.from_backup import validate_backup_file
from app.modules.workspace.application.handlers import create_module, create_stage
from app.platform.config import paths_for_db
from app.platform.db import engine
from app.platform.db.uow import UnitOfWork
from app.platform.http.ssrf import SSRFError, validate_url
from app.platform import sandbox
from tests.router_test_utils import build_test_app, mount_routers

FAKE_KEY = "sk-testFAKEKEY1234567890ABCDEF"
XSS = "<script>alert(1)</script><img src=x onerror=alert(1)>"


@pytest.fixture
def sec_client(tmp_path):
    db_path = tmp_path / "db" / "board.sqlite3"
    app = create_app(db_path, start_background=False, enable_jobs=False)

    @app.get("/api/v2/_sec_boom")
    def _boom():
        raise RuntimeError(f"unhandled secret leak {FAKE_KEY}")

    mount_routers(app, [data_mgmt_router])

    with TestClient(app, raise_server_exceptions=False) as client:
        token = client.get("/api/v2/session").json()["data"]["csrf_token"]
        headers = {"X-CSRF-Token": token, "X-Requested-With": "XMLHttpRequest"}
        with UnitOfWork(db_path) as uow:
            m = create_module(uow, {"name": "安全模块", "code": "SEC"})
            s = create_stage(uow, {
                "module_id": m["id"], "stage_key": "dev", "name": "开发实施",
                "plan_start": "2026-12-01", "plan_end": "2026-12-20",
            })
        yield client, headers, db_path, m["id"], s["id"]


def test_xss_payload_stored_and_returned_verbatim(sec_client):
    client, h, db_path, mid, sid = sec_client
    r = client.post("/api/v2/records", json={
        "kind": "task",
        "data": {
            "module_id": mid, "stage_id": sid, "title": XSS,
            "detail": XSS, "owner": XSS, "due_date": "2026-12-20", "status": "todo",
        },
    }, headers={**h, "Idempotency-Key": "xss-1"})
    assert r.status_code == 201, r.text
    tid = r.json()["data"]["id"]
    g = client.get(f"/api/v2/records/task/{tid}")
    assert g.status_code == 200
    assert g.headers["content-type"].startswith("application/json")
    item = g.json()["data"]
    assert item["title"] == XSS and item["detail"] == XSS and item["owner"] == XSS


def test_csrf_and_origin_matrix_real_endpoints(sec_client):
    client, h, *_ = sec_client
    s = client.get("/api/v2/session")
    csrf_cookie = client.cookies.get("tm2_csrf")
    body_mod = {"name": "CSRF测试模块"}

    variants = [
        {},  # nothing at all
        {"Cookie": f"tm2_csrf={csrf_cookie}"},  # cookie only, no header
        {"X-Requested-With": "XMLHttpRequest"},  # missing cookie/token pair
        {"X-CSRF-Token": "wrong-token", "X-Requested-With": "XMLHttpRequest"},
        {"X-CSRF-Token": csrf_cookie, "Cookie": f"tm2_csrf={csrf_cookie}"},  # no X-Requested-With
        {**h, "Origin": "https://evil.example"},
        {**h, "Origin": "http://evil.example"},
    ]
    targets = [
        ("POST", "/api/v2/modules", body_mod, {"Idempotency-Key": "csrf-m1"}),
        ("POST", "/api/v2/records", {"kind": "task", "data": {}}, {"Idempotency-Key": "csrf-r1"}),
        ("PATCH", "/api/v2/records/task/1", {"changes": {"title": "x"}}, {"If-Match": '"rev-1"'}),
        ("DELETE", "/api/v2/views/v1", None, {"If-Match": '"rev-1"'}),
        ("POST", "/api/v2/import/preview", {"json_data": {"modules": [], "stages": []}}, {}),
        ("POST", "/api/v2/import/apply", {"json_data": {"modules": [], "stages": []}, "mode": "merge"}, {"If-Match": '"rev-1"'}),
        ("POST", "/api/v2/backups", {}, {}),
        ("POST", "/api/v2/exports/json", {}, {}),
        ("PUT", "/api/v2/settings/ai", {"enabled": False}, {}),
    ]
    for method, url, payload, extra in targets:
        for variant in variants:
            hdrs = {**variant, **extra}
            resp = client.request(method, url, json=payload if method != "DELETE" else None, headers=hdrs)
            assert resp.status_code == 403, (method, url, variant, resp.status_code)
            assert resp.json()["error"]["code"] == "csrf_failed"

    # Ensure cookie jar wasn't poisoned into breaking valid requests afterwards.
    assert client.cookies.get("tm2_csrf") == csrf_cookie
    assert s.status_code == 200


def test_no_get_write_routes_and_if_match_enforced(sec_client):
    client, h, db_path, *_ = sec_client
    spec = client.get("/openapi.json").json()
    paths = spec["paths"]
    assert "get" not in paths.get("/api/v2/import/apply", {})
    assert "get" not in paths.get("/api/v2/import/preview", {})
    assert "get" not in paths.get("/api/v2/exports/json", {})
    assert "post" in paths.get("/api/v2/backups", {}) and paths["/api/v2/backups"]["get"]["summary"] != ""

    # GET on POST-only write endpoints never performs writes (405 or 404).
    with engine.connection(db_path, readonly=True) as conn:
        rev_before = int(engine.current_revision(conn))
        cnt_before = int(conn.execute("SELECT COUNT(*) FROM modules").fetchone()[0])
    for url in ("/api/v2/import/apply", "/api/v2/import/preview", "/api/v2/exports/json", "/api/v2/modules"):
        resp = client.get(url)
        assert resp.status_code in (200, 404, 405, 422)
    with engine.connection(db_path, readonly=True) as conn:
        assert int(engine.current_revision(conn)) == rev_before
        assert int(conn.execute("SELECT COUNT(*) FROM modules").fetchone()[0]) == cnt_before

    # Missing If-Match on PATCH and import/apply returns 428.
    assert client.patch("/api/v2/records/task/1", json={"changes": {"title": "x"}}, headers=h).status_code == 428
    assert client.post("/api/v2/import/apply", json={"json_data": {"modules": [], "stages": [], "tasks": []}}, headers=h).status_code == 428


def test_path_traversal_symlink_hardlink_guards(sec_client, tmp_path):
    client, h, db_path, *_ = sec_client
    for fname in ("../../etc/passwd", "..%2F..%2Fetc%2Fpasswd", "a%2Fb", "....//etc/passwd", "%2e%2e%2f%2e%2e%2fetc%2fpasswd"):
        r = client.get(f"/api/v2/exports/download/{fname}")
        assert r.status_code in (400, 404, 405, 422)
        assert b"root:" not in r.content
        rb = client.get(f"/api/v2/backups/{fname}/download")
        assert rb.status_code in (400, 404, 405, 422)
        assert b"root:" not in rb.content

    outside_dir = tmp_path / "outside"
    outside_dir.mkdir()
    secret_file = outside_dir / "secret.sqlite3"
    secret_file.write_bytes(b"not really sqlite")

    # Symlink escape for ensure_writable.
    sym_dir = tmp_path / "runtime-root"
    sym_dir.mkdir()
    escape_link = sym_dir / "escape"
    escape_link.symlink_to(outside_dir)
    with pytest.raises(AppError):
        sandbox.ensure_writable(escape_link / "sub" / "f.json", sym_dir)
    with pytest.raises(AppError):
        sandbox.ensure_writable(tmp_path / ".." / "outside" / "f.json", sym_dir)

    # Hardlink to outside file placed in backups dir under valid backup name: rejected.
    bdir = paths_for_db(db_path).backups_dir
    hard_name = "backup-20261222-120000-cafebabe.sqlite3"
    os_link(bdir / hard_name, secret_file)
    assert client.get(f"/api/v2/backups/{hard_name}/download").status_code == 404
    rr = client.post("/api/v2/backups/restore-check", json={"file_name": hard_name}, headers=h)
    assert rr.status_code == 404

    # Hardlink / symlink for offline migrate-from-backup source rejected.
    bak_link = tmp_path / "hardlink-src.sqlite3"
    os_link(bak_link, secret_file)
    with pytest.raises(AppError):
        validate_backup_file(bak_link)
    bak_sym = tmp_path / "symlink-src.sqlite3"
    bak_sym.symlink_to(secret_file)
    with pytest.raises(AppError):
        validate_backup_file(bak_sym)


def os_link(dst: Path, src: Path) -> None:
    import os

    os.link(src, dst)


def test_ssrf_private_linklocal_decimal_octal_hex_ipv6_mapped_and_local_provider(sec_client):
    client, h = sec_client[0], sec_client[1]

    # Pure validator: link-local / metadata IP in decimal, hex, octal, IPv6-mapped forms blocked.
    for u in (
        "http://169.254.169.254/latest",
        "http://2852039166/latest",  # decimal 169.254.169.254
        "http://0xa9fea9fe/latest",  # hex
        "http://0251.0376.0251.0376/latest",  # octal
        "http://[::ffff:169.254.169.254]/latest",  # IPv4-mapped IPv6
    ):
        with pytest.raises(SSRFError):
            validate_url(u, allow_loopback=True, resolve_dns=False)

    # Decimal / octal loopback bypass also blocked when loopback disallowed.
    for u in ("http://2130706433/", "http://0177.0.0.1/", "http://0x7f000001/"):
        with pytest.raises(SSRFError):
            validate_url(u, allow_loopback=False, resolve_dns=False)

    # DNS rebinding to private IP blocked when DNS resolution enabled.
    def fake_resolver(host, port, type=0):
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("192.168.10.20", port))]

    with pytest.raises(SSRFError):
        validate_url(
            "http://allowed.example/", allowed_hosts=["allowed.example"],
            resolve_dns=True, resolver=fake_resolver,
        )

    # API layer: private/link-local URLs and non-whitelisted domains rejected with 422.
    for u in (
        "http://10.1.2.3/v1", "http://192.168.1.1/v1", "http://172.16.5.5/v1",
        "http://169.254.169.254/latest", "http://2852039166/latest",
        "http://not-whitelisted.example.com/v1",
    ):
        r = client.put("/api/v2/settings/ai", json={"base_url": u}, headers=h)
        assert r.status_code == 422, (u, r.status_code, r.text)
        assert r.json()["error"]["code"] == "ssrf_blocked"

    # Local provider must only point to loopback.
    r_loc = client.put("/api/v2/settings/ai", json={"provider": "local", "base_url": "http://192.168.1.50:11434/v1"}, headers=h)
    assert r_loc.status_code == 422 and r_loc.json()["error"]["code"] == "ssrf_blocked"

    # Loopback base_url itself is legitimate for local models.
    r_ok = client.put("/api/v2/settings/ai", json={"provider": "local", "base_url": "http://127.0.0.1:11434/v1"}, headers=h)
    assert r_ok.status_code == 200


def test_domain_base_url_dns_resolution_to_private_blocked():
    from app.modules.ai.config import validate_base_url

    real_getaddrinfo = socket.getaddrinfo
    try:
        socket.getaddrinfo = lambda *a, **k: [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("10.0.0.99", 80))]
        with pytest.raises(AppError):
            validate_base_url("https://allowed-corp.example/v1", ["allowed-corp.example"])
    finally:
        socket.getaddrinfo = real_getaddrinfo


def test_csp_header_on_all_response_types(sec_client):
    client = sec_client[0]
    js_file = next((DIST_DIR / "assets").glob("*.js"), None)
    urls = ["/healthz", "/readyz", "/api/v2/session", "/api/v2/definitely-missing-404", "/"]
    if js_file is not None:
        urls.append(f"/assets/{js_file.name}")

    responses = [client.get(u) for u in urls]
    r422 = client.post("/api/v2/records", json={"kind": "bad"}, headers={**sec_client[1], "Idempotency-Key": "csp422"})
    assert r422.status_code in (422, 428)
    responses.append(r422)

    for r in responses:
        csp = r.headers.get("content-security-policy", "")
        assert csp, (r.url, "missing CSP")
        directives = [d.strip() for d in csp.split(";")]
        script_src = next((d for d in directives if d.startswith("script-src")), "")
        assert "'self'" in script_src
        assert "unsafe-inline" not in script_src and "unsafe-eval" not in script_src
        assert r.headers.get("x-content-type-options") == "nosniff"


def test_ai_material_jobs_rate_limit_burst_429(tmp_path):
    db_path = tmp_path / "db" / "board.sqlite3"
    app = create_app(db_path, start_background=False, enable_jobs=False)
    client = TestClient(app, raise_server_exceptions=False)
    with client:
        token = client.get("/api/v2/session").json()["data"]["csrf_token"]
        h = {"X-CSRF-Token": token, "X-Requested-With": "XMLHttpRequest"}

        class _StubGW:
            def preflight(self, **kw):
                return True

            def external_target(self):
                return False

        app.dependency_overrides[get_ai_gateway_dep] = lambda: _StubGW()
        codes = []
        for i in range(35):
            resp = client.post(
                "/api/v2/ai/material/jobs",
                json={"text": f"合成材料正文第{i}段，用于突发限流测试，内容长度足够。"},
                headers=h,
            )
            codes.append(resp.status_code)
        assert 429 in codes, f"35 次突发未触发 429，状态分布: {sorted(set(codes))}"


def test_secret_never_leaks_in_logs_audit_ledger_or_errors(sec_client, caplog):
    import logging

    client, h, db_path = sec_client[:3]
    paths = paths_for_db(db_path)

    # Closed loopback port -> connection refused inside HTTP provider (fast, zero external network).
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        closed_port = s.getsockname()[1]
    save = client.put("/api/v2/settings/ai", json={
        "provider": "openai_compatible",
        "base_url": f"http://127.0.0.1:{closed_port}/v1",
        "api_key": FAKE_KEY,
        "model": "fake-model",
        "enabled": True,
    }, headers=h)
    assert save.status_code == 200
    assert FAKE_KEY not in save.text and "api_key" not in save.json()["data"]

    # Real HTTP provider failure redacts api_key from connection error text.
    t1 = client.post("/api/v2/settings/ai/test", json={"confirm_external": True}, headers=h)
    assert FAKE_KEY not in t1.text

    # FakeProvider throwing errors via gateway override on AI route.
    fp = FakeProvider([RuntimeError("boom generic provider error"), AiProviderError("provider 429 limited", retryable=False)])
    gw = AiGateway(db_path, paths.config_dir, provider=fp)
    app = client.app
    app.dependency_overrides[get_ai_gateway_dep] = lambda: gw
    try:
        r_pre = client.post("/api/v2/ai/precheck", json={"candidates": [{"title": "测试候选", "detail": "内容"}]}, headers=h)
        assert FAKE_KEY not in r_pre.text
        r_pre2 = client.post("/api/v2/ai/precheck", json={"candidates": [{"title": "测试候选2", "detail": "内容"}]}, headers=h)
        assert FAKE_KEY not in r_pre2.text
    finally:
        app.dependency_overrides.pop(get_ai_gateway_dep, None)

    # 4xx and 500 storm with fake key placed in URLs, bodies, headers.
    with caplog.at_level(logging.DEBUG):
        for i in range(5):
            client.get(f"/api/v2/missing-key-{i}")
            client.post("/api/v2/records", json={"kind": "bad", "data": {"api_key": FAKE_KEY, "title": FAKE_KEY}}, headers=h)
            client.put("/api/v2/settings/ai", json={"api_key": {"bad": FAKE_KEY}}, headers=h)
            client.patch("/api/v2/modules/99999", json={"name": FAKE_KEY}, headers=h)
        r500 = client.get("/api/v2/_sec_boom")
        assert r500.status_code == 500 and FAKE_KEY not in r500.text and "Traceback" not in r500.text

    # Persist caplog output to service.log (simulating captured runtime logs) and scan log dir.
    logs_dir = paths.logs_dir
    logs_dir.mkdir(parents=True, exist_ok=True)
    (logs_dir / "service.log").write_text(caplog.text, encoding="utf-8")

    for p in logs_dir.rglob("*"):
        if p.is_file():
            txt = p.read_text(encoding="utf-8", errors="replace")
            assert FAKE_KEY not in txt, f"日志泄露假密钥: {p}"

    with engine.connection(db_path, readonly=True) as conn:
        for table in ("audit_log", "ai_usage_ledger"):
            rows = conn.execute(f"SELECT * FROM {table}").fetchall()
            for row in rows:
                assert FAKE_KEY not in str(tuple(row)), f"{table} 泄露假密钥"
        # ai.json config file permissions (POSIX native ext4 enforced 0600).
        import stat

        cfg_file = paths.config_dir / "ai.json"
        assert cfg_file.is_file() and not cfg_file.is_symlink()
        st_mode = stat.S_IMODE(cfg_file.stat().st_mode)
        if sandbox.posix_permissions_effective(cfg_file):
            assert st_mode == 0o600

    diag = client.get("/api/v2/diagnostics")
    assert FAKE_KEY not in diag.text
    ai_pub = client.get("/api/v2/settings/ai")
    assert FAKE_KEY not in ai_pub.text
