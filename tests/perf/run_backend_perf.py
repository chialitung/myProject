"""Backend query benchmarks for M2 views (P-B5 gantt, P-B6 neighborhood)."""

from __future__ import annotations

import argparse
import json
import math
import os
import platform
import random
import shutil
import sqlite3
import tempfile
import time
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

from app.domain_common import STAGE_KEYS, STAGE_NAMES
from app.main import create_app
from app.platform.db import engine
from app.platform.db.migrate import migrate
from app.platform.sandbox import ROOT, RUNTIME_DIR, mount_info

PROFILE_SIZES = {
    "daily": {"modules": 9, "stages": 22, "tasks": 200, "risks": 0, "agendas": 0, "links": 300},
    "stress": {"modules": 32, "stages": 160, "tasks": 3200, "risks": 300, "agendas": 500, "links": 6000},
    "scale": {"modules": 100, "stages": 800, "tasks": 30000, "risks": 0, "agendas": 0, "links": 10000},
}


def _open_conn(target):
    if isinstance(target, sqlite3.Connection):
        return target, False
    if hasattr(target, "execute") and hasattr(target, "commit"):
        return target, False
    db_path = None
    if isinstance(target, (str, Path)):
        db_path = Path(target)
    elif hasattr(target, "db_path"):
        db_path = Path(target.db_path)
    elif hasattr(target, "state") and hasattr(target.state, "ctx"):
        db_path = Path(target.state.ctx.db_path)
    if db_path is None:
        raise TypeError("generate_profile 需要 sqlite3 连接、db_path 或 AppContext")
    return engine.connect(db_path), True


