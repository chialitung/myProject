from __future__ import annotations

import json
import os
import runpy
import shutil
import subprocess
import tempfile
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
VENV_PY = Path("/home/chialitung/.local/share/tm-board2-dev/venv/bin/python")
GATE = runpy.run_path(str(ROOT / "tools" / "verify_release.py"))


def test_groups_completeness_and_local_files():
    report = GATE["verify_local_files"](ROOT)
    assert report["ok"] is True
    assert report["static_files_count"] == len(GATE["STATIC_FILES"])
    assert report["dist_files_count"] >= 3
    files = GATE["all_files"](ROOT)
    assert "app/modules/migration/from_backup.py" in files
    assert "app/api/data_mgmt.py" in files
    assert "start-linux.sh" in files and "start-windows.bat" in files and "LICENSE" in files
    assert "start_board2.py" in files
    for name in ("app/main.py", "migrations/versions/v001_init.py", "app/static/dist/index.html"):
        data = GATE["read_local"](name, ROOT)
        fp = GATE["fingerprint"](name, data)
        assert len(fp["sha256"]) == 64 and fp["size"] == len(data)

    # Reverse check: fake root with an unlisted app/**/*.py must fail loudly.
    base = Path(tempfile.mkdtemp(dir=str(ROOT / ".runtime" / "tmp"), prefix="fake-rel-")).resolve()
    try:
        (base / "app").mkdir()
        (base / "migrations").mkdir()
        (base / "app" / "listed.py").write_text("x = 1\n")
        (base / "app" / "unlisted_new.py").write_text("x = 2\n")

        orig_static = set(GATE["STATIC_FILES"])
        # Monkeypatch via function globals namespace used by check_reverse_completeness.
        globals_dict = GATE["check_reverse_completeness"].__globals__
        saved = globals_dict["STATIC_FILES"]
        try:
            globals_dict["STATIC_FILES"] = orig_static | {"app/listed.py"}
            with pytest.raises(ValueError, match="unlisted_new.py"):
                GATE["check_reverse_completeness"](base)
            globals_dict["STATIC_FILES"] = orig_static | {"app/listed.py", "app/unlisted_new.py"}
            assert GATE["check_reverse_completeness"](base) == {"app/listed.py", "app/unlisted_new.py"}
        finally:
            globals_dict["STATIC_FILES"] = saved
    finally:
        shutil.rmtree(base, ignore_errors=True)


def test_release_pinned_backgrounds():
    for stem in GATE["BACKGROUND_HASHES"]:
        data = (ROOT / "web/src/assets" / f"{stem}.jpg").read_bytes()
        name = f"app/static/dist/assets/{stem}-test123.jpg"
        GATE["scan"](name, data)
        with pytest.raises(ValueError, match="背景图片"):
            GATE["scan"](name, data + b"modified")
        with pytest.raises(ValueError, match="背景图片"):
            GATE["scan"]("app/static/dist/assets/unknown-test123.jpg", data)


def test_sensitive_regex_and_text_rules():
    scan = GATE["scan"]
    with pytest.raises(ValueError, match="私钥"):
        scan("a.py", b"-----BEGIN RSA PRIVATE KEY-----\n")
    with pytest.raises(ValueError, match="访问密钥"):
        scan("a.py", b'KEY = "sk-liveFAKEKEY1234567890ABCD"\n')
    with pytest.raises(ValueError, match="访问密钥"):
        scan("a.py", b"ghp_abcdefghijklmnopqrstuvwxyz123456\n")
    with pytest.raises(ValueError, match="硬编码密码"):
        scan("a.py", b'password = "superSecretPass123"\n')
    with pytest.raises(ValueError, match="二进制|NUL"):
        scan("a.py", b"hello\x00world")
    with pytest.raises(ValueError, match="LF"):
        scan("a.py", b"x = 1\r\n")
    scan("start-windows.bat", b"@echo off\r\nset X=1\r\n")
    with pytest.raises(ValueError, match="邮箱"):
        scan("a.py", b"contact: someone@realdomain.org\n")


