from __future__ import annotations

import fcntl
import json
import os
import signal
import socket
import stat
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

import pytest

import start_board2
from app.platform import sandbox

ROOT = Path(__file__).resolve().parents[2]
VENV_PY = Path("/home/chialitung/.local/share/tm-board2-dev/venv/bin/python")


@pytest.fixture(autouse=True)
def _disable_ollama_companion(monkeypatch):
    monkeypatch.setenv("TM_BOARD2_OLLAMA_AUTOSTART", "0")


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def _clean_subprocess_env() -> dict:
    env = sandbox.clean_env()
    env["PYTHONPATH"] = str(ROOT)
    return env


def _wait_http(port: int, timeout: float = 20.0) -> dict:
    deadline = time.monotonic() + timeout
    url = f"http://127.0.0.1:{port}/readyz"
    while time.monotonic() < deadline:
        try:
            with urllib.request.urlopen(url, timeout=1.0) as r:
                if r.status == 200:
                    return json.loads(r.read().decode())
        except Exception:
            time.sleep(0.1)
    raise AssertionError(f"服务未在超时内就绪: {url}")


def test_cli_serve_rejects_8765_and_non_loopback(tmp_path):
    env = _clean_subprocess_env()
    for args in (
        ["serve", "--port", "8765"],
        ["serve", "--port", str(_free_port()), "--host", "0.0.0.0"],
    ):
        proc = subprocess.run(
            [str(VENV_PY), "-m", "app", "--db", str(tmp_path / "x.sqlite3"), *args],
            cwd=ROOT, env=env, capture_output=True, text=True, timeout=15,
        )
        assert proc.returncode != 0


def test_cli_backup_and_restore_check(tmp_path):
    db = tmp_path / "src" / "board.sqlite3"
    from app.platform.db.migrate import migrate
    from app.platform.db.uow import UnitOfWork

    migrate(db)
    with UnitOfWork(db) as uow:
        uow.conn.execute("INSERT INTO modules (id, name) VALUES (1, '备份模块')")

    bak = tmp_path / "backup.sqlite3"
    env = _clean_subprocess_env()
    p1 = subprocess.run(
        [str(VENV_PY), "-m", "app", "--db", str(db), "backup", str(bak)],
        cwd=ROOT, env=env, capture_output=True, text=True, timeout=30,
    )
    assert p1.returncode == 0, p1.stderr
    assert json.loads(p1.stdout)["ok"] is True

    p2 = subprocess.run(
        [str(VENV_PY), "-m", "app", "restore-check", str(bak)],
        cwd=ROOT, env=env, capture_output=True, text=True, timeout=30,
    )
    assert p2.returncode == 0 and json.loads(p2.stdout)["integrity_check"] == "ok"

    bad = tmp_path / "bad.sqlite3"
    bad.write_bytes(b"not a sqlite database at all")
    p3 = subprocess.run(
        [str(VENV_PY), "-m", "app", "restore-check", str(bad)],
        cwd=ROOT, env=env, capture_output=True, text=True, timeout=30,
    )
    assert p3.returncode != 0


def test_default_lock_and_port_config():
    args = start_board2.build_parser().parse_args([])
    sup = start_board2.Supervisor(args)
    assert sup.lock_path == ROOT / ".runtime/locks/service.lock"
    assert args.port == 18765
    assert args.once is False


def test_launcher_rejects_8765_and_lock_contention(tmp_path):
    assert start_board2.main(["--port", "8765", "--lock-file", str(tmp_path / "l.lock")]) != 0

    lock_file = tmp_path / "locks" / "service.lock"
    lock_file.parent.mkdir(parents=True)
    fd = os.open(lock_file, os.O_CREAT | os.O_RDWR, 0o600)
    fcntl.flock(fd, fcntl.LOCK_EX)
    try:
        rc = start_board2.main([
            "--port", str(_free_port()), "--lock-file", str(lock_file), "--log-file", str(tmp_path / "s.log"),
        ])
        assert rc == 9
    finally:
        fcntl.flock(fd, fcntl.LOCK_UN)
        os.close(fd)


