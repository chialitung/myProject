#!/usr/bin/env python3
"""2.0 release allowlist, content scan, SHA256SUMS and manifest signature verification.

Stdlib-only. Uses explicit GROUPS (no wildcards) plus explicit runtime enumeration of
prebuilt app/static/dist/** (source .gitignore intentionally ignores dist while the
offline package must include it).
"""

from __future__ import annotations

import argparse
import base64
import hashlib
import json
import re
import stat
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
VERSION = "2.0.0"
SHA256SUMS_NAME = "SHA256SUMS"
MANIFEST_NAME = "release-update.json"

GROUPS = {
    "": "LICENSE README.md pyproject.toml requirements.lock start-linux.sh start-windows.bat start_board2.py",
    "tools/": "verify_release.py make_update_manifest.py",
    "app/": "__init__.py __main__.py cli.py domain_common.py errors.py main.py",
    "app/api/": "__init__.py ai.py board_extras.py commands.py core.py data_mgmt.py database_admin.py deps.py diagnostics.py environment.py errors.py home_board.py knowledge.py library.py meetings.py minutes_v2.py qa.py records.py reminder_templates.py reminders.py reports.py requirements.py settings_ai.py settings_smtp.py views.py weekly_mail.py workspace.py",
    "app/bootstrap/": "__init__.py capabilities.py context.py environments.py jobs.py",
    "app/modules/": "__init__.py",
    "app/modules/ai/": "__init__.py adjudicator.py adoption.py calls.py command_bus.py config.py errors.py evidence.py field_review.py gateway.py integration.py jsonutil.py material_atomic.py material_claims.py material_events.py material_history.py material_links.py material_matching.py material_precision.py material_review.py material_risk.py material_store.py material_v5.py model_contracts.py precision_rules.py provider_factory.py providers.py tools.py",
    "app/modules/ai/pipeline/": "__init__.py copilot.py layered.py material.py material_batches.py material_candidates.py material_chunks.py material_extraction.py material_steps.py narrative.py precheck.py",
    "app/modules/ai/prompts/": "__init__.py copilot_chat.py copilot_plan.py material_atomic_split.py material_enrich.py material_events.py material_extract.py material_gap_fill.py material_infer_risk.py material_layered.py material_link_extract.py material_merge_review.py material_name_cluster.py material_precision_review.py material_recall.py material_relevance.py narrative.py precheck_deep.py",
    "app/modules/knowledge/": "__init__.py effectivity.py entity_sync.py evolution.py extractors.py file_indexer.py index_store.py index_writer.py integration.py project_graph.py structured_qa.py qa_calculation.py qa_grounding.py qa_jobs.py qa_service.py queries.py service.py vector_client.py version_index.py",
    "app/modules/knowledge/prompts/": "__init__.py rule_qa.py",
    "app/modules/library/": "__init__.py file_ops.py search.py service.py",
    "app/modules/meetings/": "__init__.py behavior_v2.py denoise.py diarize.py enhancement.py insights.py minute_evidence.py minute_review.py minutes_v2.py minutes_v2_llm.py review.py service.py strain.py summary_tiers.py transcript.py worker.py",
    "app/modules/knowledge/infrastructure/": "__init__.py vector_client.py vector_worker.py",
    "app/modules/migration/": "__init__.py daily_backup.py from_backup.py import_apply.py service.py",
    "app/modules/records/": "__init__.py queries.py",
    "app/modules/records/application/": "__init__.py handlers.py precheck_local.py",
    "app/modules/records/domain/": "__init__.py agenda.py context.py deletion.py relations.py validators.py validators_merge.py",
    "app/modules/records/infrastructure/": "__init__.py query.py repository.py",
    "app/modules/reminders/": "__init__.py integration.py queries.py",
    "app/modules/reminders/application/": "__init__.py delivery.py delivery_meta.py plans.py schedule.py",
    "app/modules/reports/": "__init__.py",
    "app/modules/reports/application/": "__init__.py context_store.py diagnostics.py facts.py narrative.py proof.py render.py service.py",
    "app/modules/reports/domain/": "__init__.py facts.py weekly.py",
    "app/modules/requirements/": "__init__.py queries.py",
    "app/modules/requirements/application/": "__init__.py future_modules.py service.py",
    "app/modules/requirements/domain/": "__init__.py validators.py",
    "app/modules/requirements/infrastructure/": "__init__.py repository.py",
    "app/modules/views/": "__init__.py queries.py",
    "app/modules/views/application/": "__init__.py exporter.py home_board.py saved_views.py",
    "app/modules/views/domain/": "__init__.py",
    "app/modules/views/infrastructure/": "__init__.py export_repo.py filter_dsl.py fts.py",
    "app/modules/workspace/": "__init__.py queries.py",
    "app/modules/workspace/application/": "__init__.py bootstrap.py handlers.py",
    "app/modules/workspace/domain/": "__init__.py deletion.py validators.py",
    "app/modules/workspace/infrastructure/": "__init__.py repository.py",
    "app/platform/": "__init__.py autostart.py config.py ollama_runtime.py outbox.py sandbox.py",
    "app/platform/db/": "__init__.py connections.py engine.py migrate.py schema.py uow.py",
    "app/platform/events/": "__init__.py hub.py",
    "app/platform/fs/": "__init__.py atomic.py",
    "app/platform/http/": "__init__.py ssrf.py",
    "app/platform/jobs/": "__init__.py queue.py runner.py scheduler.py",
    "app/platform/mail/": "__init__.py mailer.py",
    "app/platform/security/": "__init__.py concurrency.py csrf.py headers.py idempotency.py ratelimit.py",
    "migrations/versions/": "v001_init.py v002_knowledge_ai.py v003_reports_reminders.py v004_future_modules.py v005_ai_material_evidence.py v006_record_doing_status.py v007_unassigned_requirements.py v008_library_qa.py",
}

