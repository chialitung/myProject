"""Local release gate. No network, staging, commits or pushes. Python 3.12+."""

import argparse
import hashlib
import json
import re
import runpy
import stat
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent

# Deliberately exact: a new file, even under app/, is not automatically public.
GROUPS = {
    "": """.gitattributes .gitignore LICENSE README.md RELEASE.md 交付清单.md
           requirements.lock requirements-vector.lock start-linux.sh start-windows.bat start_board.py update_core.py
           release-update.json make_update_manifest.py verify_release.py""",
    "app/": "__init__.py __main__.py ai_api.py ai_sources.py ai_analysis.py ai_material.py ai_material_fields.py ai_retrieval.py ai_save.py background.py db_catalog.py db_health.py db_inspector.py deepseek_api.py deepseek_config.py deepseek_usage.py diagnostics.py environments.py http_policy.py knowledge_api.py knowledge_assets.py knowledge_chunking.py knowledge_index.py knowledge_models.py knowledge_retrieval.py knowledge_vector.py layout.py main.py platform_fs.py record_check.py record_check_api.py stakeholders.py update_api.py vector_client.py vector_worker.py",
    "app/api/": "__init__.py",
    "app/db/": "__init__.py daily.py mapper.py",
    "app/domain/": "__init__.py checks.py commands.py requirement_export.py requirements.py",
    "app/legacy/": "__init__.py diff.py",
    "app/reminders/": "__init__.py __main__.py editor.py plans.py plan_runner.py rules.py runner.py smtp.py storage.py",
    "app/reports/": """__init__.py analysis.py api.py context.py domain.py ledger.py mail.py provider.py render.py slot_recovery.py source.py
                        weekly.html workspace.html workspace.js""",
    "app/static/": "board.html requirements.html settings.html",
    "app/static/css/": """analysis.css board.css record-check.css requirements.css reports.css rich-text.css settings-data.css settings-database.css settings-deepseek.css settings-mail.css settings-plans.css settings-preferences.css
                          settings-update.css settings.css theme.css ui.css""",
    "app/static/js/": """analysis.js board.js marked.js overlay.js preferences.js quick_create.js record_check.js repository.js requirements.js rich-text.js tiptap.js settings-data.js
                         settings-database.js settings-deepseek.js settings-mail.js settings-stakeholders.js settings-plans.js settings-preferences.js settings-report-context.js settings-update.js settings.js theme.js""",
    "migrations/": "env.py",
    "migrations/versions/": "v001_board.py v002_requirements.py",
}
FILES = {directory + name for directory, names in GROUPS.items() for name in names.split()}
MANIFEST = "release-update.json"
RUNTIME = {name for name in FILES if name.startswith(("app/", "migrations/"))} | {
    "requirements.lock", "requirements-vector.lock", "start-linux.sh", "start-windows.bat",
    "start_board.py", "update_core.py",
}
IGNORE = "\n".join([
    "# Deny by default. Keep exact paths in sync with verify_release.py.",
    "# Never include archives, credentials, databases, exports, local configs or caches.",
    "*",
    "/.tm-board-update/",
    *("!/" + directory for directory in GROUPS if directory),
    *("!/" + name for name in sorted(FILES)),
    "",
])
ATTRIBUTES = "* text=auto eol=lf\n*.sh text eol=lf\n*.bat text eol=crlf\n"
LIMIT = 2 * 1024 * 1024
RULES = {
    "访问密钥": r"\b(?:(?:gh[pousr]_|github_pat_|sk-|xox[baprs]-)[\w-]{12,}|(?:AKIA|ASIA)[A-Z0-9]{16})",
    "私钥": r"-----BEGIN [A-Z0-9 ]*PRIVATE KEY-----",
    "硬编码凭据": r"""(?i)\b(?:\w*_)?(?:password|passwd|token|secret|api[_-]?key)["']?\s*[:=]\s*["'][^"'\r\n]+["']""",
    "环境密钥": r"(?m)^\s*(?:export +|set +)?(?:\w+_)?(?:PASSWORD|PASSWD|TOKEN|SECRET|API_KEY)=[^\s$]+",
    "认证信息": r"(?i)(?:\bbearer +[\w.~-]{10,}|\b[a-z][\w+.-]*://[^\s/]+:[^\s/]+@)",
    "个人目录": r"(?i)(?:/(?:home|media|Users|mnt)/[^/\s]+/|[A-Z]:[\\/]+Users[\\/]+[^\\/\s]+[\\/])",
    "内网地址": r"(?<![\w.])(?:10\.\d{1,3}|192\.168|172\.(?:1[6-9]|2\d|3[01]))\.\d{1,3}\.\d{1,3}\b",
    "业务名称": r"""[\u4e00-\u9fff]{2,12}管理系统["'_\s]""",
    "疑似手机号": r"(?<![\w])1[3-9][0-9]{9}(?![\w])",
}
EMAIL = re.compile(r"[\w.+-]+@([a-z0-9-]+(?:\.[a-z0-9-]+)+)", re.IGNORECASE)
SAFE_DOMAINS = {"example.com", "example.org", "example.net", "example.invalid", "users.noreply.github.com"}


