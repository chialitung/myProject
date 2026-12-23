from __future__ import annotations

import json
import os
import signal
import socket
import subprocess
import time
import urllib.request
from pathlib import Path

from app.platform.db.migrate import verify_database
from app.platform.sandbox import clean_env

ROOT = Path(__file__).resolve().parents[2]
VENV_PY = Path("/home/chialitung/.local/share/tm-board2-dev/venv/bin/python")


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def _ready_info(port: int) -> dict | None:
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/readyz", timeout=1.0) as r:
            if r.status == 200:
                return json.loads(r.read().decode())
    except Exception:
        return None
    return None


def test_supervisor_recovers_killed_child_and_entry_script(tmp_path):
    port = _free_port()
    db = tmp_path / "db" / "board.sqlite3"
    lock_file = tmp_path / "locks" / "service.lock"
    log_file = tmp_path / "logs" / "service.log"
    sup_log = tmp_path / "supervisor.log"

    env = clean_env(runtime_dir=tmp_path / "rt")
    env["PYTHONPATH"] = str(ROOT)
    env["TM_BOARD2_PORT"] = str(port)

    # Launch through start-linux.sh end-to-end.
    sup_log_f = open(sup_log, "wb")
    sh_proc = subprocess.Popen(
        [
            str(ROOT / "start-linux.sh"),
            "--db", str(db), "--runtime-dir", str(tmp_path / "rt"),
            "--lock-file", str(lock_file), "--log-file", str(log_file),
            "--python", str(VENV_PY), "--backoff-base", "0.2", "--max-restarts", "5",
            "--ready-timeout", "20",
        ],
        cwd=ROOT, env=env, stdout=sup_log_f, stderr=subprocess.STDOUT, start_new_session=True,
    )
    try:
        deadline = time.monotonic() + 25
        info = None
        while time.monotonic() < deadline:
            info = _ready_info(port)
            if info:
                break
            time.sleep(0.2)
        assert info is not None, sup_log.read_text()[-1500:] if sup_log.exists() else "not ready"

        child_pid = int(info["pid"])
        assert child_pid != os.getpid() and child_pid != 1281257

        # Kill the child with SIGKILL (only our own spawned service child).
        os.kill(child_pid, signal.SIGKILL)

        deadline = time.monotonic() + 20
        recovered = None
        while time.monotonic() < deadline:
            new_info = _ready_info(port)
            if new_info and int(new_info["pid"]) != child_pid:
                recovered = new_info
                break
            time.sleep(0.3)
        assert recovered is not None, "子进程被 SIGKILL 后监督器未拉起新进程并使 /readyz 恢复"
        new_child_pid = int(recovered["pid"])

        sh_proc.send_signal(signal.SIGTERM)
        rc = sh_proc.wait(timeout=20)
        assert rc == 0, sup_log.read_text()[-1500:]

        # Child process gone and DB data preserved and intact.
        assert not Path(f"/proc/{new_child_pid}").exists() or (Path(f"/proc/{new_child_pid}/stat").read_text().rsplit(")", 1)[1].strip().startswith("Z"))
        rep = verify_database(db)
        assert rep["ok"] and rep["integrity_check"] == "ok"
        assert log_file.exists()
    finally:
        if sh_proc.poll() is None:
            sh_proc.kill()
            sh_proc.wait(timeout=5)
        sup_log_f.close()