def _pid_gone(pid: int) -> bool:
    p = Path(f"/proc/{pid}")
    if not p.exists():
        return True
    try:
        stat_txt = (p / "stat").read_text()
        return stat_txt.rsplit(")", 1)[1].strip().startswith("Z")
    except OSError:
        return True


def test_launcher_probe_failure_kills_child_and_cleans_env(tmp_path, monkeypatch, capsys):
    # Case 1: fake interpreter exits immediately -> exit non-zero and lock released.
    fake_exit = tmp_path / "fake_exit.py"
    fake_exit.write_text("#!/usr/bin/env python3\nimport sys\nsys.exit(3)\n")
    fake_exit.chmod(0o755)
    lock_file = tmp_path / "locks" / "a.lock"
    rc = start_board2.main([
        "--python", str(fake_exit), "--port", str(_free_port()),
        "--lock-file", str(lock_file), "--log-file", str(tmp_path / "a.log"),
        "--ready-timeout", "1", "--once",
    ])
    assert rc == 2

    # Lock must be free again after failure.
    fd = os.open(lock_file, os.O_CREAT | os.O_RDWR, 0o600)
    fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    fcntl.flock(fd, fcntl.LOCK_UN)
    os.close(fd)

    # Case 2: fake child hangs forever -> probe times out, launcher kills process group,
    # strips 1.0 env vars and injects sandbox XDG/TMPDIR.
    fake_hang = tmp_path / "fake_hang.py"
    fake_hang.write_text(
        "#!/usr/bin/env python3\nimport json, os, time\n"
        "from pathlib import Path\n"
        "Path(os.environ['TM_BOARD2_CHILD_PID_OUT']).write_text(str(os.getpid()))\n"
        "Path(os.environ['TM_BOARD2_ENV_OUT']).write_text(json.dumps(dict(os.environ)))\n"
        "time.sleep(60)\n"
    )
    fake_hang.chmod(0o755)
    pid_file = tmp_path / "child.pid"
    env_out = tmp_path / "child_env.json"
    monkeypatch.setenv("TM_BOARD2_CHILD_PID_OUT", str(pid_file))
    monkeypatch.setenv("TM_BOARD2_ENV_OUT", str(env_out))
    monkeypatch.setenv("TM_BOARD_DB", "/forbidden/board.sqlite3")
    monkeypatch.setenv("DEEPSEEK_API_KEY", "should-be-stripped")
    monkeypatch.setenv("TM_BOARD2_PORT", "18766")

    t0 = time.monotonic()
    rc2 = start_board2.main([
        "--python", str(fake_hang), "--runtime-dir", str(tmp_path / "rt"),
        "--port", str(_free_port()), "--lock-file", str(tmp_path / "locks" / "b.lock"),
        "--log-file", str(tmp_path / "b.log"), "--ready-timeout", "0.6", "--once",
    ])
    elapsed = time.monotonic() - t0
    assert rc2 == 2 and elapsed < 8
    child_pid = int(pid_file.read_text())
    assert _pid_gone(child_pid), "探活失败后子进程未被清理"
    child_env = json.loads(env_out.read_text())
    assert "TM_BOARD_DB" not in child_env and "DEEPSEEK_API_KEY" not in child_env
    assert child_env["TM_BOARD2_PORT"] == "18766"
    rt = tmp_path / "rt"
    assert Path(child_env["TMPDIR"]).is_relative_to(rt)
    assert Path(child_env["XDG_STATE_HOME"]).is_relative_to(rt)


def test_supervisor_backoff_restart_limit_in_process(tmp_path, monkeypatch):
    class FakeProc:
        def __init__(self, pid, returncode=1):
            self.pid = pid
            self.returncode = returncode

        def poll(self):
            return self.returncode

    spawned = []

    def fake_spawn(self):
        p = FakeProc(9000 + len(spawned))
        spawned.append(p)
        return p

    monkeypatch.setattr(start_board2.Supervisor, "spawn", fake_spawn)
    monkeypatch.setattr(start_board2.Supervisor, "wait_ready", lambda self, p: len(spawned) != 3)
    monkeypatch.setattr(start_board2.Supervisor, "terminate_child", lambda self, p=None: None)
    monkeypatch.setattr(signal, "signal", lambda *a, **k: None)

    args = start_board2.build_parser().parse_args([
        "--port", "18811", "--max-restarts", "2", "--backoff-base", "0.01",
        "--lock-file", str(tmp_path / "l.lock"),
    ])
    monkeypatch.setattr(start_board2.time, "sleep", lambda s: None)
    rc = start_board2.Supervisor(args).run()
    # First two become ready then crash -> restart #1 and #2; third fails probe -> exit 2.
    assert rc == 2 and len(spawned) == 3

    # Exhaustion path: every spawned child becomes ready then immediately crashes.
    spawned.clear()
    monkeypatch.setattr(start_board2.Supervisor, "wait_ready", lambda self, p: True)
    rc_exhaust = start_board2.Supervisor(args).run()
    assert rc_exhaust == 3 and len(spawned) == 3  # initial + 2 restarts


