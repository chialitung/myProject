"""Probe SQLite WAL/locking, crash recovery and mmap on the target filesystem."""

from __future__ import annotations

import argparse
import json
import mmap
import os
import sqlite3
import subprocess
import sys
import threading
import time
from pathlib import Path


def run_probe(work_dir: Path) -> dict:
    work_dir = work_dir.resolve()
    work_dir.mkdir(parents=True, exist_ok=True)
    db = work_dir / f"probe-{os.getpid()}.sqlite3"

    fs_line = subprocess.check_output(["df", "-T", str(work_dir)], text=True).splitlines()[-1]
    res: dict = {"probe_dir": str(work_dir), "fs": fs_line.split()[1]}

    conn = sqlite3.connect(db, timeout=5)
    res["journal_mode"] = conn.execute("PRAGMA journal_mode=WAL").fetchone()[0]
    conn.execute("PRAGMA synchronous=NORMAL")
    conn.execute("CREATE TABLE t(id INTEGER PRIMARY KEY, v TEXT)")
    conn.commit()
    conn.close()

    dtest = work_dir / f"chmod-dir-{os.getpid()}"
    dtest.mkdir(exist_ok=True)
    os.chmod(dtest, 0o700)
    res["chmod_dir_requested"] = "0o700"
    res["chmod_dir_actual_octal"] = oct(dtest.stat().st_mode & 0o777)
    os.chmod(db, 0o600)
    res["chmod_db_requested"] = "0o600"
    res["chmod_db_actual_octal"] = oct(db.stat().st_mode & 0o777)
    res["posix_permissions_effective"] = res["chmod_dir_actual_octal"] == "0o700"
    res["db_uid"] = db.stat().st_uid
    res["current_uid"] = os.getuid()

    errors: list[str] = []
    stop = threading.Event()

    def reader() -> None:
        try:
            rc = sqlite3.connect(db, timeout=5)
            while not stop.is_set():
                rc.execute("SELECT count(*) FROM t").fetchone()
            rc.close()
        except Exception as exc:  # noqa: BLE001
            errors.append(f"{type(exc).__name__}: {exc}")

    rt = threading.Thread(target=reader, daemon=True)
    rt.start()
    t0 = time.perf_counter()
    conn = sqlite3.connect(db, timeout=5, isolation_level=None)
    conn.execute("PRAGMA busy_timeout=5000")
    for i in range(2000):
        conn.execute("BEGIN IMMEDIATE")
        conn.execute("INSERT INTO t(v) VALUES (?)", (f"row-{i}",))
        conn.execute("COMMIT")
    res["2000_tx_seconds"] = round(time.perf_counter() - t0, 3)
    stop.set()
    rt.join(timeout=5)
    conn.close()
    res["concurrency_errors"] = errors

    lat: list[float] = []
    conn = sqlite3.connect(db, timeout=5, isolation_level=None)
    conn.execute("PRAGMA busy_timeout=5000")
    for i in range(200):
        start = time.perf_counter()
        conn.execute("BEGIN IMMEDIATE")
        conn.execute("UPDATE t SET v=? WHERE id=?", (f"u-{i}", i + 1))
        conn.execute("COMMIT")
        lat.append((time.perf_counter() - start) * 1000)
    lat.sort()
    res["single_write_ms_p50"] = round(lat[len(lat) // 2], 2)
    res["single_write_ms_p95"] = round(lat[int(len(lat) * 0.95)], 2)
    conn.close()

    crash_script = (
        "import sqlite3, os\n"
        f"c = sqlite3.connect({str(db)!r}, isolation_level=None)\n"
        "c.execute('PRAGMA journal_mode=WAL')\n"
        "c.execute(\"INSERT INTO t(v) VALUES ('committed-before-crash')\")\n"
        "c.execute('BEGIN IMMEDIATE')\n"
        "c.execute(\"INSERT INTO t(v) VALUES ('uncommitted-crash')\")\n"
        "os.kill(os.getpid(), 9)\n"
    )
    subprocess.run([sys.executable, "-c", crash_script], check=False, timeout=30)
    conn = sqlite3.connect(db)
    res["post_crash_integrity"] = conn.execute("PRAGMA integrity_check").fetchone()[0]
    res["committed_before_crash_present"] = conn.execute(
        "SELECT count(*) FROM t WHERE v='committed-before-crash'"
    ).fetchone()[0]
    res["uncommitted_absent"] = (
        conn.execute("SELECT count(*) FROM t WHERE v='uncommitted-crash'").fetchone()[0] == 0
    )
    conn.close()

    fpath = work_dir / f"mmap-{os.getpid()}.bin"
    data = os.urandom(1024 * 1024)
    fpath.write_bytes(data)
    try:
        with open(fpath, "rb") as f, mmap.mmap(f.fileno(), 0, access=mmap.ACCESS_READ) as m:
            res["readonly_mmap_ok"] = m[:512] == data[:512] and m[-512:] == data[-512:]
    except Exception as exc:  # noqa: BLE001
        res["readonly_mmap_ok"] = f"{type(exc).__name__}: {exc}"

    wal_ok = (
        str(res["journal_mode"]).lower() == "wal"
        and not errors
        and res["post_crash_integrity"] == "ok"
        and res["committed_before_crash_present"] == 1
        and res["uncommitted_absent"]
        and res["readonly_mmap_ok"] is True
    )
    res["recommended_profile"] = "wal" if wal_ok else "delete"

    for p in work_dir.glob(f"probe-{os.getpid()}.sqlite3*"):
        p.unlink()
    for extra in (dtest, fpath):
        try:
            extra.unlink() if extra.is_file() else extra.rmdir()
        except OSError:
            pass
    return res


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--dir", type=Path, default=None)
    parser.add_argument("--out", type=Path, default=None)
    args = parser.parse_args()
    root = Path(__file__).resolve().parents[1]
    target = args.dir or root / ".runtime" / "db"
    result = run_probe(target)
    out = args.out or root / ".artifacts" / "fuse-probe.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
