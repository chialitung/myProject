#!/usr/bin/env python3
"""Backend stress benchmark for records list, facets, title PATCH and local precheck.

Usage:
  python tests/perf/records_bench.py --scale stress --db-kind native
  python tests/perf/records_bench.py --scale stress --db-kind both --samples 40
"""

from __future__ import annotations

import argparse
import json
import math
import os
import platform
import random
import shutil
import socket
import sqlite3
import statistics
import sys
import tempfile
import threading
import time
import uuid
from datetime import UTC, datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import httpx  # noqa: E402
import uvicorn  # noqa: E402

from app.api.records import router  # noqa: E402
from app.main import create_app  # noqa: E402
from app.platform.db.migrate import migrate  # noqa: E402

STAGE_KEYS = ("product", "ui", "fs", "dev", "st", "uat", "deploy")
SCALES = {
    "daily": {"modules": 9, "stages": 22, "tasks": 200, "risks": 20, "agendas": 30, "links": 200},
    "stress": {"modules": 32, "stages": 160, "tasks": 3200, "risks": 300, "agendas": 500, "links": 6000},
}
BUDGETS = {"P-B1": 25.0, "P-B2": 30.0, "P-B4": 25.0, "P-B7": 30.0}


def generate_dataset(db_path: Path, scale: str) -> dict:
    spec = SCALES[scale]
    migrate(db_path)
    rng = random.Random(20261222)
    conn = sqlite3.connect(str(db_path), isolation_level=None, timeout=30)
    try:
        conn.execute("PRAGMA journal_mode = WAL")
        conn.execute("PRAGMA synchronous = NORMAL")
        conn.execute("PRAGMA foreign_keys = ON")
        now = datetime.now(UTC).isoformat()
        today = now[:10]
        conn.execute("BEGIN IMMEDIATE")
        conn.execute(
            "UPDATE workspace_meta SET business_date = ? WHERE id = 1", ("2026-12-22",)
        )

        n_mod, n_stage = spec["modules"], spec["stages"]
        conn.executemany(
            "INSERT INTO modules (id, project_id, name, order_no, created_at, updated_at) "
            "VALUES (?, 1, ?, ?, ?, ?)",
            [(i, f"合成模块{i:02d}", i, now, now) for i in range(1, n_mod + 1)],
        )
        stages = []
        stages_by_mod: dict[int, list[int]] = {m: [] for m in range(1, n_mod + 1)}
        for sid in range(1, n_stage + 1):
            mid = ((sid - 1) % n_mod) + 1
            skey = STAGE_KEYS[(sid - 1) % len(STAGE_KEYS)]
            stages.append((sid, mid, skey))
            stages_by_mod[mid].append(sid)
            conn.execute(
                "INSERT INTO stages (id, module_id, stage_key, name, status, plan_start, plan_end, order_no) "
                "VALUES (?, ?, ?, ?, 'in_progress', '2026-10-01', '2027-06-30', ?)",
                (sid, mid, skey, f"合成阶段{skey}{sid}", sid),
            )

        def stage_of(mid: int, idx: int) -> int:
            lst = stages_by_mod[mid]
            return lst[idx % len(lst)]

        rid = 0
        task_ids: list[int] = []
        risk_ids: list[int] = []
        all_rec_rows = []
        task_rows = []
        risk_rows = []
        agenda_rows = []
        fts_rows = []

        def add_rec(kind, title, status, mid, sid, owner, order_no, due, extra_fields):
            nonlocal rid
            rid += 1
            all_rec_rows.append(
                (rid, kind, title, status, mid, sid, owner, order_no, due, today, now, 0, now)
            )
            fts_rows.append((rid, title, extra_fields.get("fts_body", ""), owner or "", kind))
            return rid

        owners = [f"负责人{k}" for k in range(1, 41)]
        for i in range(spec["tasks"]):
            mid = (i % n_mod) + 1
            sid = stage_of(mid, i // n_mod)
            if (i % 17) == 0:
                title = f"开发风险专项排查合成项{i}"
            else:
                title = f"合成迭代功能任务{mid}-{i}推进优化"
            st = ("todo", "doing", "done")[i % 3]
            owner = owners[i % len(owners)]
            due = f"2026-{((i % 12) + 1):02d}-{((i % 28) + 1):02d}"
            tid = add_rec("task", title, st, mid, sid, owner, i % 200, due, {"fts_body": f"合成任务详情 {title} 联调测试"})
            task_ids.append(tid)
            task_rows.append((tid, f"合成详情{i} 核心模块实现说明", "已完成" if st == "done" else ""))

        for i in range(spec["risks"]):
            mid = (i % n_mod) + 1
            sid = stage_of(mid, i // n_mod)
            title = f"合成风险{i} 交付延期或质量隐患"
            desc = f"风险描述正文{i} 可能影响联调与上线窗口"
            rk = add_rec("risk", title, ("open", "resolved", "ignored")[i % 3], mid, sid, owners[i % 40], i % 100, None, {"fts_body": desc})
            risk_ids.append(rk)
            risk_rows.append((rk, desc, "制定缓解措施", "", "2027-03-01", None))

        agenda_link_rows = []
        risk_link_rows = []
        for i in range(spec["agendas"]):
            mid = (i % n_mod) + 1
            sid = stage_of(mid, i // n_mod)
            title = f"合成周会汇报事项{i} 进展同步与决策"
            ag = add_rec("agenda", title, ("open", "done")[i % 2], mid, sid, owners[i % 40], i % 100, None, {"fts_body": "汇报详细内容与会议结论"})
            agenda_rows.append((ag, ("report", "communicate", "decide")[i % 3], f"汇报详情{i}", "已形成结论" if i % 2 else ""))
            t_ref = task_ids[i % len(task_ids)]
            r_ref = risk_ids[i % len(risk_ids)]
            agenda_link_rows.append((ag, t_ref))
            risk_link_rows.append((ag, r_ref))

        conn.executemany(
            "INSERT INTO records (id, kind, title, status, module_id, stage_id, owner, order_no, due_date, created_at, need_info, updated_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            [(r[0], r[1], r[2], r[3], r[4], r[5], r[6], r[7], r[8], r[9], r[11], r[10]) for r in all_rec_rows],
        )
        conn.executemany(
            "INSERT INTO task_details (record_id, detail, result) VALUES (?, ?, ?)", task_rows
        )
        conn.executemany(
            "INSERT INTO risk_details (record_id, description, action, note, due, resolved_at) VALUES (?, ?, ?, ?, ?, ?)",
            risk_rows,
        )
        conn.executemany(
            "INSERT INTO agenda_details (record_id, agenda_type, detail, conclusion) VALUES (?, ?, ?, ?)",
            agenda_rows,
        )
        conn.executemany(
            "INSERT INTO agenda_task_links (agenda_id, task_id) VALUES (?, ?)", agenda_link_rows
        )
        conn.executemany(
            "INSERT INTO agenda_risk_links (agenda_id, risk_id) VALUES (?, ?)", risk_link_rows
        )
        conn.executemany(
            "INSERT INTO record_fts (rowid, title, body, owner, kind) VALUES (?, ?, ?, ?, ?)", fts_rows
        )

        link_rows = []
        seen_links: set[tuple] = set()
        n_rec = rid
        while len(link_rows) < spec["links"]:
            sk, dk = rng.choice(("task", "risk", "agenda")), rng.choice(("task", "risk", "agenda"))
            si, di = rng.randint(1, n_rec), rng.randint(1, n_rec)
            ltype = rng.choice(("related", "depends", "progress", "next"))
            key = (sk, si, dk, di, ltype)
            if (sk == dk and si == di) or key in seen_links:
                continue
            seen_links.add(key)
            link_rows.append((sk, si, dk, di, ltype, "", now))
        conn.executemany(
            "INSERT INTO record_links (src_kind, src_id, dst_kind, dst_id, type, progress_key, created_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?)",
            link_rows,
        )
        for pool in ("record", "task", "risk", "agenda"):
            conn.execute("UPDATE id_alloc SET next_id = ? WHERE kind = ?", (n_rec + 1, pool))
        conn.execute("COMMIT")
        conn.execute("PRAGMA optimize")
        return {
            "modules": n_mod, "stages": n_stage, "tasks": spec["tasks"],
            "risks": spec["risks"], "agendas": spec["agendas"], "links": len(link_rows),
            "total_records": n_rec, "first_task_id": task_ids[0],
            "sample_stage_id": stages_by_mod[1][0],
        }
    except BaseException:
        if conn.in_transaction:
            conn.execute("ROLLBACK")
        raise
    finally:
        conn.close()


def _stats(samples: list[float], budget: float) -> dict:
    s = sorted(samples)
    n = len(s)
    p50 = s[max(0, math.ceil(0.50 * n) - 1)]
    p95 = s[max(0, math.ceil(0.95 * n) - 1)]
    return {
        "n": n,
        "p50_ms": round(p50, 3),
        "p95_ms": round(p95, 3),
        "min_ms": round(s[0], 3),
        "max_ms": round(s[-1], 3),
        "mean_ms": round(statistics.fmean(s), 3),
        "budget_p95_ms": budget,
        "passed": p95 <= budget,
    }


def run_bench_group(db_path: Path, scale: str, samples: int, warmup: int, kind_label: str) -> dict:
    migrate(db_path)
    counts = generate_dataset(db_path, scale)

    app = create_app(db_path, start_background=False, enable_jobs=False)
    app.include_router(router)
    catchalls = [r for r in app.router.routes if getattr(r, "path", "") == "/{full_path:path}"]
    rest = [r for r in app.router.routes if getattr(r, "path", "") != "/{full_path:path}"]
    app.router.routes[:] = rest + catchalls

    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = int(s.getsockname()[1])
    cfg = uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning", access_log=False)
    server = uvicorn.Server(cfg)
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    client = httpx.Client(base_url=f"http://127.0.0.1:{port}", timeout=15.0, trust_env=False)
    try:
        deadline = time.monotonic() + 15.0
        while time.monotonic() < deadline:
            try:
                if client.get("/readyz").status_code == 200:
                    break
            except httpx.HTTPError:
                pass
            time.sleep(0.05)
        else:
            raise RuntimeError("benchmark server failed to become ready")

        sess = client.get("/api/v2/session")
        rev = int(sess.json()["revision"])
        headers = {
            "X-CSRF-Token": sess.json()["data"]["csrf_token"],
            "X-Requested-With": "XMLHttpRequest",
        }

        def measure(fn, n):
            for _ in range(warmup):
                fn()
            out = []
            for _ in range(n):
                t0 = time.perf_counter()
                fn()
                out.append((time.perf_counter() - t0) * 1000.0)
            return out

        def do_p_b1():
            r = client.get("/api/v2/records", params={"limit": 50})
            assert r.status_code == 200

        def do_p_b2():
            r = client.get("/api/v2/records", params={"limit": 50, "include_facets": 1})
            assert r.status_code == 200

        patch_state = {"rev": rev, "idx": 0, "offset": 1000}

        def do_p_b4():
            r = client.patch(
                f"/api/v2/records/task/{counts['first_task_id'] + (patch_state['idx'] % 50)}",
                json={"changes": {"title": f"合成压测标题更新-{patch_state['offset']}"}},
                headers={**headers, "If-Match": f'"rev-{patch_state["rev"]}"'},
            )
            assert r.status_code == 200, r.text
            body = r.json()
            patch_state["rev"] = body["revision"]
            patch_state["idx"] += 1
            patch_state["offset"] += 1

        pre_payload = {
            "kind": "task",
            "candidate": {
                "title": "开发风险专项排查合成项0", "detail": "联调验证", "owner": "负责人1",
                "due_date": "2027-03-01", "stage_id": counts["sample_stage_id"], "module_id": 1,
            },
        }

        def do_p_b7():
            r = client.post("/api/v2/precheck/local", json=pre_payload, headers=headers)
            assert r.status_code == 200

        metrics = {
            "P-B1": _stats(measure(do_p_b1, samples), BUDGETS["P-B1"]),
            "P-B2": _stats(measure(do_p_b2, samples), BUDGETS["P-B2"]),
            "P-B4": _stats(measure(do_p_b4, samples), BUDGETS["P-B4"]),
            "P-B7": _stats(measure(do_p_b7, samples), BUDGETS["P-B7"]),
        }
        return {
            "db_kind": kind_label,
            "scale": scale,
            "data_counts": counts,
            "server": "uvicorn loopback HTTP (start_background=False)",
            "metrics": metrics,
            "all_passed": all(m["passed"] for m in metrics.values()),
        }
    finally:
        client.close()
        server.should_exit = True
        thread.join(timeout=15.0)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--scale", choices=tuple(SCALES), default="stress")
    parser.add_argument("--db-kind", choices=("native", "fuse", "both"), default="native")
    parser.add_argument("--db", default=None, help="Optional explicit sqlite path (single group)")
    parser.add_argument("--out", default=str(ROOT / ".artifacts" / "perf" / "records.json"))
    parser.add_argument("--samples", type=int, default=30)
    parser.add_argument("--warmup", type=int, default=5)
    args = parser.parse_args(argv)

    out_path = Path(args.out)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    doc: dict = {}
    if out_path.is_file():
        try:
            loaded = json.loads(out_path.read_text(encoding="utf-8"))
            if isinstance(loaded, dict):
                doc = loaded
        except ValueError:
            doc = {}

    doc.update({
        "generated_at": datetime.now(UTC).isoformat(),
        "environment": {
            "platform": platform.platform(),
            "python": platform.python_version(),
            "sqlite": sqlite3.sqlite_version,
            "cpu_count": os.cpu_count(),
        },
    })

    kinds = [args.db_kind] if args.db_kind != "both" else ["native", "fuse"]
    for k in kinds:
        if args.db:
            p = Path(args.db)
            p.parent.mkdir(parents=True, exist_ok=True)
            tmp_dir = None
        elif k == "native":
            tmp_dir = Path(tempfile.mkdtemp(prefix="tm2-records-bench-", dir="/tmp"))
            p = tmp_dir / "board.sqlite3"
        else:
            tmp_dir = Path(ROOT / ".runtime" / "tmp" / f"fuse-bench-{uuid.uuid4().hex[:8]}")
            tmp_dir.mkdir(parents=True, exist_ok=True)
            p = tmp_dir / "board.sqlite3"
        try:
            print(f"Running scale={args.scale} db_kind={k} on {p} ...", flush=True)
            group = run_bench_group(p, args.scale, max(20, args.samples), max(3, args.warmup), k)
            doc[k] = group
            print(json.dumps(group["metrics"], ensure_ascii=False, indent=2), flush=True)
            print(f"{k} all_passed={group['all_passed']}", flush=True)
        finally:
            if tmp_dir is not None:
                shutil.rmtree(tmp_dir, ignore_errors=True)

    out_path.write_text(json.dumps(doc, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"Wrote {out_path}")
    return 0 if all(doc[k]["all_passed"] for k in kinds if k in doc) else 1


if __name__ == "__main__":
    raise SystemExit(main())
