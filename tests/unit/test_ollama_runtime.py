from __future__ import annotations

import json
import os
import socket
import sys
import time
import urllib.request
from pathlib import Path

import pytest

from app.platform.ollama_runtime import OllamaSupervisor, resolve_models_dir, resolve_ollama_binary


class _FakeProc:
    def __init__(self, pid: int = 43210, exit_rc: int | None = None) -> None:
        self.pid = pid
        self.rc = exit_rc
        self.terminated = False
        self.killed = False

    def poll(self):
        return self.rc

    def terminate(self):
        self.terminated = True
        self.rc = -15

    def kill(self):
        self.killed = True
        self.rc = -9


def test_adopt_running_ollama_not_killed_on_stop(tmp_path):
    calls = []

    def fake_popen(*a, **kw):
        calls.append((a, kw))
        return _FakeProc()

    sup = OllamaSupervisor(
        enabled=True,
        ready_fn=lambda url, timeout=0.5: True,
        popen_factory=fake_popen,
        log_path=tmp_path / "ollama.log",
    )
    st = sup.start()
    assert st["state"] == "ready" and st["owned"] is False
    assert calls == []
    sup.stop()
    assert sup.status()["state"] == "ready"


def test_cold_start_spawns_and_stops_owned_process(tmp_path, monkeypatch):
    monkeypatch.setattr("app.platform.ollama_runtime._terminate_proc", lambda proc, grace=5.0: proc.terminate())
    home = tmp_path / "home"
    mdir = home / ".local" / "share" / "tm-board2-ollama" / "models"
    mdir.mkdir(parents=True)
    assert resolve_models_dir({}, home=home) == mdir

    fake_bin = home / ".local" / "share" / "tm-board2-ollama" / "bin" / "ollama"
    fake_bin.parent.mkdir(parents=True)
    fake_bin.write_text("#!/bin/sh\n", encoding="utf-8")
    fake_bin.chmod(0o755)
    assert resolve_ollama_binary({"PATH": ""}, home=home) == fake_bin

    ready_state = {"ready": False}
    spawned = []

    def fake_popen(cmd, env=None, **kw):
        assert cmd == [str(fake_bin), "serve"]
        assert env["OLLAMA_MODELS"] == str(mdir)
        assert env["OLLAMA_HOST"].endswith(":11434")
        assert env["LLAMA_ARG_CACHE_RAM"] == "512"
        assert env["OLLAMA_CONTEXT_LENGTH"] == "32768"
        assert env["OLLAMA_MAX_LOADED_MODELS"] == "1"
        assert kw.get("start_new_session") is True or sys.platform == "win32"
        proc = _FakeProc()
        spawned.append(proc)
        ready_state["ready"] = True
        return proc

    sup = OllamaSupervisor(
        enabled=True,
        env={"HOME": str(home)},
        binary=fake_bin,
        models_dir=mdir,
        ready_fn=lambda url, timeout=0.5: ready_state["ready"],
        popen_factory=fake_popen,
        log_path=tmp_path / "ollama.log",
        startup_timeout=2.0,
    )
    st = sup.start()
    assert st["state"] == "ready" and st["owned"] is True and len(spawned) == 1
    sup.stop()
    assert spawned[0].terminated is True and sup.owned is False


def test_missing_binary_and_disabled_do_not_raise(tmp_path):
    sup = OllamaSupervisor(
        enabled=True,
        binary=tmp_path / "nonexistent-ollama",
        ready_fn=lambda url, timeout=0.5: False,
        log_path=tmp_path / "o.log",
    )
    st = sup.start()
    assert st["state"] == "unavailable" and st["error"]
    assert sup.tick(force=True)["state"] == "unavailable"

    sup_off = OllamaSupervisor(
        enabled=False,
        binary=tmp_path / "nonexistent-ollama",
        ready_fn=lambda url, timeout=0.5: False,
    )
    assert sup_off.start()["state"] == "disabled"
    sup_off.stop()


def test_env_autostart_zero_disables():
    sup = OllamaSupervisor(env={"TM_BOARD2_OLLAMA_AUTOSTART": "0"})
    assert sup.enabled is False
    assert sup.start()["state"] == "disabled"


def _free_port() -> int:
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = int(s.getsockname()[1])
    s.close()
    return port