def require(condition, reason):
    if not condition:
        raise ValueError(reason)


def scan(name, data, tree=False):
    require(len(data) <= LIMIT and b"\0" not in data, f"{name}：文件过大或为二进制")
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError:
        raise ValueError(f"{name}：要求 UTF-8 文本") from None
    if tree:
        require("\r" not in text, f"{name}：Git 对象内必须用 LF")
    for label, pattern in RULES.items():
        match = re.search(pattern, text)
        if match:
            raise ValueError(f"{name}:{text.count(chr(10), 0, match.start()) + 1}：{label}")
    for match in EMAIL.finditer(text):
        require(match[1].lower() in SAFE_DOMAINS, f"{name}：疑似真实邮箱")
    expected = {".gitignore": IGNORE, ".gitattributes": ATTRIBUTES}.get(name)
    if expected is not None:
        require(text.replace("\r\n", "\n") == expected, f"{name}：与发布策略不一致")


def read_local(name):
    require(name in FILES, "路径不在发布清单中")
    path = ROOT
    for part in Path(name).parts:
        path /= part
        info = path.lstat()
        require(not stat.S_ISLNK(info.st_mode) and
                not getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT,
                f"{name}：不允许链接或重解析点")
    require(stat.S_ISREG(info.st_mode) and info.st_nlink == 1 and info.st_size <= LIMIT,
            f"{name}：非普通文件、硬链接或过大")
    data = path.read_bytes()
    scan(name, data)
    return data


def fingerprint(name, data):
    # Git stores LF even when *.bat is checked out as CRLF.
    if name == "start-windows.bat":
        data = data.replace(b"\r\n", b"\n")
    require(b"\r" not in data, f"{name}：除 Windows 入口外，运行文件必须使用 LF")
    return {"sha256": hashlib.sha256(data).hexdigest(), "size": len(data)}


def verify_signed(raw, fingerprints):
    require(fingerprints.keys() == RUNTIME, "运行清单不完整")
    require(fingerprint("update_core.py", read_local("update_core.py")) == fingerprints["update_core.py"],
            "请使用与候选版本一致、已审阅的本地验签程序")
    # Use the exact same signature and path policy as an installed copy. No app imports or network.
    core = runpy.run_path(str(ROOT / "update_core.py"))
    try:
        manifest = core["verify_manifest"](raw)
    except core["UpdateError"]:
        raise ValueError("签名清单无效，请核对版本号、签名密钥和运行路径") from None
    require(manifest["files"] == fingerprints, "签名清单与实际运行文件不同，请审阅后重新签名")
    return manifest["version"]


def local():
    checked = 0
    fingerprints = {}
    for name in sorted(FILES):
        if name == "LICENSE" and not (ROOT / name).exists() and not (ROOT / name).is_symlink():
            continue  # The actual license comes from the clean remote checkout.
        data = read_local(name)
        if name in RUNTIME:
            fingerprints[name] = fingerprint(name, data)
        elif name == MANIFEST:
            raw = data
        checked += 1
    version = verify_signed(raw, fingerprints)
    return f"仅预检了本地清单中的 {checked} 个文件，签名版本 {version}。未核验 Git 历史或清单外文件。"