def generate_profile(conn_or_client, profile: str | dict) -> dict:
    spec = PROFILE_SIZES[profile] if isinstance(profile, str) else dict(profile)
    conn, owns_conn = _open_conn(conn_or_client)
    rng = random.Random(20261222)
    today = date.today()
    now_iso = datetime.now(UTC).isoformat()
    owners = [f"负责人{i:02d}" for i in range(12)]
    mod_count = int(spec.get("modules", 10))
    stage_count = int(spec.get("stages", 20))
    task_count = int(spec.get("tasks", 200))
    risk_count = int(spec.get("risks", 0))
    agenda_count = int(spec.get("agendas", 0))
    link_target = int(spec.get("links", 0))

    own_tx = not conn.in_transaction
    try:
        if own_tx:
            conn.execute("BEGIN IMMEDIATE")
        conn.execute(
            "INSERT OR IGNORE INTO projects (id, name, description, status, updated_at) "
            "VALUES (1, '压测项目', '性能合成数据', 'in_progress', ?)",
            (now_iso,),
        )
        existing_max_mod = int(conn.execute("SELECT COALESCE(MAX(id), 0) FROM modules").fetchone()[0])
        existing_max_st = int(conn.execute("SELECT COALESCE(MAX(id), 0) FROM stages").fetchone()[0])

        mod_ids = list(range(existing_max_mod + 1, existing_max_mod + 1 + mod_count))
        mod_rows = [
            (mid, "M%03d" % idx, f"模块{idx:03d}", idx, now_iso, now_iso)
            for idx, mid in enumerate(mod_ids, start=1)
        ]
        conn.executemany(
            "INSERT INTO modules (id, project_id, code, name, order_no, created_at, updated_at) "
            "VALUES (?, 1, ?, ?, ?, ?, ?)",
            mod_rows,
        )

        st_rows = []
        st_pairs: list[tuple[int, int]] = []
        for i in range(stage_count):
            sid = existing_max_st + 1 + i
            mid = mod_ids[i % mod_count]
            key = STAGE_KEYS[i % len(STAGE_KEYS)]
            ps = (today + timedelta(days=(i * 5 % 90) - 30)).isoformat()
            pe = (today + timedelta(days=(i * 5 % 90) - 16)).isoformat()
            status = ("not_started", "in_progress", "done", "blocked")[i % 4]
            st_rows.append(
                (sid, mid, i + 1, key, STAGE_NAMES[key], status, ps, pe, 50.0 if status == "in_progress" else 0.0, i + 1, now_iso, now_iso)
            )
            st_pairs.append((sid, mid))
        conn.executemany(
            "INSERT INTO stages (id, module_id, seq, stage_key, name, status, plan_start, plan_end, progress, order_no, created_at, updated_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            st_rows,
        )

        rec_start = max(
            int(conn.execute("SELECT COALESCE(MAX(next_id), 1) FROM id_alloc WHERE kind = 'record'").fetchone()[0]),
            int(conn.execute("SELECT COALESCE(MAX(id), 0) + 1 FROM records").fetchone()[0]),
        )
        rec_rows = []
        detail_rows = []
        fts_rows = []
        all_endpoints: list[tuple[str, int]] = []
        task_endpoints: list[tuple[str, int]] = []
        next_id = rec_start

        def add_record(kind: str, status: str, title: str, body: str) -> None:
            nonlocal next_id
            uid = next_id
            next_id += 1
            sid, mid = st_pairs[(uid - rec_start) % len(st_pairs)] if st_pairs else (None, mod_ids[0])
            owner = owners[uid % len(owners)]
            plan_s = (today + timedelta(days=(uid * 13 % 90) - 30)).isoformat()
            due_d = (today + timedelta(days=(uid * 13 % 90) - 23)).isoformat()
            rec_rows.append(
                (uid, kind, title, status, mid, sid, owner, uid, plan_s, due_d, now_iso, now_iso)
            )
            fts_rows.append((uid, title, body, owner, kind))
            all_endpoints.append((kind, uid))
            if kind == "task":
                task_endpoints.append(("task", uid))
                detail_rows.append((uid, body, ""))

        for i in range(task_count):
            add_record("task", ("todo", "doing", "done")[i % 3], f"工作项{i:05d} 开发实施任务", f"任务详情 {i} 模块研发联调")
        risk_start = next_id
        for i in range(risk_count):
            add_record("risk", ("open", "resolved", "ignored")[i % 3], f"风险{i:04d} 供应链延期风险", f"风险描述 {i} 需跟进闭环")
        risk_end = next_id
        ag_start = next_id
        for i in range(agenda_count):
            add_record("agenda", ("open", "done")[i % 2], f"事项{i:04d} 评审汇报事项", f"事项详情 {i} 周报沟通决策")
        ag_end = next_id

        for offset in range(0, len(rec_rows), 1000):
            chunk = rec_rows[offset : offset + 1000]
            conn.executemany(
                "INSERT INTO records (id, kind, title, status, module_id, stage_id, owner, order_no, plan_start, due_date, created_at, updated_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                chunk,
            )
        conn.executemany(
            "INSERT INTO task_details (record_id, detail, result) VALUES (?, ?, ?)",
            detail_rows,
        )
        if risk_start < risk_end:
            conn.executemany(
                "INSERT INTO risk_details (record_id, description) VALUES (?, ?)",
                [(uid, f"风险描述 {uid} 需跟进闭环") for uid in range(risk_start, risk_end)],
            )
        if ag_start < ag_end:
            conn.executemany(
                "INSERT INTO agenda_details (record_id, agenda_type) VALUES (?, ?)",
                [(uid, ("report", "communicate", "decide")[uid % 3]) for uid in range(ag_start, ag_end)],
            )
        for offset in range(0, len(fts_rows), 1000):
            conn.executemany(
                "INSERT INTO record_fts (rowid, title, body, owner, kind) VALUES (?, ?, ?, ?, ?)",
                fts_rows[offset : offset + 1000],
            )

        first_task_id = task_endpoints[0][1] if task_endpoints else None
        inserted_links = 0
        if link_target and task_endpoints:
            seed_edges = []
            if first_task_id is not None:
                for other in task_endpoints[1:6]:
                    seed_edges.append(("task", first_task_id, "task", other[1], "related", "", now_iso))
            conn.executemany(
                "INSERT OR IGNORE INTO record_links (src_kind, src_id, dst_kind, dst_id, type, progress_key, created_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?)",
                seed_edges,
            )
            base_changes = conn.total_changes
            attempts = 0
            while conn.total_changes - base_changes < link_target and attempts < link_target * 20:
                batch = []
                for _ in range(500):
                    sk, si = all_endpoints[rng.randrange(len(all_endpoints))]
                    dk, di = all_endpoints[rng.randrange(len(all_endpoints))]
                    if sk == dk and si == di:
                        continue
                    rtype = rng.choice(("related", "depends", "next", "progress"))
                    batch.append((sk, si, dk, di, rtype, "", now_iso))
                conn.executemany(
                    "INSERT OR IGNORE INTO record_links (src_kind, src_id, dst_kind, dst_id, type, progress_key, created_at) "
                    "VALUES (?, ?, ?, ?, ?, ?, ?)",
                    batch,
                )
                attempts += 500
            inserted_links += conn.total_changes - base_changes

        for pool_kind, max_val in (
            ("record", next_id),
            ("module", mod_ids[-1] + 1 if mod_ids else 1),
            ("stage", existing_max_st + stage_count + 1),
            ("task", next_id),
            ("risk", risk_end),
            ("agenda", ag_end),
        ):
            conn.execute(
                "INSERT INTO id_alloc (kind, next_id) VALUES (?, ?) "
                "ON CONFLICT(kind) DO UPDATE SET next_id = MAX(next_id, excluded.next_id)",
                (pool_kind, max(1, max_val)),
            )
        conn.execute("UPDATE workspace_meta SET revision = revision + 1, updated_at = ? WHERE id = 1", (now_iso,))
        if own_tx:
            conn.execute("COMMIT")
    except BaseException:
        if own_tx and conn.in_transaction:
            conn.execute("ROLLBACK")
        raise
    finally:
        if owns_conn:
            conn.close()

    return {
        "profile": spec,
        "modules": mod_count,
        "stages": stage_count,
        "tasks": task_count,
        "risks": risk_count,
        "agendas": agenda_count,
        "links_target": link_target,
        "sample_task_id": first_task_id,
    }