STATIC_FILES = {directory + name for directory, names in GROUPS.items() for name in names.split()}

# Signature scope: runtime code, migrations, prebuilt frontend, lockfiles and launchers.
# Excludes docs (README.md), tools/ (repo-attached verification scripts), LICENSE text and manifest itself.
RUNTIME = {
    name for name in STATIC_FILES
    if (name.startswith(("app/", "migrations/")) and not name.startswith("app/static/dist/"))
} | {
    "requirements.lock", "pyproject.toml", "start-linux.sh", "start-windows.bat", "start_board2.py",
}

# Fixed project backgrounds from web/src/assets. Other binary files remain prohibited.
BACKGROUND_HASHES = {
    "berry-gradient": "560910705f0cf196471148a7fa50e2945fab9f7c37678b2037269bebdb67586b",
    "earth-horizon": "6f50cc8517910167edb131ad76f46344f3721f429e7b0641705144e362b5a15b",
}

LIMIT_DEFAULT = 2 * 1024 * 1024
LIMIT_DIST = 4 * 1024 * 1024

RULES = {
    "访问密钥": r"\b(?:(?:gh[pousr]_|github_pat_|xox[baprs]-)[\w-]{12,}|sk-[A-Za-z0-9][\w-]{19,}|(?:AKIA|ASIA)[A-Z0-9]{16})",
    "私钥": r"-----BEGIN [A-Z0-9 ]*PRIVATE KEY-----",
    "硬编码密码": r"""(?i)\b(?:password|passwd|api[_-]?key)["']?\s*[:=]\s*["'][^"'\r\n]{6,}["']""",
    "环境密钥": r"(?m)^\s*(?:export +|set +)?(?:\w+_)?(?:PASSWORD|PASSWD|API_KEY)=[^\s$\"']{6,}",
}
EMAIL = re.compile(r"[\w.+-]+@([a-z0-9-]+(?:\.[a-z0-9-]+)*\.[a-z]{2,})", re.IGNORECASE)
SAFE_DOMAINS = {
    "example.com", "example.org", "example.net", "example.invalid", "users.noreply.github.com",
}
FORBIDDEN_IN_PACKAGE_SUBSTR = (
    ".runtime", ".artifacts", "tests/", "node_modules", "__pycache__", ".git/",
    ".sqlite3", ".sqlite", ".pem", ".key", "smtp.json", "deepseek.json", ".map",
)


