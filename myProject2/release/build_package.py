#!/usr/bin/env python3
"""Build the 2.0 offline tar.gz package from verify_release allowlist and smoke-test unpacking.

Archive layout: flat members at archive root (app/..., migrations/..., start-linux.sh,
start_board2.py, SHA256SUMS, ...). Extract into any empty directory to run directly.
"""

from __future__ import annotations

import argparse
import hashlib
import importlib.util
import io
import json
import os
import re
import shutil
import socket
import subprocess
import sys
import tarfile
import tempfile
import time
import urllib.request
from datetime import UTC, datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_VENV_PY = Path("/home/chialitung/.local/share/tm-board2-dev/venv/bin/python")
NATIVE_CACHE = Path.home() / ".cache"

HARD_FORBIDDEN = (
    ".runtime", ".artifacts", "tests", "node_modules", "__pycache__",
    ".sqlite3", ".sqlite", ".pem", ".key", "smtp.json", "deepseek.json",
)


def load_gate(root: Path = ROOT):
    spec = importlib.util.spec_from_file_location("tm2_verify_release_gate", root / "tools" / "verify_release.py")
    if spec is None or spec.loader is None:
        raise RuntimeError("无法加载 tools/verify_release.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def check_member_safe(name: str) -> None:
    if name.startswith("/") or ".." in Path(name).parts or "\\" in name:
        raise ValueError(f"非法包内路径: {name}")
    for bad in HARD_FORBIDDEN:
        if bad in ("tests",):
            if Path(name).parts and Path(name).parts[0] == "tests":
                raise ValueError(f"包内禁止包含 tests 目录: {name}")
        elif bad in name:
            raise ValueError(f"包内禁止包含 {bad}: {name}")


def build_tar(version: str, out_dir: Path, root: Path = ROOT) -> dict:
    gate = load_gate(root)
    gate.verify_local_files(root)
    names = sorted(gate.all_files(root))
    files: dict[str, bytes] = {name: gate.read_local(name, root) for name in names}
    for name in files:
        check_member_safe(name)
    sums_bytes = gate.build_sha256sums_bytes(files)
    sums_name = gate.SHA256SUMS_NAME

    out_dir.mkdir(parents=True, exist_ok=True)
    tar_path = out_dir / f"tm-board2-{version}.tar.gz"
    tmp_tar = out_dir / f".{tar_path.name}.tmp-{os.getpid()}"
    try:
        with tarfile.open(tmp_tar, mode="w:gz", format=tarfile.PAX_FORMAT) as tf:
            for name in sorted(files):
                info = tarfile.TarInfo(name)
                data = files[name]
                info.size = len(data)
                info.mode = 0o755 if name in ("start-linux.sh",) else 0o644
                info.mtime = 0
                info.uid = 0
                info.gid = 0
                info.uname = ""
                info.gname = ""
                tf.addfile(info, io.BytesIO(data))
            sinfo = tarfile.TarInfo(sums_name)
            sinfo.size = len(sums_bytes)
            sinfo.mode = 0o644
            sinfo.mtime = 0
            sinfo.uid = 0
            sinfo.gid = 0
            sinfo.uname = ""
            sinfo.gname = ""
            tf.addfile(sinfo, io.BytesIO(sums_bytes))
        os.replace(tmp_tar, tar_path)
    finally:
        tmp_tar.unlink(missing_ok=True)

    raw = tar_path.read_bytes()
    return {
        "tar_path": tar_path,
        "package_file_name": tar_path.name,
        "package_size_bytes": len(raw),
        "package_sha256": hashlib.sha256(raw).hexdigest(),
        "file_count": len(files),
        "archive_members_count": len(files) + 1,
        "sha256sums_entries": len(files),
        "archive_root_layout": "flat (files at archive root)",
    }


def _free_port() -> int:
    while True:
        with socket.socket() as s:
            s.bind(("127.0.0.1", 0))
            port = int(s.getsockname()[1])
        if port not in (8765, 18765):
            return port


def verify_unpack(tar_path: Path, venv_py: Path | None = None) -> dict:
    import httpx

    gate = load_gate(ROOT)
    venv_py = venv_py or (DEFAULT_VENV_PY if DEFAULT_VENV_PY.exists() else Path(sys.executable))
    NATIVE_CACHE.mkdir(parents=True, exist_ok=True)
    base = Path(tempfile.mkdtemp(prefix="tm2-pkg-smoke-", dir=str(NATIVE_CACHE))).resolve()
    result: dict = {"temp_base_fs": "native ext4 (home cache)", "cleaned_up": False}
    proc: subprocess.Popen | None = None
    try:
        unpack_dir = base / "unpacked"
        unpack_dir.mkdir(parents=True)
        with tarfile.open(tar_path, "r:gz") as tf:
            names = [m.name for m in tf.getmembers()]
            expected_members = set(gate.all_files(ROOT)) | {gate.SHA256SUMS_NAME}
            result["member_diff"] = sorted(set(names) ^ expected_members)
            if result["member_diff"]:
                raise RuntimeError(f"包内文件集合与白名单差集非空: {result['member_diff'][:20]}")
            for name in names:
                check_member_safe(name)
            tf.extractall(unpack_dir, filter="data")

        # Verify SHA256SUMS inside the unpacked directory.
        sums_map = gate.parse_sha256sums((unpack_dir / gate.SHA256SUMS_NAME).read_bytes())
        mismatches = []
        for rel, digest in sums_map.items():
            p = unpack_dir / rel
            if not p.is_file() or p.is_symlink():
                mismatches.append(rel)
                continue
            if hashlib.sha256(p.read_bytes()).hexdigest() != digest:
                mismatches.append(rel)
        result["sha256sums_verified"] = not mismatches and bool(sums_map)
        if mismatches:
            raise RuntimeError(f"SHA256SUMS 校验失败文件: {mismatches[:10]}")

        # No forbidden runtime data / secrets files in unpacked tree.
        found_forbidden = []
        for p in unpack_dir.rglob("*"):
            for part in p.relative_to(unpack_dir).parts:
                if part in (".runtime", ".artifacts", "tests", "node_modules", "__pycache__"):
                    found_forbidden.append(str(p.relative_to(unpack_dir)))
                if part.endswith((".sqlite3", ".pem", ".key")) or part in ("smtp.json", "deepseek.json"):
                    found_forbidden.append(str(p.relative_to(unpack_dir)))
        result["forbidden_files_found"] = found_forbidden
        if found_forbidden:
            raise RuntimeError(f"解包目录发现禁入文件: {found_forbidden[:10]}")

        # Run unpacked verify_release.py --files using venv interpreter.
        vproc = subprocess.run(
            [str(venv_py), str(unpack_dir / "tools" / "verify_release.py"), "--files"],
            cwd=unpack_dir, capture_output=True, text=True, timeout=60,
        )
        result["unpacked_verify_release_rc"] = vproc.returncode
        result["unpacked_verify_release_out"] = vproc.stdout.strip()[-500:]
        if vproc.returncode != 0:
            raise RuntimeError(f"解包目录运行 verify_release.py --files 失败: {vproc.stderr or vproc.stdout}")

        if not (unpack_dir / "start-linux.sh").stat().st_mode & 0o111:
            raise RuntimeError("解包后 start-linux.sh 无可执行权限")

        # Cold-start smoke on fresh DB and fresh XDG/TMP dirs on native disk.
        port = _free_port()
        data_dir = base / "fresh-data"
        tmp_dir = base / "tmp"
        xdg_s = base / "xdg" / "state"
        xdg_c = base / "xdg" / "config"
        xdg_k = base / "xdg" / "cache"
        for d in (data_dir, tmp_dir, xdg_s, xdg_c, xdg_k):
            d.mkdir(parents=True, exist_ok=True)
        db_path = data_dir / "fresh.sqlite3"

        env = dict(os.environ)
        for k in list(env):
            if k.startswith("TM_SMTP_") or k == "DEEPSEEK_API_KEY" or (k.startswith("TM_BOARD_") and not k.startswith("TM_BOARD2_")):
                env.pop(k, None)
        env.update({
            "PYTHONPATH": str(unpack_dir),
            "PYTHONDONTWRITEBYTECODE": "1",
            "XDG_STATE_HOME": str(xdg_s),
            "XDG_CONFIG_HOME": str(xdg_c),
            "XDG_CACHE_HOME": str(xdg_k),
            "TMPDIR": str(tmp_dir), "TMP": str(tmp_dir), "TEMP": str(tmp_dir),
            "TM_BOARD2_PORT": str(port),
            "TM_BOARD2_UPDATE_ENABLED": "false",
        })
        log_path = base / "server.log"
        logf = open(log_path, "wb")
        try:
            t0 = time.perf_counter()
            proc = subprocess.Popen(
                [str(venv_py), "-B", "-m", "app", "--db", str(db_path), "serve", "--host", "127.0.0.1", "--port", str(port), "--no-jobs"],
                cwd=str(unpack_dir), env=env, stdout=logf, stderr=subprocess.STDOUT, start_new_session=True,
            )
        finally:
            logf.close()

        base_url = f"http://127.0.0.1:{port}"
        ready_ms = None
        with httpx.Client(base_url=base_url, trust_env=False, timeout=10.0) as client:
            deadline = time.monotonic() + 45
            while time.monotonic() < deadline:
                if proc.poll() is not None:
                    raise RuntimeError("解包服务子进程提前退出: " + log_path.read_text(errors="replace")[-1500:])
                try:
                    r = client.get("/readyz")
                    if r.status_code == 200:
                        ready_ms = (time.perf_counter() - t0) * 1000.0
                        break
                except Exception:
                    pass
                time.sleep(0.2)
            if ready_ms is None:
                raise RuntimeError("解包服务 /readyz 超时未 200: " + log_path.read_text(errors="replace")[-1500:])

            r_home = client.get("/")
            home_ok = r_home.status_code == 200 and ("html" in r_home.headers.get("content-type", "").lower() or "<div" in r_home.text)
            js_match = re.search(r'<script[^>]+src="([^"]+\.js)"', r_home.text)
            if not js_match:
                raise RuntimeError("首页 HTML 未找到主 JS script src: " + r_home.text[:500])
            js_src = js_match.group(1)
            r_js = client.get(js_src)
            js_ok = r_js.status_code == 200 and len(r_js.content) > 0

            sess = client.get("/api/v2/session")
            csrf = sess.json()["data"]["csrf_token"]
            h = {"X-CSRF-Token": csrf, "X-Requested-With": "XMLHttpRequest"}

            rm = client.post("/api/v2/modules", json={"name": "离线冒烟合成模块", "code": "SMK"}, headers={**h, "Idempotency-Key": "smk-mod-1"})
            if rm.status_code not in (200, 201):
                raise RuntimeError(f"解包冒烟创建模块失败: {rm.status_code} {rm.text[:300]}")
            mid = rm.json()["data"]["id"]

            rs = client.post("/api/v2/stages", json={
                "module_id": mid, "stage_key": "dev", "name": "开发实施",
                "plan_start": "2026-12-01", "plan_end": "2026-12-20",
            }, headers={**h, "Idempotency-Key": "smk-stage-1"})
            if rs.status_code not in (200, 201):
                raise RuntimeError(f"解包冒烟创建阶段失败: {rs.status_code} {rs.text[:300]}")
            sid = rs.json()["data"]["id"]

            rr = client.post("/api/v2/records", json={
                "kind": "task",
                "data": {
                    "module_id": mid, "stage_id": sid, "title": "离线解包冒烟任务",
                    "detail": "合成记录正文", "owner": "冒烟测试员", "due_date": "2026-12-30", "status": "todo",
                },
            }, headers={**h, "Idempotency-Key": "smk-rec-1"})
            if rr.status_code not in (200, 201):
                raise RuntimeError(f"解包冒烟创建记录失败: {rr.status_code} {rr.text[:300]}")
            rec = rr.json()["data"]
            rid = rec["id"]

            rg = client.get(f"/api/v2/records/task/{rid}")
            gdata = rg.json()["data"] if rg.status_code == 200 else {}
            readback_ok = (
                rg.status_code == 200
                and gdata.get("title") == "离线解包冒烟任务"
                and gdata.get("detail") == "合成记录正文"
                and gdata.get("module_id") == mid
            )
            rbk = client.post("/api/v2/backups", json={}, headers=h)

        # CLI online backup + restore-check works independently of main.py router mounting.
        cli_bak = base / "cli-backup.sqlite3"
        env_bak = dict(env)
        cb = subprocess.run(
            [str(venv_py), "-B", "-m", "app", "--db", str(db_path), "backup", str(cli_bak)],
            cwd=str(unpack_dir), env=env_bak, capture_output=True, text=True, timeout=60,
        )
        cr = subprocess.run(
            [str(venv_py), "-B", "-m", "app", "--db", str(db_path), "restore-check", str(cli_bak)],
            cwd=str(unpack_dir), env=env_bak, capture_output=True, text=True, timeout=60,
        )
        cli_backup_ok = cb.returncode == 0 and cr.returncode == 0

        result.update({
            "cold_ready_ms": round(ready_ms, 1),
            "readyz_200": True,
            "index_html_200": home_ok,
            "main_js_url": js_src,
            "main_js_200": js_ok,
            "create_module_id": mid,
            "create_stage_id": sid,
            "create_record_id": rid,
            "record_readback_ok": readback_ok,
            "cli_backup_restore_check_ok": cli_backup_ok,
            "data_mgmt_backup_http_status": rbk.status_code,
            "data_mgmt_router_mounted_in_main": rbk.status_code in (200, 201),
        })
        if not (home_ok and js_ok and readback_ok and cli_backup_ok):
            raise RuntimeError(f"解包冒烟断言失败: {result}")

        proc.terminate()
        try:
            proc.wait(timeout=15)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait(timeout=5)
        result["child_stopped_cleanly"] = True
        proc = None
        result["ok"] = True
        return result
    finally:
        if proc is not None and proc.poll() is None:
            proc.kill()
            try:
                proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                pass
        shutil.rmtree(base, ignore_errors=True)
        result["cleaned_up"] = not base.exists()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--version", default="2.0.0")
    parser.add_argument("--output-dir", type=Path, default=ROOT / "release")
    parser.add_argument("--verify-unpack", action="store_true")
    args = parser.parse_args(argv)

    report_path = args.output_dir / "package-report.json"
    report: dict = {"version": args.version, "built_at_utc": datetime.now(UTC).isoformat(), "ok": False}
    try:
        info = build_tar(args.version, args.output_dir.resolve(), ROOT)
        report.update(info)
        report["tar_path"] = str(info["tar_path"])
        if args.verify_unpack:
            report["unpack_smoke"] = verify_unpack(Path(info["tar_path"]))
        report["ok"] = True
    except Exception as exc:
        report["error"] = str(exc)
        report_path.parent.mkdir(parents=True, exist_ok=True)
        report_path.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        print(f"打包失败: {exc}", file=sys.stderr)
        return 1

    report_path.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({
        "ok": report["ok"],
        "package_file_name": report["package_file_name"],
        "package_size_bytes": report["package_size_bytes"],
        "file_count": report["file_count"],
        "archive_members_count": report["archive_members_count"],
        "unpack_ok": (report.get("unpack_smoke") or {}).get("ok"),
    }, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