def _percentiles_ms(samples_s: list[float]) -> dict:
    vals = sorted(s * 1000.0 for s in samples_s)
    n = len(vals)
    p50 = vals[min(n - 1, max(0, math.ceil(0.50 * n) - 1))]
    p95 = vals[min(n - 1, max(0, math.ceil(0.95 * n) - 1))]
    return {"n": n, "p50_ms": round(p50, 3), "p95_ms": round(p95, 3), "min_ms": round(vals[0], 3), "max_ms": round(vals[-1], 3)}


def _bench_on_db(db_path: Path, scale: str, iterations: int, fuse_db: Path | None = None) -> dict:
    from fastapi.testclient import TestClient

    from app.api.views import router as views_router
    from app.api.workspace import router as workspace_router

    migrate(db_path)
    conn = engine.connect(db_path)
    try:
        info = generate_profile(conn, scale)
        root_row = conn.execute(
            "SELECT src_id FROM record_links WHERE src_kind = 'task' "
            "GROUP BY src_id HAVING COUNT(*) BETWEEN 3 AND 8 ORDER BY src_id LIMIT 1"
        ).fetchone()
        root_id = int(root_row[0]) if root_row else info["sample_task_id"]
    finally:
        conn.close()

    app = create_app(db_path, start_background=False)
    app.include_router(workspace_router)
    app.include_router(views_router)
    routes = app.router.routes
    catch_all = [r for r in routes if getattr(r, "path", "") == "/{full_path:path}"]
    app.router.routes[:] = [r for r in routes if getattr(r, "path", "") != "/{full_path:path}"] + catch_all

    today = date.today()
    start = (today - timedelta(days=15)).isoformat()
    end = (today + timedelta(days=15)).isoformat()
    gantt_url = f"/api/v2/gantt?start={start}&end={end}"
    graph_url = f"/api/v2/graph/neighborhood?root=task:{root_id}&depth=1"

    results = {}
    with TestClient(app) as client:
        for _ in range(3):
            r1 = client.get(gantt_url)
            r2 = client.get(graph_url)
            assert r1.status_code == 200 and r2.status_code == 200, (r1.status_code, r2.status_code)

        g_samples = []
        for _ in range(iterations):
            t0 = time.perf_counter()
            resp = client.get(gantt_url)
            g_samples.append(time.perf_counter() - t0)
            assert resp.status_code == 200
        results["gantt"] = {
            **_percentiles_ms(g_samples),
            "budget_p95_ms": 35.0,
            "rows_in_last_response": len(resp.json()["data"]["rows"]),
            "bytes_last_response": len(resp.content),
        }

        n_samples = []
        for _ in range(iterations):
            t0 = time.perf_counter()
            resp = client.get(graph_url)
            n_samples.append(time.perf_counter() - t0)
            assert resp.status_code == 200
        results["graph_neighborhood"] = {
            **_percentiles_ms(n_samples),
            "budget_p95_ms": 35.0,
            "nodes_in_last_response": len(resp.json()["data"]["nodes"]),
            "edges_in_last_response": len(resp.json()["data"]["edges"]),
        }

    results["gantt"]["passed"] = results["gantt"]["p95_ms"] <= 35.0
    results["graph_neighborhood"]["passed"] = results["graph_neighborhood"]["p95_ms"] <= 35.0
    results["db_path"] = str(db_path)
    results["mount_fstype"] = mount_info(db_path)[1]
    return results