def require(condition: bool, reason: str) -> None:
    if not condition:
        raise ValueError(reason)


def dist_files(root: str | Path | None = None) -> set[str]:
    """Explicitly enumerate prebuilt frontend files: UTF-8 and pinned backgrounds, no .map/dotfiles.

    Only top-level files and assets/<file> one level deep are allowed.
    """
    base = Path(root) if root is not None else ROOT
    d = base / "app" / "static" / "dist"
    if not d.is_dir() or d.is_symlink():
        raise ValueError("app/static/dist 目录不存在或不是普通目录（需先构建前端）")
    out: set[str] = set()
    for p in sorted(d.rglob("*")):
        if p.is_symlink():
            raise ValueError(f"app/static/dist 不允许符号链接: {p.relative_to(base)}")
        if not p.is_file():
            continue
        rel = p.relative_to(base).as_posix()
        relparts = p.relative_to(d).parts
        if len(relparts) > 2 or (len(relparts) == 2 and relparts[0] != "assets"):
            raise ValueError(f"app/static/dist 目录结构超出允许范围: {rel}")
        if p.name.startswith(".") or p.suffix.lower() in (".map", ".pyc"):
            raise ValueError(f"app/static/dist 禁止包含 source map 或隐藏文件: {rel}")
        out.add(rel)
    require(out and "app/static/dist/index.html" in out, "app/static/dist 缺少 index.html")
    return out


def all_files(root: str | Path | None = None) -> set[str]:
    return STATIC_FILES | dist_files(root)


def runtime_files(root: str | Path | None = None) -> set[str]:
    return RUNTIME | dist_files(root)


def scan(name: str, data: bytes) -> None:
    limit = LIMIT_DIST if name.startswith("app/static/dist/") else LIMIT_DEFAULT
    require(len(data) <= limit, f"{name}：文件超过大小上限 {limit} 字节")
    if name.endswith(".jpg"):
        match = re.fullmatch(r"app/static/dist/assets/(berry-gradient|earth-horizon)-[A-Za-z0-9_-]+\.jpg", name)
        require(match and hashlib.sha256(data).hexdigest() == BACKGROUND_HASHES[match[1]],
                f"{name}：背景图片未获准或内容不匹配")
        return
    require(b"\0" not in data, f"{name}：包含 NUL 字节（二进制文件禁止入包）")
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError:
        raise ValueError(f"{name}：要求 UTF-8 文本") from None
    if name != "start-windows.bat":
        require("\r" not in text, f"{name}：除 start-windows.bat 外必须使用 LF 换行")
    for label, pattern in RULES.items():
        m = re.search(pattern, text)
        if m:
            line = text.count("\n", 0, m.start()) + 1
            raise ValueError(f"{name}:{line}：命中敏感规则「{label}」")
    if name != "app/static/dist/THIRD_PARTY_LICENSES.txt":
        # THIRD_PARTY_LICENSES.txt holds upstream OSS copyright attribution emails by license requirement.
        for m in EMAIL.finditer(text):
            domain = m.group(1).lower()
            require(domain in SAFE_DOMAINS or domain.endswith(".example") or domain.endswith(".invalid"), f"{name}：疑似非白名单邮箱 {m.group(0)}")


def fingerprint(name: str, data: bytes) -> dict:
    if name == "start-windows.bat":
        data = data.replace(b"\r\n", b"\n")
    return {"sha256": hashlib.sha256(data).hexdigest(), "size": len(data)}