def test_launcher_real_end_to_end_once_signal_cleanup(tmp_path):
    port = _free_port()
    lock_file = tmp_path / "locks" / "service.lock"
    log_file = tmp_path / "logs" / "svc.log"
    proc = subprocess.Popen(
        [
            str(VENV_PY), str(ROOT / "start_board2.py"),
            "--once", "--port", str(port), "--db", str(tmp_path / "db" / "board.sqlite3"),
            "--lock-file", str(lock_file), "--log-file", str(log_file),
            "--python", str(VENV_PY), "--ready-timeout", "25",
        ],
        cwd=ROOT, env=_clean_subprocess_env(),
        stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
    )
    try:
        info = _wait_http(port, timeout=25)
        child_pid = info["pid"]
        assert lock_file.exists()
        assert Path(f"/proc/{child_pid}").exists()

        proc.send_signal(signal.SIGTERM)
        out, err = proc.communicate(timeout=20)
        assert proc.returncode == 0, f"{out}\n{err}\n{log_file.read_text()[-1000:]}"
        assert _pid_gone(child_pid), f"子进程 {child_pid} 未随启动器退出"

        # Lock released and port closed.
        fd = os.open(lock_file, os.O_CREAT | os.O_RDWR, 0o600)
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        fcntl.flock(fd, fcntl.LOCK_UN)
        os.close(fd)
        with pytest.raises(OSError):
            urllib.request.urlopen(f"http://127.0.0.1:{port}/readyz", timeout=0.5)
    finally:
        if proc.poll() is None:
            proc.kill()
            proc.wait(timeout=5)


def test_clean_env_discovers_vector_defaults_and_respects_override(tmp_path, monkeypatch):
    home = tmp_path / "home"
    venv_py = home / ".local/share/tm-board/launcher/vector-py3.12/bin/python"
    venv_py.parent.mkdir(parents=True)
    venv_py.write_text("#!/usr/bin/env python3\n")
    venv_py.chmod(0o755)
    sp = venv_py.parent.parent / "lib/python3.12/site-packages"
    (sp / "onnxruntime").mkdir(parents=True)
    (sp / "tokenizers").mkdir(parents=True)
    model_dir = home / ".local/state/tm-board/models/small-qdrant/rev1"
    model_dir.mkdir(parents=True)
    (model_dir / "model_optimized.onnx").write_bytes(b"onnx")
    (model_dir / "tokenizer.json").write_text("{}")
    monkeypatch.setenv("HOME", str(home))

    env = start_board2.clean_env(tmp_path / "rt", base={})
    assert env["TM_BOARD2_VECTOR_PYTHON"] == str(venv_py)
    assert env["TM_BOARD2_VECTOR_MODEL_DIR"] == str(model_dir)
    assert env["TM_BOARD2_VECTOR_MODEL"] == "BAAI/bge-small-zh-v1.5"

    disabled = start_board2.clean_env(tmp_path / "rt", base={"TM_BOARD2_VECTOR_PYTHON": ""})
    assert disabled.get("TM_BOARD2_VECTOR_PYTHON") == ""

    custom = start_board2.clean_env(
        tmp_path / "rt", base={"TM_BOARD2_VECTOR_PYTHON": "/custom/python", "TM_BOARD2_VECTOR_MODEL_DIR": str(model_dir)}
    )
    assert custom["TM_BOARD2_VECTOR_PYTHON"] == "/custom/python"
