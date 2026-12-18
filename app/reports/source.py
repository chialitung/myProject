"""Fixed local project source for report-only snapshots. No file upload or board mutation."""

import os
import stat

from app import layout
from app.domain.checks import MAX_BYTES, BoardError, decode, digest
from app.legacy import normalize
from app.platform_fs import WINDOWS, is_reparse

from .ledger import fail

NAME = layout.JSON_NAME
project_directory = layout.project_directory


class ProjectSource:
    def __init__(self, directory):
        self.dir = directory
        self.report_dir = layout.report_directory(directory)
        archive = layout.ROOT / ".archive"
        self.archived = directory == archive / "legacy-html" or self.report_dir == archive / "reports"
        self.path = directory / NAME if directory else None

    def available(self):
        return bool(self.path and layout.local_directory(self.dir) and layout.regular_file(self.path))

    def raw(self):
        if not self.path:
            fail("当前未连接项目目录，不能读取项目原 JSON。", 422)
        try:
            if not self.available():
                fail("项目原 JSON 不是可读取的普通文件。", 422)
            flags = os.O_RDONLY
            if WINDOWS:
                flags |= getattr(os, "O_BINARY", 0)
            else:
                flags |= os.O_NONBLOCK | os.O_NOFOLLOW
            fd = os.open(self.path, flags)
            with os.fdopen(fd, "rb") as source:
                before = os.fstat(source.fileno())
                if not stat.S_ISREG(before.st_mode) or before.st_size > MAX_BYTES:
                    fail("仅支持 8 MiB 以内的项目原 JSON 普通文件。", 422)
                raw = source.read(MAX_BYTES + 1)
                after = self.path.lstat()
                if (
                    not layout.local_directory(self.dir)
                    or not stat.S_ISREG(after.st_mode)
                    or is_reparse(after)
                    or len(raw) > MAX_BYTES
                    or (before.st_dev, before.st_ino, before.st_size, before.st_mtime_ns)
                    != (after.st_dev, after.st_ino, after.st_size, after.st_mtime_ns)
                ):
                    fail("读取期间项目原 JSON 已变化，请重新读取。", 409)
                return raw
        except OSError:
            fail("项目原 JSON 不可读取，请检查目录挂载和文件。", 422)

    def checksum(self):
        return digest(self.raw())

    def view(self, board):
        raw = self.raw()
        try:
            json_data = decode(raw)
            data, warnings = normalize(json_data, owned=True)
        except BoardError as exc:
            fail("项目原 JSON 无法用于周报：" + exc.message, 422)
        meta = {"kind":"project_json","label":"项目原 JSON","filename":NAME,"sha256":digest(raw)}
        if isinstance(json_data.get("exportedAt"), str):
            meta["exported_at"] = json_data["exportedAt"][:40]
        return {**board, "data":data}, meta, warnings[:40]
