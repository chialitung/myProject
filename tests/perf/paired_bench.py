#!/usr/bin/env python3
"""Same-machine interleaved paired benchmark: frozen 1.0 vs 2.0 (native ext4 DB and FUSE DB).

Never connects to or mutates 1.0's live service on port 8765 or live DBs under
~/.local/state/tm-board. Only os.stat (size, mtime_ns) is recorded on those two files before
and after the run, and /healthz on 1.0 is checked read-only for non-interference proof.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
import platform
import shutil
import socket
import statistics
import subprocess
import sys
import time
import urllib.request
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import httpx

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

V1_ROOT = Path("/media/chialitung/数据盘/Project/项目管理")
V1_PY = V1_ROOT / ".venv" / "bin" / "python"
V2_PY = Path("/home/chialitung/.local/share/tm-board2-dev/venv/bin/python")
LIVE_1_0_PID = 1281257
LIVE_1_0_DBS = [
    Path("/home/chialitung/.local/state/tm-board/board.sqlite3"),
    Path("/home/chialitung/.local/state/tm-board/board.test.sqlite3"),
]
NATIVE_BUILD_ROOT = Path("/home/chialitung/.cache/tm-board2-build")
SCALES = {
    "daily": {"modules": 9, "stages": 22, "tasks": 200, "risks": 20, "agendas": 30, "links": 200},
    "stress": {"modules": 32, "stages": 160, "tasks": 3200, "risks": 300, "agendas": 500, "links": 6000},
}


def live_db_stat() -> dict[str, tuple[int, int]]:
    out = {}
    for p in LIVE_1_0_DBS:
        try:
            st = p.stat()
            out[str(p)] = (int(st.st_size), int(st.st_mtime_ns))
        except OSError as exc:
            out[str(p)] = (-1, -1)
            raise RuntimeError(f"无法 stat 1.0 数据库 {p}: {exc}") from exc
    return out


def live_service_health() -> dict:
    ok_h = ok_r = False
    try:
        with urllib.request.urlopen("http://127.0.0.1:8765/healthz", timeout=3) as r:
            ok_h = r.status == 200
        with urllib.request.urlopen("http://127.0.0.1:8765/readyz", timeout=3) as r:
            ok_r = r.status == 200
    except Exception:
        pass
    pid_alive = Path(f"/proc/{LIVE_1_0_PID}").is_dir()
    return {"pid": LIVE_1_0_PID, "pid_alive": pid_alive, "healthz_200": ok_h, "readyz_200": ok_r}


def free_port() -> int:
    while True:
        with socket.socket() as s:
            s.bind(("127.0.0.1", 0))
            port = int(s.getsockname()[1])
        if port not in (8765, 18765):
            return port


def make_synthetic_board(spec: dict) -> dict:
    nm, ns, nt = spec["modules"], spec["stages"], spec["tasks"]
    nr, na, nl = spec["risks"], spec["agendas"], spec["links"]
    data: dict = {
        "version": 2, "_riskV2": 1, "_relV2": 1,
        "project": {
            "id": 1, "name": "合成配对压测看板", "status": "in_progress",
            "startDate": "2026-12-01", "endDate": "2026-12-31",
        },
        "modules": [], "stages": [], "tasks": [], "risks": [], "agenda": [],
        "recordLinks": [], "links": [],
    }
    for i in range(1, nm + 1):
        data["modules"].append({"id": i, "projectId": 1, "name": f"合成模块 {i:02}", "orderNo": i})
    stage_keys = ("fs", "dev", "uat")
    for i in range(1, ns + 1):
        data["stages"].append({
            "id": i, "moduleId": (i - 1) % nm + 1, "seq": (i - 1) // nm + 1,
            "stageKey": stage_keys[i % 3], "name": f"合成阶段 {i}", "status": "in_progress",
            "planStart": "2026-12-05", "planEnd": "2026-12-25", "progress": 30,
        })
    for i in range(1, nt + 1):
        data["tasks"].append({
            "id": i, "stageId": (i - 1) % ns + 1, "title": f"合成任务 {i:04}",
            "detail": "合成测试数据正文。若此工作项需要更新，只能改合成库。", "owner": "压测角色",
            "dueDate": "2026-12-20", "status": "todo", "orderNo": i,
        })
    for i in range(1, nr + 1):
        sid = (i - 1) % ns + 1
        data["risks"].append({
            "id": i, "moduleId": (sid - 1) % nm + 1, "stageId": sid,
            "title": f"合成风险 {i:03}", "desc": f"合成风险描述 {i}", "action": f"合成应对 {i}",
            "owner": "风险负责人", "due": "2026-12-26", "status": "open", "createdAt": "2026-12-01",
        })
    for i in range(1, na + 1):
        sid = (i - 1) % ns + 1
        data["agenda"].append({
            "id": i, "moduleId": (sid - 1) % nm + 1, "stageId": sid,
            "type": ("report", "communicate", "decide")[i % 3],
            "title": f"合成事项 {i:03}", "detail": "合成事项详情", "status": "open",
            "owner": "事项负责人", "createdAt": "2026-12-01",
            "taskIds": [((i - 1) % nt) + 1, (i % nt) + 1], "riskIds": [((i - 1) % max(nr, 1)) + 1] if nr else [],
        })
    edges = []
    seen = set()
    # Deterministic depends DAG (src depends on dst with smaller id: src_id > dst_id so acyclic).
    # Use varying strides so candidate space is O(nt^2), never a tiny fixed cycle of consecutive pairs.
    k = 1
    guard = 0
    while len(edges) < nl and guard < nl * 50:
        guard += 1
        slot = len(edges) % 4
        if slot == 0:
            span = max(nt - 1, 1)
            a = ((k * 37) % span) + 2
            b = ((k * 11) % (a - 1)) + 1
            typ = "depends"
        else:
            a = ((k * 7 + 3) % nt) + 1
            b = ((k * 13 + 5) % nt) + 1
            typ = ("related", "next")[slot % 2]
        k += 1
        key = (a, b, typ)
        if a == b or key in seen:
            continue
        seen.add(key)
        edges.append({"from": f"task:{a}", "to": f"task:{b}", "type": typ})
    if len(edges) < nl:
        # Deterministic exhaustive fallback scan guarantees exact requested count.
        for a in range(2, nt + 1):
            for b in range(1, a):
                key = (a, b, "depends")
                if key not in seen:
                    seen.add(key)
                    edges.append({"from": f"task:{a}", "to": f"task:{b}", "type": "depends"})
                    if len(edges) >= nl:
                        break
            if len(edges) >= nl:
                break
    data["recordLinks"] = edges
    return data


def prepare_frozen_v1(dest: Path) -> Path:
    if dest.exists():
        shutil.rmtree(dest)
    dest.mkdir(parents=True)
    for sub in ("app", "migrations"):
        shutil.copytree(V1_ROOT / sub, dest / sub, ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
    for fn in ("start_board.py", "update_core.py"):
        shutil.copy2(V1_ROOT / fn, dest / fn)
    return dest


def isolated_env(base_env_dir: Path, cwd: Path, pythonpath: Path, extra: dict | None = None) -> dict:
    env = {}
    for k, v in os.environ.items():
        if k.startswith("TM_SMTP_") or k == "DEEPSEEK_API_KEY" or (k.startswith("TM_BOARD_") and not k.startswith("TM_BOARD2_")):
            continue
        if k in ("HTTP_PROXY", "HTTPS_PROXY", "http_proxy", "https_proxy"):
            continue
        env[k] = v
    xdg_d = base_env_dir / "xdg_data"
    dirs = {
        "XDG_STATE_HOME": base_env_dir / "xdg_state",
        "XDG_CONFIG_HOME": base_env_dir / "xdg_config",
        "XDG_CACHE_HOME": base_env_dir / "xdg_cache",
        "XDG_DATA_HOME": xdg_d,
        "TMPDIR": base_env_dir / "tmp",
    }
    for k, d in dirs.items():
        d.mkdir(parents=True, exist_ok=True)
        env[k] = str(d)
    env["TMP"] = str(dirs["TMPDIR"])
    env["TEMP"] = str(dirs["TMPDIR"])
    env["PYTHONPATH"] = str(pythonpath)
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    env["NO_PROXY"] = "127.0.0.1,localhost"
    env["no_proxy"] = "127.0.0.1,localhost"
    if extra:
        env.update(extra)
    return env


def start_server(cmd: list[str], cwd: Path, env: dict, log_path: Path, health_path: str, timeout: float = 60.0) -> tuple[subprocess.Popen, float]:
    logf = open(log_path, "wb")
    t0 = time.perf_counter()
    proc = subprocess.Popen(cmd, cwd=str(cwd), env=env, stdout=logf, stderr=subprocess.STDOUT, start_new_session=True)
    logf.close()
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if proc.poll() is not None:
            raise RuntimeError(f"服务子进程提前退出 rc={proc.returncode}: {log_path.read_text(errors='replace')[-2000:]}")
        try:
            with opener.open(f"http://127.0.0.1:{cmd[cmd.index('--port') + 1]}{health_path}", timeout=1.0) as r:
                if r.status == 200:
                    return proc, (time.perf_counter() - t0) * 1000.0
        except Exception:
            time.sleep(0.1)
    raise RuntimeError(f"服务就绪超时: {log_path.read_text(errors='replace')[-2000:]}")


def stop_proc(proc: subprocess.Popen | None) -> None:
    if proc is None:
        return
    if proc.poll() is None:
        try:
            proc.terminate()
            proc.wait(timeout=8)
        except Exception:
            try:
                proc.kill()
                proc.wait(timeout=5)
            except Exception:
                pass


def stats_ms(samples: list[float]) -> dict:
    if not samples:
        return {"n": 0, "p50_ms": None, "p95_ms": None, "min_ms": None, "max_ms": None}
    s = sorted(samples)
    p95 = s[max(0, math.ceil(0.95 * len(s)) - 1)]
    return {
        "n": len(s),
        "p50_ms": round(statistics.median(s), 3),
        "p95_ms": round(p95, 3),
        "min_ms": round(s[0], 3),
        "max_ms": round(s[-1], 3),
    }


def system_info() -> dict:
    cpu_model = ""
    try:
        for line in Path("/proc/cpuinfo").read_text(errors="replace").splitlines():
            if line.startswith("model name"):
                cpu_model = line.split(":", 1)[1].strip()
                break
    except OSError:
        pass
    mem_kb = 0
    try:
        for line in Path("/proc/meminfo").read_text(errors="replace").splitlines():
            if line.startswith("MemTotal"):
                mem_kb = int(line.split()[1])
                break
    except OSError:
        pass
    return {
        "platform": platform.platform(),
        "python": sys.version.split()[0],
        "cpu_model": cpu_model,
        "cpu_count": os.cpu_count(),
        "loadavg_at_start": list(os.getloadavg()),
        "mem_total_gb": round(mem_kb / 1024 / 1024, 2),
    }


def run_bench(scale: str, repetitions: int, warmup: int) -> dict:
    spec = SCALES[scale]
    before_stat = live_db_stat()
    before_health = live_service_health()
    if before_health["healthz_200"] is False:
        print("警告: 压测前 1.0 live healthz 未返回 200，仍继续但会在报告记录", flush=True)

    env_info = system_info()
    frozen_dir = NATIVE_BUILD_ROOT / "bench-1.0-src"
    print(f"准备 1.0 冻结代码副本: {frozen_dir}", flush=True)
    prepare_frozen_v1(frozen_dir)

    run_stamp = datetime.now(UTC).strftime("%Y%m%d-%H%M%S")
    v1_work = NATIVE_BUILD_ROOT / f"bench-1.0-run-{run_stamp}"
    v1_work.mkdir(parents=True, exist_ok=True)
    os.chmod(v1_work, 0o700)
    v2_native_db_dir = NATIVE_BUILD_ROOT / f"bench-2.0-{run_stamp}" / "db"
    v2_native_db_dir.mkdir(parents=True, exist_ok=True)
    v2_native_db = v2_native_db_dir / "board.sqlite3"
    v2_fuse_root = ROOT / ".runtime" / "bench" / f"paired-{run_stamp}"
    v2_fuse_db_dir = v2_fuse_root / "db"
    v2_fuse_db_dir.mkdir(parents=True, exist_ok=True)
    v2_fuse_db = v2_fuse_db_dir / "board.sqlite3"

    procs: dict[str, subprocess.Popen] = {}
    clients: list[httpx.Client] = []
    exported_names: list[str] = []
    cold_start: dict[str, float] = {}

    try:
        board = make_synthetic_board(spec)
        board_json_path = v1_work / "synthetic-board.json"
        board_json_path.write_text(json.dumps(board, ensure_ascii=False), encoding="utf-8")
        raw_sha = hashlib.sha256(board_json_path.read_bytes()).hexdigest()

        # 1.0 frozen instance: DB on native ext4, all XDG/TMPDIR in v1_work (outside ~/.local/state).
        v1_db = v1_work / "v1.sqlite3"
        v1_port = free_port()
        v1_env = isolated_env(
            v1_work / "env", frozen_dir, frozen_dir,
            {"TM_BOARD_DEEPSEEK_ENABLED": "0", "TM_BOARD_MAIL_SEND": "0"},
        )
        print("导入合成数据到 1.0 冻结库…", flush=True)
        imp = subprocess.run(
            [str(V1_PY), "-B", "-m", "app", "--db", str(v1_db), "--timezone", "UTC", "import-json", str(board_json_path)],
            cwd=str(frozen_dir), env=v1_env, capture_output=True, text=True, timeout=300,
        )
        if imp.returncode != 0:
            imp2 = subprocess.run(
                [str(V1_PY), "-B", "-m", "app", "--db", str(v1_db), "--timezone", "UTC", "import-json", str(board_json_path), "--replace", "--sha256", raw_sha],
                cwd=str(frozen_dir), env=v1_env, capture_output=True, text=True, timeout=300,
            )
            if imp2.returncode != 0:
                raise RuntimeError(f"1.0 import-json 失败: {imp.stderr[-1000:]}\n{imp2.stderr[-1000:]}")
        if v1_db.exists():
            os.chmod(v1_db, 0o600)

        v1_proc, v1_ready_ms = start_server(
            [str(V1_PY), "-B", "-m", "app", "--db", str(v1_db), "serve", "--port", str(v1_port)],
            frozen_dir, v1_env, v1_work / "server.log", "/readyz", timeout=60,
        )
        procs["v1"] = v1_proc
        cold_start["v1"] = round(v1_ready_ms, 1)

        # Migrate into 2.0 native and FUSE via our own migration tool.
        from app.modules.migration.service import migrate_from_backup

        print("迁移合成数据到 2.0 native 与 FUSE 库…", flush=True)
        mig_native = migrate_from_backup(from_json=board_json_path, target=v2_native_db, execute=True)
        if not mig_native["ok"]:
            raise RuntimeError(f"2.0 native 合成数据迁移失败: {mig_native.get('error')}")
        mig_fuse = migrate_from_backup(from_json=board_json_path, target=v2_fuse_db, execute=True)
        if not mig_fuse["ok"]:
            raise RuntimeError(f"2.0 FUSE 合成数据迁移失败: {mig_fuse.get('error')}")

        v2_env_base = isolated_env(ROOT / ".runtime" / "tmp", ROOT, ROOT)
        v2_ports = {"v2_native": free_port(), "v2_fuse": free_port()}
        v2_proc_n, ms_n = start_server(
            [str(V2_PY), "-B", "-m", "app", "--db", str(v2_native_db), "serve", "--port", str(v2_ports["v2_native"]), "--no-jobs"],
            ROOT, v2_env_base, v2_native_db_dir.parent / "server.log", "/readyz", timeout=60,
        )
        procs["v2_native"] = v2_proc_n
        cold_start["v2_native"] = round(ms_n, 1)

        v2_proc_f, ms_f = start_server(
            [str(V2_PY), "-B", "-m", "app", "--db", str(v2_fuse_db), "serve", "--port", str(v2_ports["v2_fuse"]), "--no-jobs"],
            ROOT, dict(v2_env_base), v2_fuse_root / "server.log", "/readyz", timeout=60,
        )
        procs["v2_fuse"] = v2_proc_f
        cold_start["v2_fuse"] = round(ms_f, 1)

        # Build clients and probe IDs / tokens.
        c1 = httpx.Client(base_url=f"http://127.0.0.1:{v1_port}", trust_env=False, timeout=60.0)
        cn = httpx.Client(base_url=f"http://127.0.0.1:{v2_ports['v2_native']}", trust_env=False, timeout=60.0)
        cf = httpx.Client(base_url=f"http://127.0.0.1:{v2_ports['v2_fuse']}", trust_env=False, timeout=60.0)
        clients.extend([c1, cn, cf])

        b1 = c1.get("/api/v1/projects/1/board")
        assert b1.status_code == 200, b1.text[:300]
        csrf1 = b1.json()["csrf_token"]
        etag = b1.headers.get("ETag", '"board-1"')
        v1_rev = [int(etag.strip('"').split("-")[1])]
        counters = {"v1": 0, "v2_native": 0, "v2_fuse": 0}

        def get_v2_task_id(client: httpx.Client) -> tuple[int, str]:
            r = client.get("/api/v2/records", params={"kind": "task", "limit": 1})
            assert r.status_code == 200, r.text[:300]
            items = r.json()["data"]["items"]
            tid = int(items[0]["id"])
            s = client.get("/api/v2/session")
            return tid, s.json()["data"]["csrf_token"]

        t2_ids = {name: get_v2_task_id(cl) for name, cl in (("v2_native", cn), ("v2_fuse", cf))}

        def write_title_v1(i: int) -> None:
            counters["v1"] += 1
            body = {"ops": [{"op": "update", "type": "task", "id": 2, "data": {"title": f"配对压测修订 {counters['v1']}"}}]}
            headers = {
                "X-CSRF-Token": csrf1,
                "If-Match": f'"board-{v1_rev[0]}"',
                "Idempotency-Key": f"pair-v1-{os.getpid()}-{counters['v1']}",
            }
            r = c1.post("/api/v1/projects/1/mutations", json=body, headers=headers)
            assert r.status_code == 200, f"1.0 mutation {r.status_code}: {r.text[:300]}"
            v1_rev[0] = int(r.headers["ETag"].strip('"').split("-")[1])

        v2_revs: dict[str, int] = {}

        def write_title_v2(name: str, client: httpx.Client) -> None:
            tid, csrf = t2_ids[name]
            if name not in v2_revs:
                v2_revs[name] = int(client.get("/api/v2/bootstrap").json()["revision"])
            counters[name] += 1
            r = client.patch(
                f"/api/v2/records/task/{tid}",
                json={"changes": {"title": f"配对压测修订 {counters[name]}"}},
                headers={
                    "X-CSRF-Token": csrf,
                    "X-Requested-With": "XMLHttpRequest",
                    "If-Match": f'"rev-{v2_revs[name]}"',
                },
            )
            assert r.status_code == 200, f"2.0 patch {r.status_code}: {r.text[:300]}"
            v2_revs[name] = int(r.json()["revision"])

        def sample_once(name: str, collect: bool, samples: dict) -> None:
            if name == "v1":
                t0 = time.perf_counter()
                write_title_v1(0)
                w_ms = (time.perf_counter() - t0) * 1000.0
                t1 = time.perf_counter()
                rb = c1.get("/api/v1/projects/1/board")
                r_ms = (time.perf_counter() - t1) * 1000.0
                assert rb.status_code == 200
                full_ms = None
            else:
                cl = cn if name == "v2_native" else cf
                t0 = time.perf_counter()
                write_title_v2(name, cl)
                w_ms = (time.perf_counter() - t0) * 1000.0
                t1 = time.perf_counter()
                rp = cl.get("/api/v2/records", params={"limit": 50, "include_facets": "true"})
                r_ms = (time.perf_counter() - t1) * 1000.0
                assert rp.status_code == 200
                t2 = time.perf_counter()
                csrf_exp = t2_ids[name][1]
                rexp = cl.post(
                    "/api/v2/exports/json",
                    headers={
                        "Idempotency-Key": f"exp-{name}-{counters[name]}",
                        "X-CSRF-Token": csrf_exp,
                        "X-Requested-With": "XMLHttpRequest",
                    },
                )
                full_ms = (time.perf_counter() - t2) * 1000.0
                assert rexp.status_code == 200, f"2.0 export {rexp.status_code}: {rexp.text[:200]}"
                fn = rexp.json().get("data", {}).get("file_name")
                if isinstance(fn, str) and "/" not in fn and fn.startswith("export-"):
                    exported_names.append(fn)
            if collect:
                samples[name]["write_title_roundtrip_ms"].append(round(w_ms, 3))
                samples[name]["read_data_ms"].append(round(r_ms, 3))
                if full_ms is not None:
                    samples[name]["full_export_ms"].append(round(full_ms, 3))

        samples: dict[str, dict[str, list]] = {
            name: {"write_title_roundtrip_ms": [], "read_data_ms": [], "full_export_ms": []}
            for name in ("v1", "v2_native", "v2_fuse")
        }
        order = ("v1", "v2_native", "v2_fuse")
        total_rounds = warmup + repetitions
        for rnd in range(total_rounds):
            collect = rnd >= warmup
            rot = rnd % 3
            round_order = order[rot:] + order[:rot]
            for name in round_order:
                sample_once(name, collect, samples)
            if (rnd + 1) % 4 == 0 or rnd + 1 == total_rounds:
                print(f"压测进度 {rnd + 1}/{total_rounds} 轮", flush=True)

        # Compute summary metrics and ratios.
        def ms_block(vals: list[float]) -> dict:
            return stats_ms(vals)

        summary: dict = {}
        for name in order:
            summary[name] = {
                "write_title_roundtrip_ms": ms_block(samples[name]["write_title_roundtrip_ms"]),
                "read_data_ms": ms_block(samples[name]["read_data_ms"]),
            }
            if samples[name]["full_export_ms"]:
                summary[name]["full_export_ms"] = ms_block(samples[name]["full_export_ms"])

        v1_w = summary["v1"]["write_title_roundtrip_ms"]
        comparison: dict[str, Any] = {}
        for dbkey in ("v2_native", "v2_fuse"):
            w2 = summary[dbkey]["write_title_roundtrip_ms"]
            r2 = summary[dbkey]["read_data_ms"]
            r1 = summary["v1"]["read_data_ms"]
            comparison[dbkey] = {
                "write_title_speedup_p50": round(v1_w["p50_ms"] / w2["p50_ms"], 2) if w2["p50_ms"] else None,
                "write_title_speedup_p95": round(v1_w["p95_ms"] / w2["p95_ms"], 2) if w2["p95_ms"] else None,
                "read_request_time_ratio_1_0_over_2_0_p50": round(r1["p50_ms"] / r2["p50_ms"], 2) if r2["p50_ms"] else None,
                "scope_note": "写往返为同语义单项标题保存对比；read_data_ms 为不同口径（1.0 全板快照 vs 2.0 50 条分页+facets），比值仅供参考不可当作同语义倍数；另附 2.0 full_export_ms（含写导出文件）供参照。",
            }

        after_stat = live_db_stat()
        after_health = live_service_health()
        info = dict(env_info)
        info["loadavg_at_end"] = list(os.getloadavg())

        return {
            "generated_at_utc": datetime.now(UTC).isoformat(),
            "scale": scale,
            "dataset": spec,
            "format": "paired-v1-v2-http-v1",
            "environment": info,
            "database_filesystems": {
                "v1": "native ext4 (~/.cache/tm-board2-build)",
                "v2_native": "native ext4 (~/.cache/tm-board2-build)",
                "v2_fuse": "fuseblk ntfs-3g (myProject2/.runtime/bench)",
            },
            "sampling": {"repetitions": repetitions, "warmup": warmup, "pattern": "rotated round-robin per round (v1, v2_native, v2_fuse)", "endpoint": "loopback HTTP via httpx"},
            "cold_start_ready_ms": cold_start,
            "metrics": summary,
            "comparison_v1_over_2": comparison,
            "migration_import_check": {
                "native_applied": mig_native["applied"],
                "fuse_applied": mig_fuse["ok"] and mig_fuse["applied"],
                "both_verified_ok": bool(mig_native["ok"] and mig_fuse["ok"]),
            },
            "non_interference_1_0": {
                "live_db_stat_before": {k: list(v) for k, v in before_stat.items()},
                "live_db_stat_after": {k: list(v) for k, v in after_stat.items()},
                "live_db_unchanged": before_stat == after_stat,
                "health_before": before_health,
                "health_after": after_health,
                "live_pid_unchanged_and_healthy": (
                    before_health["pid_alive"] and after_health["pid_alive"] and after_health["healthz_200"] and after_health["readyz_200"]
                ),
            },
        }
    finally:
        for name, pr in procs.items():
            stop_proc(pr)
        for cl in clients:
            try:
                cl.close()
            except Exception:
                pass
        # Clean benchmark DB files to avoid leaving large artifacts behind; keep logs in ~/.cache bench dirs.
        shutil.rmtree(v2_fuse_root, ignore_errors=True)
        shutil.rmtree(v2_native_db.parent.parent, ignore_errors=True)
        try:
            v1_db.unlink(missing_ok=True)
            for side in ("-wal", "-shm"):
                Path(str(v1_db) + side).unlink(missing_ok=True)
        except Exception:
            pass
        for fn in exported_names[:200]:
            p = ROOT / ".runtime" / "exports" / fn
            if p.is_file() and p.name.startswith("export-") and "/" not in fn:
                p.unlink(missing_ok=True)


def render_markdown(report: dict) -> str:
    env = report["environment"]
    m = report["metrics"]
    lines = [
        f"# 1.0 ↔ 2.0 同机配对压测报告（{report['scale']}）",
        "",
        f"- 生成时间（UTC）：{report['generated_at_utc']}",
        f"- 机器：{env['cpu_model']} · {env['cpu_count']} 核 · 内存 {env['mem_total_gb']} GB · Python {env['python']}",
        f"- 负载：压测起始 loadavg={env.get('loadavg_at_start')} / 结束 loadavg={env.get('loadavg_at_end')}",
        f"- 规模：{report['dataset']}",
        f"- 采样：预热 {report['sampling']['warmup']} 轮后正式采样 N={report['sampling']['repetitions']} 轮/系统，每轮按旋转顺序交替执行（同机三服务同时在线，客户端 HTTP 回环计时）。",
        f"- 冷启动 `/readyz` 就绪耗时：1.0={report['cold_start_ready_ms']['v1']}ms，2.0 native={report['cold_start_ready_ms']['v2_native']}ms，2.0 FUSE={report['cold_start_ready_ms']['v2_fuse']}ms。",
        "",
        "## 指标对比（单位 ms）",
        "",
        "| 指标（DB 位置） | N | P50 | P95 | Min | Max |",
        "|---|---:|---:|---:|---:|---:|",
    ]
    labels = {
        ("v1", "write_title_roundtrip_ms"): "1.0 标题写往返（POST /mutations）",
        ("v2_native", "write_title_roundtrip_ms"): "2.0 标题写往返 native（PATCH /records）",
        ("v2_fuse", "write_title_roundtrip_ms"): "2.0 标题写往返 FUSE（PATCH /records）",
        ("v1", "read_data_ms"): "1.0 全板快照 GET /board",
        ("v2_native", "read_data_ms"): "2.0 首页分页 native（limit=50+facets）",
        ("v2_fuse", "read_data_ms"): "2.0 首页分页 FUSE（limit=50+facets）",
        ("v2_native", "full_export_ms"): "2.0 全量导出（写文件）native",
        ("v2_fuse", "full_export_ms"): "2.0 全量导出（写文件）FUSE",
    }
    for name in ("v1", "v2_native", "v2_fuse"):
        for key in ("write_title_roundtrip_ms", "read_data_ms", "full_export_ms"):
            if key not in m[name]:
                continue
            st = m[name][key]
            lines.append(f"| {labels[(name, key)]} | {st['n']} | {st['p50_ms']} | {st['p95_ms']} | {st['min_ms']} | {st['max_ms']} |")
    lines += [
        "",
        "## 相对 1.0 的比值与口径说明",
        "",
    ]
    for dk in ("v2_native", "v2_fuse"):
        c = report["comparison_v1_over_2"][dk]
        lines.append(f"- {dk}：标题写往返加速倍数 P50={c['write_title_speedup_p50']}x、P95={c['write_title_speedup_p95']}x（>1 表示 2.0 更快）。")
        lines.append(f"- {dk}：首页查询耗时比值 1.0/2.0 P50={c['read_request_time_ratio_1_0_over_2_0_p50']}x。{c['scope_note']}")
    ni = report["non_interference_1_0"]
    lines += [
        "",
        "## 1.0 零接触证据",
        "",
        f"- 1.0 生产库与测试库 `(size, mtime_ns)` 压测前后未变：**{ni['live_db_unchanged']}**（压测前后 `{ni['live_db_stat_before']}` vs `{ni['live_db_stat_after']}`）。",
        f"- 1.0 原进程 PID {ni['health_after']['pid']} 存活且 `/healthz`、`/readyz` 200：**{ni['live_pid_unchanged_and_healthy']}**。",
        "- 压测 1.0 使用冻结代码副本（独立代码目录 + 独立 `XDG_DATA_HOME` 锁路径 + 独立 `--db`），与 1.0 正在运行的服务互不干扰。",
        "",
        "## 复跑命令",
        "",
        "```bash",
        'source scripts/env.sh',
        '"$TM_BOARD2_VENV/bin/python" tests/perf/paired_bench.py --scale stress --repetitions 12',
        "```",
        "",
    ]
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--scale", choices=tuple(SCALES), default="stress")
    parser.add_argument("--repetitions", type=int, default=12)
    parser.add_argument("--warmup", type=int, default=3)
    parser.add_argument("--out-dir", type=Path, default=ROOT / ".artifacts" / "perf")
    args = parser.parse_args(argv)
    if args.repetitions < 1 or args.warmup < 0:
        parser.error("repetitions 须 >=1，warmup 须 >=0")

    report = run_bench(args.scale, args.repetitions, args.warmup)
    out_dir = args.out_dir
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "paired-comparison.json").write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    (out_dir / "comparison.json").write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    md = render_markdown(report)
    (out_dir / "paired-comparison.md").write_text(md, encoding="utf-8")
    (out_dir / "comparison.md").write_text(md, encoding="utf-8")
    print(json.dumps({
        "ok": True,
        "scale": report["scale"],
        "repetitions": report["sampling"]["repetitions"],
        "write_v1": report["metrics"]["v1"]["write_title_roundtrip_ms"],
        "write_native": report["metrics"]["v2_native"]["write_title_roundtrip_ms"],
        "write_fuse": report["metrics"]["v2_fuse"]["write_title_roundtrip_ms"],
        "live_db_unchanged": report["non_interference_1_0"]["live_db_unchanged"],
        "live_pid_healthy": report["non_interference_1_0"]["live_pid_unchanged_and_healthy"],
    }, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