def run_benchmark(scale: str = "stress", iterations: int = 30, include_fuse: bool = False) -> dict:
    native_tmp = Path(tempfile.mkdtemp(prefix=f"tm2-bench-{scale}-", dir="/tmp"))
    try:
        native_res = _bench_on_db(native_tmp / "board.sqlite3", scale, iterations)
    finally:
        shutil.rmtree(native_tmp, ignore_errors=True)

    report = {
        "scale": scale,
        "generated_at": datetime.now(UTC).isoformat(),
        "environment": {
            "python": platform.python_version(),
            "sqlite": sqlite3.sqlite_version,
            "platform": platform.platform(),
            "pid": os.getpid(),
        },
        "native": native_res,
        "budgets": {"P-B5_gantt_p95_ms": 35.0, "P-B6_neighborhood_p95_ms": 35.0},
    }
    report["passed"] = native_res["gantt"]["passed"] and native_res["graph_neighborhood"]["passed"]

    if include_fuse:
        fuse_dir = RUNTIME_DIR / "perf" / f"bench-{os.getpid()}"
        fuse_dir.mkdir(parents=True, exist_ok=True)
        try:
            report["fuse"] = _bench_on_db(fuse_dir / "board.sqlite3", scale, iterations)
        finally:
            shutil.rmtree(fuse_dir, ignore_errors=True)

    out_path = ROOT / ".artifacts" / "perf" / "views.json"
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    return report


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--scale", default="stress", choices=("daily", "stress", "scale"))
    parser.add_argument("--iterations", type=int, default=30)
    parser.add_argument("--fuse", action="store_true")
    args = parser.parse_args()
    report = run_benchmark(args.scale, max(20, args.iterations), args.fuse)
    n = report["native"]
    print(
        f"P-B5 gantt native: P50={n['gantt']['p50_ms']}ms P95={n['gantt']['p95_ms']}ms "
        f"(budget 35ms, passed={n['gantt']['passed']})"
    )
    print(
        f"P-B6 neighborhood native: P50={n['graph_neighborhood']['p50_ms']}ms "
        f"P95={n['graph_neighborhood']['p95_ms']}ms (budget 35ms, passed={n['graph_neighborhood']['passed']})"
    )
    if "fuse" in report:
        f = report["fuse"]
        print(
            f"FUSE 参考值: gantt P95={f['gantt']['p95_ms']}ms, "
            f"neighborhood P95={f['graph_neighborhood']['p95_ms']}ms"
        )
    print(f"结果已写入 {ROOT / '.artifacts' / 'perf' / 'views.json'}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
