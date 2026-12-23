from __future__ import annotations

import sys
import textwrap

import pytest

from app.modules.knowledge.infrastructure.vector_client import VectorClient, VectorUnavailable

FORBIDDEN_NATIVE = ("numpy", "onnxruntime", "fastembed")


def _assert_no_native_libs():
    for name in FORBIDDEN_NATIVE:
        assert name not in sys.modules, f"主进程禁止加载 {name}"


STUB_SCRIPT = r"""
import json, os, sys, time

mode = os.environ.get("STUB_MODE", "ok")
for line in sys.stdin:
    line = line.strip()
    if not line:
        continue
    msg = json.loads(line)
    rid = msg.get("request_id")
    if msg.get("type") == "hello":
        if mode == "hello_crash":
            sys.exit(1)
        sys.stdout.write(json.dumps({"type": "hello", "request_id": rid, "model": "stub-vec", "dim": 4}) + "\n")
        sys.stdout.flush()
    elif msg.get("type") == "embed":
        texts = msg.get("texts", [])
        if mode == "hang":
            time.sleep(30)
        elif mode == "crash":
            sys.exit(2)
        vecs = []
        for t in texts:
            n = float(len(t)) or 1.0
            vecs.append([n, 1.0, 0.5, 0.25])
        sys.stdout.write(json.dumps({"type": "result", "request_id": rid, "vectors": vecs}) + "\n")
        sys.stdout.flush()
"""


@pytest.fixture
def stub_script(tmp_path, monkeypatch):
    script = tmp_path / "stub_vector_worker.py"
    script.write_text(textwrap.dedent(STUB_SCRIPT), encoding="utf-8")
    monkeypatch.delenv("STUB_MODE", raising=False)
    return script


def test_no_native_imports_on_import_and_plain_default_not_installed(monkeypatch):
    monkeypatch.delenv("TM_BOARD2_VECTOR_PYTHON", raising=False)
    _assert_no_native_libs()
    vc = VectorClient()
    assert vc.status()["state"] == "not_installed"
    with pytest.raises(VectorUnavailable):
        vc.embed(["测试"])
    vc.close()
    _assert_no_native_libs()


def test_stub_hello_embed_batching_and_close(stub_script):
    _assert_no_native_libs()
    vc = VectorClient(python_path=sys.executable, worker_script=stub_script, embed_timeout=2.0)
    try:
        vecs = vc.embed([f"文本{i}" for i in range(70)])
        assert len(vecs) == 70 and len(vecs[0]) == 4 and vecs[0][0] == 3.0
        assert vc.status()["state"] == "ready" and vc.status()["model"] == "stub-vec" and vc.dim == 4
    finally:
        proc = vc._proc
        vc.close()
    assert proc.poll() is not None
    _assert_no_native_libs()


def test_timeout_kill_and_degradation(stub_script, monkeypatch):
    monkeypatch.setenv("STUB_MODE", "hang")
    vc = VectorClient(python_path=sys.executable, worker_script=stub_script, embed_timeout=0.3)
    try:
        with pytest.raises(VectorUnavailable):
            vc.embed(["会超时的文本"])
        assert vc._proc is None
        assert vc.status()["state"] == "degraded"
        assert vc.backoff_delays == [1.0]
    finally:
        vc.close()
    _assert_no_native_libs()


def test_crash_backoff_schedule_and_circuit_breaker_5_failures_and_half_open(stub_script, monkeypatch):
    monkeypatch.setenv("STUB_MODE", "crash")
    vc = VectorClient(
        python_path=sys.executable,
        worker_script=stub_script,
        embed_timeout=2.0,
        hello_timeout=2.0,
        backoff_base=1.0,
        circuit_breaker_seconds=60.0,
        sleep_fn=lambda s: None,
    )
    try:
        for i in range(5):
            with pytest.raises(VectorUnavailable):
                vc.embed([f"崩溃{i}"])
        assert vc.backoff_delays == [1.0, 2.0, 4.0, 8.0]
        st = vc.status()
        assert st["state"] == "circuit_open" and st["consecutive_failures"] == 5
        assert st["circuit_open_remaining_s"] > 50

        # While breaker open, no new process spawned
        with pytest.raises(VectorUnavailable):
            vc.embed(["熔断中"])
        assert vc._proc is None and vc.status()["state"] == "circuit_open"

        # Half-open after simulated expiry: switch stub to healthy then verify recovery
        monkeypatch.setenv("STUB_MODE", "ok")
        vc.circuit_open_until = 0.0
        vecs = vc.embed(["恢复后文本"])
        assert len(vecs) == 1 and vc.status()["state"] == "ready" and vc.consecutive_failures == 0
    finally:
        vc.close()
    _assert_no_native_libs()


def test_real_bundled_worker_process(monkeypatch):
    from app.modules.knowledge.infrastructure.vector_client import DEFAULT_WORKER_SCRIPT

    monkeypatch.setenv("TM_BOARD2_VECTOR_HASH", "1")
    _assert_no_native_libs()
    vc = VectorClient(python_path=sys.executable, worker_script=DEFAULT_WORKER_SCRIPT)
    try:
        vecs = vc.embed(["支付接口超时", "支付接口超时"])
        assert len(vecs) == 2 and vecs[0] == vecs[1]
    finally:
        vc.close()
    _assert_no_native_libs()


def test_real_onnx_vector_worker_semantic_and_isolation(monkeypatch):
    from pathlib import Path

    from app.modules.knowledge.infrastructure.vector_client import DEFAULT_WORKER_SCRIPT

    home = Path.home()
    py_candidates = sorted((home / ".local/share/tm-board/launcher").glob("vector-py3.*/bin/python"), reverse=True)
    py = next((p for p in py_candidates if p.is_file()), None)
    models = list((home / ".local/state/tm-board/models").glob("small-qdrant/*/model_optimized.onnx"))
    if py is None or not models:
        pytest.skip("本机未安装向量解释器或模型目录")

    model_dir = models[0].parent
    monkeypatch.setenv("TM_BOARD2_VECTOR_MODEL_DIR", str(model_dir))
    monkeypatch.setenv("TM_BOARD2_VECTOR_MODEL", "BAAI/bge-small-zh-v1.5")
    monkeypatch.delenv("TM_BOARD2_VECTOR_HASH", raising=False)
    _assert_no_native_libs()
    vc = VectorClient(python_path=str(py), worker_script=DEFAULT_WORKER_SCRIPT)
    try:
        vecs = vc.embed(["支付接口超时怎么办", "支付渠道响应缓慢", "苹果香蕉水果"], timeout=30.0)
        assert len(vecs) == 3 and len(vecs[0]) == 512 and vc.status()["dim"] == 512
        assert vc.status()["model"] == "BAAI/bge-small-zh-v1.5"
        def dot(a: list[float], b: list[float]) -> float:
            return sum(x * y for x, y in zip(a, b))
        assert dot(vecs[0], vecs[1]) > dot(vecs[0], vecs[2]) + 0.05
    finally:
        proc = vc._proc
        vc.close()
    assert proc is not None and proc.poll() is not None
    _assert_no_native_libs()
