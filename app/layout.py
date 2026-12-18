"""Private inputs and outputs are separate from the distributable service tree."""

import stat
from pathlib import Path

from app.platform_fs import is_reparse

ROOT = Path(__file__).resolve().parents[1]
JSON_NAME = "项目进展.json"
GUIDE = "周报制作指引.md"


def local_directory(path):
    """Reject archive directories redirected through symlinks or Windows junctions."""
    try:
        info = path.lstat()
        return stat.S_ISDIR(info.st_mode) and not is_reparse(info) and path.resolve(strict=True) == path
    except (OSError, RuntimeError):
        return False


def regular_file(path):
    try:
        info = path.lstat()
        return stat.S_ISREG(info.st_mode) and not is_reparse(info)
    except OSError:
        return False


def project_directory():
    """Bind to the archive, or to the old parent layout only if no archive exists."""
    archive = ROOT / ".archive"
    try:
        archive.lstat()
    except FileNotFoundError:
        source = docs = ROOT.parent
    except OSError:
        return None
    else:
        if not local_directory(archive):
            return None
        source, docs = archive / "legacy-html", archive / "doc"
    if not local_directory(source) or not regular_file(source / JSON_NAME) or not local_directory(docs):
        return None
    try:
        guides = [p for p in docs.iterdir() if p.name == GUIDE or p.name.endswith("_" + GUIDE)]
    except OSError:
        return None
    return source if len(guides) == 1 and regular_file(guides[0]) else None


def report_directory(source):
    """Never write reports into the new root or the originals. No startup filesystem changes."""
    # SQLite reports can use the dedicated output even without legacy inputs.
    archive = ROOT / ".archive"
    if source is None or source == archive / "legacy-html":
        target = archive / "reports"
        return target if local_directory(archive) and local_directory(target) else None
    return source