def _write_stub_ollama(tmp_path: Path) -> Path:
    script = tmp_path / "fake_ollama.py"
    script.write_text(
        """import http.server, json, os, sys
port = int(os.environ['OLLAMA_HOST'].rsplit(':', 1)[1])
class H(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        if self.path == '/api/tags':
            body = json.dumps({'models': []}).encode()
            self.send_response(200)
            self.send_header('Content-Type', 'application/json')
            self.send_header('Content-Length', str(len(body)))
            self.end_headers()
            self.wfile.write(body)
        else:
            self.send_response(404); self.end_headers()
    def log_message(self, *a):
        pass
http.server.ThreadingHTTPServer(('127.0.0.1', port), H).serve_forever()
""",
        encoding="utf-8",
    )
    wrapper = tmp_path / "ollama-stub"
    wrapper.write_text(f"#!/bin/sh\nexec {sys.executable} {script}\n", encoding="utf-8")
    wrapper.chmod(0o755)
    return wrapper


@pytest.mark.skipif(sys.platform == "win32", reason="stub 使用 shell 包装脚本")
def test_real_stub_lifecycle_crash_restart_and_adopt(tmp_path):
    stub = _write_stub_ollama(tmp_path)
    port = _free_port()
    url = f"http://127.0.0.1:{port}"

    sup = OllamaSupervisor(
        enabled=True,
        base_url=url,
        port=port,
        binary=stub,
        log_path=tmp_path / "stub.log",
        startup_timeout=10.0,
        check_interval=0.0,
        restart_backoff=0.0,
    )
    st = sup.start()
    assert st["state"] == "ready" and st["owned"] is True
    with urllib.request.urlopen(f"{url}/api/tags", timeout=2) as r:
        assert json.loads(r.read())["models"] == []

    # Crash owned process -> supervisor restarts it on tick(force=True)
    os.kill(int(st["pid"]), 9)
    deadline = time.time() + 5
    while time.time() < deadline:
        try:
            if sup.proc is not None and sup.proc.poll() is not None:
                break
        except Exception:
            break
        time.sleep(0.05)
    st2 = sup.tick(force=True)
    assert st2["state"] == "ready" and st2["owned"] is True and st2["pid"] != st["pid"]

    # Second supervisor adopts the already running process and never kills it on stop
    sup2 = OllamaSupervisor(enabled=True, base_url=url, port=port, binary=stub, startup_timeout=2.0)
    st_adopt = sup2.start()
    assert st_adopt["state"] == "ready" and st_adopt["owned"] is False
    sup2.stop()
    with urllib.request.urlopen(f"{url}/api/tags", timeout=2) as r:
        assert r.status == 200

    sup.stop()
    deadline = time.time() + 5
    while time.time() < deadline:
        try:
            urllib.request.urlopen(f"{url}/api/tags", timeout=0.2)
        except Exception:
            break
        time.sleep(0.05)
    else:
        raise AssertionError("owned stub Ollama still running after stop")


def test_launcher_supervisor_wires_ollama_companion(tmp_path, monkeypatch):
    import start_board2

    events: list[str] = []

    class FakeOllama:
        def __init__(self, **kw):
            self.kw = kw

        def start(self):
            events.append("start")
            return {"state": "ready", "owned": False, "base_url": "http://127.0.0.1:11434"}

        def tick(self):
            events.append("tick")
            return {}

        def stop(self):
            events.append("stop")

    monkeypatch.setattr("app.platform.ollama_runtime.OllamaSupervisor", FakeOllama)
    args = start_board2.build_parser().parse_args([
        "--port", str(_free_port()), "--once", "--runtime-dir", str(tmp_path),
        "--lock-file", str(tmp_path / "locks" / "s.lock"), "--log-file", str(tmp_path / "s.log"),
    ])
    sup = start_board2.Supervisor(args)
    monkeypatch.setattr(sup, "spawn", lambda: _FakeProc())
    monkeypatch.setattr(sup, "wait_ready", lambda proc: False)
    monkeypatch.setattr(sup, "terminate_child", lambda proc=None: None)
    rc = sup.run()
    assert rc == 2
    assert events[0] == "start" and events[-1] == "stop"


def test_cli_serve_wires_ollama_companion(monkeypatch, tmp_path):
    import uvicorn

    from app import cli

    events: list[str] = []

    class FakeOllama:
        enabled = True

        def __init__(self, **kw):
            pass

        def start(self):
            events.append("start")
            return {"state": "ready", "owned": True, "base_url": "http://127.0.0.1:11434"}

        def run_monitor(self, stop_event, interval=2.0):
            events.append("monitor")

        def stop(self):
            events.append("stop")

    monkeypatch.setattr("app.platform.ollama_runtime.OllamaSupervisor", FakeOllama)
    monkeypatch.setattr(uvicorn, "run", lambda *a, **kw: events.append("uvicorn"))
    monkeypatch.setattr("app.main.create_app", lambda **kw: object())
    db = tmp_path / "cli.sqlite3"
    rc = cli.main(["--db", str(db), "serve", "--port", str(_free_port())])
    assert rc == 0
    assert events[0] == "start" and "uvicorn" in events and events[-1] == "stop"