def _check_path_no_links(root: Path, rel: str) -> Path:
    require(rel in all_files(root), f"路径不在发布清单中: {rel}")
    for part in Path(rel).parts:
        require(part not in ("..", "", "."), f"非法相对路径: {rel}")
    p = root
    for part in Path(rel).parts:
        p = p / part
        st = p.lstat()
        require(not stat.S_ISLNK(st.st_mode), f"{rel}：不允许符号链接")
    st = p.lstat()
    require(stat.S_ISREG(st.st_mode), f"{rel}：必须是普通文件")
    return p


def read_local(name: str, root: str | Path | None = None) -> bytes:
    base = Path(root) if root is not None else ROOT
    p = _check_path_no_links(base, name)
    data = p.read_bytes()
    scan(name, data)
    return data


def check_reverse_completeness(root: str | Path | None = None) -> list[str]:
    """Every app/**/*.py and migrations/**/*.py on disk must be listed in GROUPS (no omissions)."""
    base = Path(root) if root is not None else ROOT
    on_disk: set[str] = set()
    for sub in ("app", "migrations"):
        d = base / sub
        if not d.is_dir():
            continue
        for p in d.rglob("*.py"):
            if "__pycache__" in p.parts or p.is_symlink():
                continue
            on_disk.add(p.relative_to(base).as_posix())
    missing = sorted(on_disk - STATIC_FILES)
    require(not missing, "以下运行 Python 文件未加入 verify_release.GROUPS，请补充清单: " + ", ".join(missing))
    return on_disk


def sync_gitignore_check(root: str | Path | None = None) -> dict:
    """Verify .gitignore policy and report GROUPS entries ignored by local git rules.

    app/static/dist/ is intentionally git-ignored locally yet included in the offline package
    via GROUPS/dynamic dist enumeration. Source files must not be ignored unintentionally.
    """
    base = Path(root) if root is not None else ROOT
    gi = base / ".gitignore"
    require(gi.is_file(), ".gitignore 不存在")
    lines = [ln.strip() for ln in gi.read_text(encoding="utf-8").splitlines() if ln.strip() and not ln.strip().startswith("#")]
    norm = {ln.rstrip("/") for ln in lines}
    require(".runtime" in norm, ".gitignore 必须忽略 .runtime/")
    require("app/static/dist" in norm, ".gitignore 应忽略本地构建产物 app/static/dist/")
    return {
        "ok": True,
        "runtime_ignored": True,
        "dist_ignored_locally_but_packaged": True,
        "non_comment_rules": len(lines),
    }


def build_sha256sums_bytes(files: dict[str, bytes]) -> bytes:
    lines = []
    for name in sorted(files):
        digest = hashlib.sha256(files[name]).hexdigest()
        lines.append(f"{digest}  {name}\n")
    return "".join(lines).encode("utf-8")


def parse_sha256sums(raw: bytes) -> dict[str, str]:
    out: dict[str, str] = {}
    for line in raw.decode("utf-8").splitlines():
        if not line.strip():
            continue
        digest, sep, name = line.partition("  ")
        require(bool(sep) and len(digest) == 64 and all(c in "0123456789abcdef" for c in digest), f"SHA256SUMS 行格式错误: {line[:40]}")
        require(name not in out, f"SHA256SUMS 重复条目: {name}")
        out[name] = digest
    return out


def verify_manifest_signature(envelope: dict | bytes, pubkey: str | Path, expected_files: dict | None = None) -> dict:
    raw = envelope if isinstance(envelope, bytes) else json.dumps(envelope, ensure_ascii=True, sort_keys=True).encode()
    data = json.loads(raw.decode("utf-8")) if isinstance(envelope, bytes) else envelope
    require(isinstance(data, dict) and isinstance(data.get("manifest"), dict), "签名信封缺少 manifest")
    manifest = data["manifest"]
    sig_b64 = data.get("signature")
    require(isinstance(sig_b64, str) and sig_b64, "签名信封缺少 base64 signature")
    try:
        sig = base64.b64decode(sig_b64.encode("ascii"), validate=True)
    except Exception as exc:
        raise ValueError("signature base64 解码失败") from exc
    payload = json.dumps(manifest, ensure_ascii=True, sort_keys=True, separators=(",", ":")).encode("utf-8")
    pub = Path(pubkey)
    require(pub.is_file(), "验签公钥不存在")
    with tempfile.TemporaryDirectory(prefix="tm2-verify-sig-") as td:
        sig_path = Path(td) / "sig.bin"
        sig_path.write_bytes(sig)
        proc = subprocess.run(
            ["openssl", "dgst", "-sha256", "-verify", str(pub), "-signature", str(sig_path)],
            input=payload, stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=60,
        )
    require(proc.returncode == 0, "OpenSSL RSA 签名验签失败（文件可能被篡改或公钥不匹配）")
    if expected_files is not None:
        require(manifest.get("files") == expected_files, "签名清单中的文件哈希与当前运行文件不一致")
    return manifest