def git(*args):
    return subprocess.check_output(
        ["git", "--no-replace-objects", *args], cwd=ROOT, stderr=subprocess.DEVNULL
    )


def check_tree(staged):
    require(not git("rev-parse", "--show-prefix").strip(), "请在独立发布仓库根目录核验")
    base = git("rev-parse", "--verify", "refs/remotes/origin/main^{commit}").strip()
    head = git("rev-parse", "--verify", "HEAD^{commit}").strip()
    if staged:
        require(head == base, "暂存前的 HEAD 必须等于最新 origin/main")
        listing = git("ls-files", "--stage", "-z")
    else:
        commit = git("cat-file", "commit", head)
        parents = re.findall(rb"^parent ([0-9a-f]+)$", commit.partition(b"\n\n")[0], re.MULTILINE)
        require(parents == [base], "仅允许以 origin/main 为唯一父提交的新提交")
        scan("提交署名与说明", commit)
        listing = git("ls-tree", "-rz", head)

    blobs = {}
    for row in listing.split(b"\0"):
        if not row:
            continue
        meta, name = row.split(b"\t", 1)
        name = name.decode("utf-8")
        require(name in FILES and name not in blobs, "含清单外或冲突文件，请在本机复查差异")
        if staged:
            mode, oid, stage = meta.split()
            require(stage == b"0", f"{name}：冲突未解决")
        else:
            mode, kind, oid = meta.split()
            require(kind == b"blob", f"{name}：不是普通文件")
        expected = b"100755" if name == "start-linux.sh" else b"100644"
        require(mode == expected, f"{name}：权限不符或为链接，仅 Linux 入口应可执行")
        blobs[name] = oid
    require(blobs.keys() == FILES, "缺少：" + ", ".join(sorted(FILES - blobs.keys())))
    require(blobs["LICENSE"] == git("rev-parse", base.decode() + ":LICENSE").strip(),
            "必须完整保留 origin/main 的 LICENSE")
    fingerprints = {}
    for name, oid in sorted(blobs.items()):
        require(int(git("cat-file", "-s", oid)) <= LIMIT, f"{name}：文件过大")
        data = git("cat-file", "blob", oid)
        scan(name, data, tree=True)
        if name in RUNTIME:
            fingerprints[name] = fingerprint(name, data)
        elif name == MANIFEST:
            raw = data
    version = verify_signed(raw, fingerprints)
    if git("ls-tree", "-z", base, "--", MANIFEST):
        prior = base.decode() + ":" + MANIFEST
        require(int(git("cat-file", "-s", prior)) <= LIMIT, "原有版本清单异常")
        previous = git("cat-file", "blob", prior)
        if previous != raw:
            try:
                old = json.loads(previous)["manifest"]["version"]
                require(isinstance(old, str) and re.fullmatch(r"[0-9]{1,6}(?:[.][0-9]{1,6}){2}", old),
                        "原有版本号异常")
            except (TypeError, KeyError, RecursionError, json.JSONDecodeError):
                raise ValueError("无法核对原有版本清单") from None
            require(tuple(map(int, version.split("."))) > tuple(map(int, old.split("."))),
                    "签名清单变化时必须提高版本号")
    target = "暂存区" if staged else f"提交 {head.decode()}"
    return f"{target}：已核验 {len(blobs)} 个文件，签名版本 {version}。仍须人工复核内容和发布范围。"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    choices = parser.add_mutually_exclusive_group(required=True)
    for arg, help_text in (("list", "打印冻结清单"), ("files", "仅预检本地文件"),
                           ("staged", "核验 Git 暂存区"), ("head", "核验将发布的提交")):
        choices.add_argument("--" + arg, action="store_true", help=help_text)
    args = parser.parse_args()
    if args.list:
        print("\n".join(sorted(FILES)))
        return
    try:
        print(local() if args.files else check_tree(args.staged))
    except (OSError, subprocess.CalledProcessError):
        sys.exit("未通过：核对本地文件和文件权限，Git 检查还需独立仓库及完整的 origin/main。")
    except ValueError as error:
        sys.exit(f"未通过：{error}")


if __name__ == "__main__":
    main()