def test_start_scripts_static_and_log_rotation(tmp_path):
    sh_bytes = (ROOT / "start-linux.sh").read_bytes()
    assert b"\r" not in sh_bytes
    assert (ROOT / "start-linux.sh").stat().st_mode & 0o100, "start-linux.sh 需可执行位"
    bash_check = subprocess.run(["bash", "-n", str(ROOT / "start-linux.sh")], capture_output=True, text=True)
    assert bash_check.returncode == 0, bash_check.stderr
    sh_text = sh_bytes.decode("utf-8")
    assert "TM_BOARD2_ROOT" in sh_text and "18765" in sh_text and "DEEPSEEK_API_KEY" in sh_text

    bat_bytes = (ROOT / "start-windows.bat").read_bytes()
    assert b"\r\n" in bat_bytes and b"\n" not in bat_bytes.replace(b"\r\n", b"")
    bat_lines = bat_bytes.decode("utf-8").split("\r\n")
    for line in bat_lines:
        assert line.count('"') % 2 == 0, f"引号未闭合: {line}"
    bat_text = bat_bytes.decode("utf-8")
    assert "TM_BOARD2_ROOT" in bat_text and "TM_BOARD2_PORT" in bat_text and "start_board2.py" in bat_text
    assert "#!/bin" not in bat_text

    # README explicitly states Windows 11 unverified.
    readme = (ROOT / "README.md").read_text(encoding="utf-8")
    assert "Windows 11 真机未验证" in readme

    import start_board2

    args = start_board2.build_parser().parse_args([
        "--db", str(tmp_path / "db" / "board.sqlite3"),
        "--log-file", str(tmp_path / "logs" / "service.log"),
        "--log-max-bytes", "64", "--log-backups", "3",
    ])
    sup = start_board2.Supervisor(args)
    args.log_file.parent.mkdir(parents=True)
    args.log_file.write_bytes(b"A" * 100)
    h = sup._open_log()
    h.close()
    args.log_file.write_bytes(b"B" * 100)
    h2 = sup._open_log()
    h2.close()
    assert args.log_file.with_name("service.log.1").exists()
    assert args.log_file.with_name("service.log.2").exists()


def test_rsa_manifest_sign_and_tamper_rejection(tmp_path):
    cache_base = Path.home() / ".cache"
    keydir = Path(tempfile.mkdtemp(prefix="tm2-rsa-test-", dir=str(cache_base))).resolve()
    try:
        priv = keydir / "v2-test-key.pem"
        pub = keydir / "v2-test-pub.pem"
        subprocess.run(
            ["openssl", "genpkey", "-algorithm", "RSA", "-pkeyopt", "rsa_keygen_bits:2048", "-out", str(priv)],
            check=True, capture_output=True, timeout=60,
        )
        os.chmod(priv, 0o600)
        subprocess.run(
            ["openssl", "pkey", "-in", str(priv), "-pubout", "-out", str(pub)],
            check=True, capture_output=True, timeout=60,
        )

        # Load tools modules with runpy and patch ROOT to a temp out path.
        maker_ns = runpy.run_path(str(ROOT / "tools" / "make_update_manifest.py"))
        maker_globals = maker_ns["build_and_sign"].__globals__
        out_file = tmp_path / "release-update.json"
        saved_root = maker_globals["ROOT"]
        # build_and_sign uses explicit project_root param; pass ROOT as project_root and out outside ROOT.
        maker_globals["ROOT"] = saved_root
        target = maker_ns["build_and_sign"]("2.0.0", priv, ROOT, out_file, pub)
        assert target.is_file()
        env = json.loads(target.read_text(encoding="utf-8"))
        files_fp = {k: v for k, v in env["manifest"]["files"].items()}
        GATE["verify_manifest_signature"](target.read_bytes(), pub, files_fp)

        # Tamper manifest content by 1 byte-equivalent value -> verification must fail.
        tampered = json.loads(target.read_text(encoding="utf-8"))
        first_key = next(iter(tampered["manifest"]["files"]))
        tampered["manifest"]["files"][first_key]["size"] += 1
        with pytest.raises(ValueError):
            GATE["verify_manifest_signature"](tampered, pub, None)

        # Expected files mismatch -> fail.
        bad_expected = dict(files_fp)
        bad_expected[first_key] = {**files_fp[first_key], "size": files_fp[first_key]["size"] + 1}
        with pytest.raises(ValueError):
            GATE["verify_manifest_signature"](env, pub, bad_expected)

        # Key permission / project-internal path policy.
        validate_key = maker_ns["validate_key"]
        with pytest.raises(ValueError):
            validate_key(priv, keydir)  # key inside project_root must be rejected
        os.chmod(priv, 0o644)
        with pytest.raises(ValueError):
            validate_key(priv, ROOT)
        os.chmod(priv, 0o600)
        with pytest.raises(ValueError):
            validate_key(Path("relative-key.pem"), ROOT)  # relative key path rejected
    finally:
        shutil.rmtree(keydir, ignore_errors=True)