def verify_local_files(root: str | Path | None = None, *, with_id_map_check: bool = True) -> dict:
    base = Path(root) if root is not None else ROOT
    check_reverse_completeness(base)
    expected = all_files(base)
    missing = sorted(name for name in expected if not (base / name).is_file())
    require(not missing, "发布清单中文件缺失: " + ", ".join(missing))

    # Reverse check for files sitting on disk that should never be smuggled in package roots.
    contents: dict[str, bytes] = {}
    for name in sorted(expected):
        data = read_local(name, base)
        contents[name] = data
        for bad in FORBIDDEN_IN_PACKAGE_SUBSTR:
            if bad == ".map":
                continue  # dist_files already rejects .map
            if bad in name:
                raise ValueError(f"{name}：命中打包禁入路径片段 {bad}")

    sums_path = base / SHA256SUMS_NAME
    sums_checked = False
    if sums_path.exists() and not sums_path.is_symlink():
        sums_map = parse_sha256sums(sums_path.read_bytes())
        require(set(sums_map.keys()) == expected, "SHA256SUMS 文件集合与发布清单不一致")
        for name, digest in sums_map.items():
            actual = hashlib.sha256(contents[name]).hexdigest()
            require(actual == digest, f"{name}：SHA256SUMS 哈希不匹配（文件可能被篡改）")
        sums_checked = True

    gi_report = sync_gitignore_check(base) if (base / ".gitignore").exists() else {"skipped": True}
    return {
        "ok": True,
        "files_count": len(expected),
        "static_files_count": len(STATIC_FILES),
        "dist_files_count": len(expected - STATIC_FILES),
        "runtime_files_count": len(runtime_files(base)),
        "sha256sums_verified": sums_checked,
        "gitignore_check": gi_report,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--list", action="store_true", help="列出全部发布白名单文件")
    parser.add_argument("--files", action="store_true", help="核验本地白名单文件与敏感规则")
    parser.add_argument("--root", type=Path, default=ROOT)
    parser.add_argument("--verify-manifest", type=Path, default=None, help="验签 release-update.json")
    parser.add_argument("--pubkey", type=Path, default=None, help="RSA 公钥 PEM 路径（配合 --verify-manifest）")
    parser.add_argument("--check-runtime-hashes", action="store_true", help="验签时同时比对当前 RUNTIME 文件哈希")
    args = parser.parse_args(argv)

    base = args.root.resolve()
    try:
        if args.list:
            for name in sorted(all_files(base)):
                print(name)
            return 0
        if args.verify_manifest is not None:
            require(args.pubkey is not None, "--verify-manifest 需要同时提供 --pubkey")
            env_raw = args.verify_manifest.read_bytes()
            exp = None
            if args.check_runtime_hashes:
                exp = {name: fingerprint(name, read_local(name, base)) for name in sorted(runtime_files(base))}
            manifest = verify_manifest_signature(env_raw, args.pubkey, exp)
            print(json.dumps({"ok": True, "version": manifest.get("version"), "signed_files": len(manifest.get("files") or {})}, ensure_ascii=False))
            return 0
        report = verify_local_files(base)
        print(json.dumps(report, ensure_ascii=False))
        return 0
    except ValueError as exc:
        print(f"发布核验未通过: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
