"""Local release gate. No network, staging, commits or pushes. Python 3.12+."""

import argparse
from pathlib import Path
import re
import stat
import subprocess
import sys

ROOT = Path(__file__).resolve().parent

# Deliberately exact: a new file, even under app/, is not automatically public.
GROUPS = {
    "": """.gitattributes .gitignore LICENSE README.md RELEASE.md 交付清单.md
           requirements.lock start-linux.sh start-windows.bat start_board.py verify_release.py""",
    "app/": "__init__.py __main__.py layout.py main.py platform_fs.py",
    "app/api/": "__init__.py",
    "app/db/": "__init__.py mapper.py",
    "app/domain/": "__init__.py checks.py commands.py",
    "app/legacy/": "__init__.py diff.py",
    "app/reminders/": "__init__.py __main__.py editor.py rules.py runner.py smtp.py storage.py",
    "app/reports/": """__init__.py api.py domain.py ledger.py provider.py render.py source.py
                        weekly.html workspace.html workspace.js""",
    "app/static/": "board.html settings.html",
    "app/static/css/": """board.css settings-data.css settings-mail.css settings-preferences.css
                          settings.css theme.css""",
    "app/static/js/": """board.js marked.js preferences.js repository.js settings-data.js
                         settings-mail.js settings-preferences.js settings.js theme.js""",
    "migrations/": "env.py",
    "migrations/versions/": "v001_board.py",
}
FILES = {directory + name for directory, names in GROUPS.items() for name in names.split()}
IGNORE = "\n".join([
    "# Deny by default. Keep exact paths in sync with verify_release.py.",
    "# Never include archives, credentials, databases, exports, local configs or caches.",
    "*",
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
EMAIL = re.compile(r"[\w.+-]+@([a-z0-9-]+(?:\.[a-z0-9-]+)+)", re.I)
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


def local():
    checked = 0
    for name in sorted(FILES):
        path = ROOT
        if name == "LICENSE" and not (ROOT / name).exists() and not (ROOT / name).is_symlink():
            continue  # The actual license comes from the clean remote checkout.
        for part in Path(name).parts:
            path /= part
            info = path.lstat()
            require(not stat.S_ISLNK(info.st_mode) and
                    not getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT,
                    f"{name}：不允许链接或重解析点")
        require(stat.S_ISREG(info.st_mode) and info.st_size <= LIMIT, f"{name}：非普通文件或过大")
        scan(name, path.read_bytes())
        checked += 1
    return f"仅预检了本地清单中的 {checked} 个文件，未核验 Git 历史或清单外文件。"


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
        parents = re.findall(rb"^parent ([0-9a-f]+)$", commit.partition(b"\n\n")[0], re.M)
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
    for name, oid in sorted(blobs.items()):
        require(int(git("cat-file", "-s", oid)) <= LIMIT, f"{name}：文件过大")
        scan(name, git("cat-file", "blob", oid), tree=True)
    target = "暂存区" if staged else f"提交 {head.decode()}"
    return f"{target}：已核验 {len(blobs)} 个文件。仍须人工复核内容和发布范围。"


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
