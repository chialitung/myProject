"""Signed, file-level updates for installed copies. No project data, arbitrary URLs or shell commands."""
from __future__ import annotations

import base64
import functools
import hashlib
import hmac
import json
import os
import re
import secrets
import ssl
import stat
import tempfile
import threading
import time
import urllib.error
import urllib.request
from http.client import HTTPException
from pathlib import Path

BASE = "https://raw.githubusercontent.com/chialitung/myProject/main/"
RELEASE = "release-update.json"
PUBLIC_N = int(
    "D1EEC4D5AB8CE2396497F86EAC9BA2F9D0A87AA18905E735653761EEC867BF53327C7268083DA2F2"
    "E1CB065AECE3E9E45A466CED528190FD8904AF31B7DA9AA0F398DCB4AAFD83457EF7922104EBDCA4"
    "177A93892B31608C8EB7C79D56AD180A210EFD20361FE43FD2F57B8221044157F495F5E757CB38A6"
    "AC92168CFB1D2FEF831BA2B153A2CD856B5997F443A50F7B48C275A54E6D6D16BE2876A30608C3DD"
    "AFCB3DE0ED78D1B81E4760DC4AFC5CCAA3BA70B7B0DE4CF0A42CFE65E37539E9773F1D6E28751824"
    "324D00A00F94399948F28BC7BC72606CC976E98C3130793EA94189AF1247098B76A726D1F8F3F366"
    "ADDA93A473F5F863209BA968088EBFD3FE61AF85145EE1425B38F61884C345F0D457A9251E959D5A"
    "2CB29DDB472DDC860FA32A844B189D16BA00069BEC7EFD312AF8BB600433E9D6DB3D50FA3AD37985"
    "93E5E28B4AC5F0F2F654B9C060DC63309AFD63478CB43732BE211C828051E2701BCCA59E409FB960"
    "9788CEA6CEDD9B56C03AE3DA35C76CD1603C8FE2576436ED", 16)
PUBLIC_E = 65537
MAX_MANIFEST = 256 * 1024
MAX_FILE = 8 * 1024 * 1024
MAX_TOTAL = 64 * 1024 * 1024
PROTECTED = {"start_board.py", "start-windows.bat", "start-linux.sh", "requirements.lock",
             "requirements-vector.lock", "update_core.py", "app/__main__.py"}
VERSION = re.compile(r"(?:0|[1-9]\d{0,5})(?:\.(?:0|[1-9]\d{0,5})){2}", re.ASCII)
DEVICE = re.compile(r"(?i:con|prn|aux|nul|com[0-9]|lpt[0-9])")
PART = re.compile(r"[a-zA-Z0-9_][a-zA-Z0-9_-]{0,79}")


class UpdateError(RuntimeError):
    """A localizable, safe-to-display failure. Do not expose the chained exception."""


def _require(ok, message="更新清单格式无效。"):
    if not ok:
        raise UpdateError(message)


def _safe(fn):
    @functools.wraps(fn)
    def call(*args, **kwargs):
        try:
            return fn(*args, **kwargs)
        except UpdateError:
            raise
        except (OSError, ValueError, TypeError, RecursionError, OverflowError, RuntimeError) as err:
            raise UpdateError("无法校验或写入更新文件，请检查安装目录、权限和可用空间。") from err
    return call


def _canonical(obj):
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=True).encode("ascii")


def _unique(pairs):
    obj = dict(pairs)
    _require(len(pairs) == len(obj))
    return obj


def _decode(raw, limit):
    _require(isinstance(raw, bytes) and len(raw) <= limit)
    try:
        return json.loads(raw.decode("utf-8"), object_pairs_hook=_unique)
    except (ValueError, RecursionError) as err:
        raise UpdateError("未能读取有效的更新清单。") from err


def _allowed(path):
    if path in PROTECTED:
        return True
    parts = path.split("/")
    if len(path) > 200 or not 2 <= len(parts) <= 12 or parts[0] not in {"app", "migrations"}:
        return False
    parts[-1], _, ext = parts[-1].rpartition(".")
    if ext != "py" and not (parts[0] == "app" and ext in {"html", "css", "js"}):
        return False
    return all(PART.fullmatch(part) and not DEVICE.fullmatch(part) for part in parts)


@_safe
def verify_manifest(raw: bytes) -> dict:
    """Verify the exact PKCS#1 v1.5 SHA-256 block against the bundled key, then validate paths."""
    envelope = _decode(raw, MAX_MANIFEST)
    _require(type(envelope) is dict and envelope.keys() == {"manifest", "signature"})
    manifest, signature = envelope["manifest"], envelope["signature"]
    _require(type(manifest) is dict and manifest.keys() == {"version", "files"})
    error = "更新清单签名无效，已停止更新。"
    _require(type(signature) is str, error)
    try:
        encoded = base64.b64decode(signature, validate=True)
    except ValueError as err:
        raise UpdateError(error) from err
    nbytes = (PUBLIC_N.bit_length() + 7) // 8
    s = int.from_bytes(encoded, "big")
    _require(len(encoded) == nbytes and 0 < s < PUBLIC_N, error)
    digest = hashlib.sha256(_canonical(manifest)).digest()
    info = bytes.fromhex("3031300d060960864801650304020105000420") + digest
    pad = nbytes - len(info) - 3
    expected = b"\x00\x01" + b"\xff" * pad + b"\x00" + info
    actual = pow(s, PUBLIC_E, PUBLIC_N).to_bytes(nbytes, "big")
    _require(pad >= 8 and hmac.compare_digest(expected, actual), error)

    version, files = manifest["version"], manifest["files"]
    _require(type(version) is str and VERSION.fullmatch(version))
    _require(type(files) is dict and 0 < len(files) <= 1000)
    total = 0
    seen = {}
    for path, item in files.items():
        _require(_allowed(path), "更新清单包含不允许的路径。")
        # Reject case-only aliases, including directory names, for Windows portability.
        parts = path.split("/")
        for i in range(1, len(parts) + 1):
            prefix = "/".join(parts[:i])
            _require(seen.setdefault(prefix.lower(), prefix) == prefix, "更新清单存在重名路径。")
        _require(type(item) is dict and item.keys() == {"sha256", "size"})
        _require(type(item["sha256"]) is str and re.fullmatch(r"[a-f0-9]{64}", item["sha256"]))
        _require(type(item["size"]) is int and 0 <= item["size"] <= MAX_FILE)
        total += item["size"]
    _require(total <= MAX_TOTAL, "更新包过大，请改用完整交付包。")
    return manifest


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        raise UpdateError("更新地址发生跳转，已停止访问。")


def _fetch(path: str, limit: int, deadline: float) -> bytes:
    _require(path == RELEASE or _allowed(path))
    url = BASE + path
    opener = urllib.request.build_opener(
        _NoRedirect(), urllib.request.HTTPSHandler(context=ssl.create_default_context()))
    try:
        remaining = deadline - time.monotonic()
        _require(remaining > 0, "更新下载超时，请重试。")
        with opener.open(url, timeout=min(10, remaining)) as response:
            _require(response.geturl() == url and response.status == 200, "更新地址未返回预期文件。")
            data = bytearray()
            while len(data) <= limit:
                part = response.read1(min(65536, limit + 1 - len(data)))
                _require(time.monotonic() < deadline, "更新下载超时，请重试。")
                if not part:
                    return bytes(data)
                data.extend(part)
            raise UpdateError("更新文件超过允许大小。")
    except (OSError, HTTPException, ValueError) as err:
        if path == RELEASE and isinstance(err, urllib.error.HTTPError) and err.code == 404:
            raise UpdateError("GitHub 暂无可验证的更新清单。") from err
        raise UpdateError("无法从 GitHub 获取已发布版本，请检查网络或稍后重试。") from err


def _digest(data):
    return hashlib.sha256(data).hexdigest()


def _matches(data, item):
    return data is not None and len(data) == item["size"] and _digest(data) == item["sha256"]


def _info(path, directory=False):
    try:
        entry = path.lstat()
    except FileNotFoundError:
        return None
    normal = stat.S_ISDIR(entry.st_mode) if directory else (
        stat.S_ISREG(entry.st_mode) and entry.st_nlink == 1)
    _require(normal and not (getattr(entry, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT),
             "安装路径存在链接或非普通文件，请手动检查。")
    return entry


def _directory(path, create=False):
    # Validate all components, not only the leaf (Windows junctions are not symlinks).
    for part in (*reversed(path.parents), path):
        if _info(part, directory=True) is None:
            if not create:
                return False
            part.mkdir(mode=0o700)
            _require(_info(part, directory=True))
    return True


def _read(path, limit=MAX_FILE):
    if not _directory(path.parent):
        return None
    entry = _info(path)
    if entry is None:
        return None
    _require(entry.st_size <= limit, "本地文件超出预期大小，请手动核对。")
    with path.open("rb") as src:
        _require(os.path.samestat(entry, os.fstat(src.fileno())), "安装文件在读取时发生变化。")
        data = src.read(limit + 1)
    _require(len(data) <= limit, "本地文件超出预期大小。")
    return data


def _sync(path):
    if os.name != "nt":
        fd = os.open(path, os.O_RDONLY | os.O_DIRECTORY)
        try:
            os.fsync(fd)
        finally:
            os.close(fd)


def _put(path, data, *, add=False):
    _directory(path.parent, create=True)
    prior = _info(path)
    _require(not add or prior is None, "新增文件已在本地存在，未覆盖。")
    fd, name = tempfile.mkstemp(dir=path.parent, prefix=".board-update-")
    try:
        with os.fdopen(fd, "wb") as out:
            out.write(data)
            out.flush()
            os.fsync(out.fileno())
        current = _info(path)
        if prior is None:
            _require(current is None, "更新期间出现新文件，已停止覆盖。")
            if os.name == "nt":
                os.rename(name, path)  # on Windows this fails if the destination exists
            else:
                os.link(name, path)
                os.unlink(name)
        else:
            _require(current and os.path.samestat(prior, current), "更新期间本地文件发生变化。")
            os.replace(name, path)
        _sync(path.parent)
    finally:
        Path(name).unlink(missing_ok=True)


def _version(manifest):
    return tuple(map(int, manifest["version"].split(".")))


def _diff(old, new):
    before, after = old["files"], new["files"]
    items = []
    mode = "hot"
    for path in sorted(before.keys() | after.keys()):
        if before.get(path) == after.get(path):
            continue
        kind = "remove" if path not in after else "add" if path not in before else "change"
        items.append({"kind": kind, "path": path, "size": after.get(path, {}).get("size", 0)})
        if kind == "remove" or path in PROTECTED or not path.startswith("app/"):
            mode = "manual"
        elif mode != "manual" and not (
                path.startswith("app/static/") and path.endswith((".css", ".js", ".html"))):
            mode = "restart"
    return items, mode


def _summary(state, message, old=None, new=None, items=None, mode=None, plan_id=None):
    return {"state": state, "message": message, "version": old and old["version"],
            "latest": new and new["version"], "mode": mode, "plan_id": plan_id,
            "files": items or [], "bytes": sum(i["size"] for i in items or [])}


def _exclusive(method):
    @functools.wraps(method)
    def guarded(self, *args, **kwargs):
        _require(self._busy.acquire(blocking=False), "另一项更新操作正在进行，请稍后重试。")
        try:
            return method(self, *args, **kwargs)
        finally:
            self._busy.release()
    return guarded


class UpdateEngine:
    """One per API process. Launcher retains the same instance across the readiness probe."""

    def __init__(self, root, state_dir=None):
        self.root = Path(os.path.abspath(root))
        default = self.root / ".tm-board-update"
        self.state_dir = Path(os.path.abspath(state_dir)) if state_dir is not None else default
        _require(self.state_dir == default or (
            not self.state_dir.is_relative_to(self.root)
            and not self.root.is_relative_to(self.state_dir)), "更新缓存不能与程序或项目数据目录混用。")
        _require(not self.root.drive.startswith("\\\\") and not self.state_dir.drive.startswith("\\\\"),
                 "请将交付包安装到本机磁盘。")
        self.release = self.root / RELEASE
        self.journal = self.state_dir / "transaction.json"
        self._busy = threading.Lock()
        self._plan = self._lock = self._applied = None

    def _git(self):
        _require(_directory(self.root), "未找到安装目录。")
        try:
            (self.root / ".git").lstat()
        except FileNotFoundError:
            return False
        return True

    def _acquire(self):
        _require(self._lock is None, "正在确认更新结果。")
        _require(not self._git(), "Git 工作区仅支持检查版本，请通过 Git 更新。")
        _directory(self.state_dir, create=True)
        path = self.state_dir / "update.lock"
        _info(path)
        handle = path.open("a+b")
        try:
            _require(os.path.samestat(_info(path), os.fstat(handle.fileno())))
            if os.name == "nt":
                import msvcrt
                handle.seek(0)
                msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except (OSError, UpdateError) as err:
            handle.close()
            raise UpdateError("安装目录已有更新任务或无法加锁，请稍后重试。") from err
        self._lock = handle

    def _release_lock(self):
        if self._lock:
            self._lock.close()
            self._lock = None

    def _cache(self, tag, path):
        return self.state_dir / (tag + "-" + _digest(path.encode("ascii")) + ".bin")

    def _local(self):
        raw = _read(self.release, MAX_MANIFEST)
        _require(raw is not None, "此安装缺少签名清单，请先手动安装带更新功能的正式交付包。")
        return raw, verify_manifest(raw)

    def _check_files(self, manifest, items=()):
        _require(not self._git(), "Git 工作区仅支持检查版本，请通过 Git 更新。")
        _require(self._local()[1] == manifest, "本地版本已变化，请重新检查更新。")
        for path, meta in manifest["files"].items():
            data = _read(self.root / path, MAX_FILE * 2 if path.endswith(".bat") else MAX_FILE)
            if data is not None and path.endswith(".bat"):
                data = data.replace(b"\r\n", b"\n")
            _require(_matches(data, meta), f"本地文件已修改或缺失，未覆盖：{path}")
        for item in items:
            if item["kind"] == "add":
                _require(_read(self.root / item["path"]) is None,
                         "新增路径已有本地文件，未覆盖：" + item["path"])

    def _transaction(self):
        raw = _read(self.journal, 2 * MAX_MANIFEST + 512)
        if raw is None:
            return None
        tx = _decode(raw, 2 * MAX_MANIFEST + 512)
        _require(type(tx) is dict and tx.keys() == {"phase", "old", "new"}
                 and tx["phase"] in ("queued", "applying"), "更新记录异常，请手动检查。")
        old, new = (verify_manifest(_canonical(tx[key])) for key in ("old", "new"))
        items, mode = _diff(old, new)
        _require(_version(new) > _version(old) and mode != "manual" and items
                 and (tx["phase"] != "queued" or mode == "restart"), "更新记录不是可用的升级。")
        return tx, old, new, items, mode

    @staticmethod
    def _pending(tx, old, new, items, mode):
        msg = ("增量文件已就绪，请关闭服务并用启动脚本重新启动。"
               if tx["phase"] == "queued" else "正在确认更新结果，如上次中断请使用启动脚本恢复。")
        return _summary("pending", msg, old, new, items, mode)

    @_safe
    def status(self):
        try:
            _, old = self._local()
            if self._git():
                return _summary("manual", "Git 工作区仅检查版本，不会覆盖源码。", old, mode="manual")
            pending = self._transaction()
            if pending:
                return self._pending(*pending)
            return _summary("idle", "可检查新版本，确认后仅下载新增或变更的文件。", old)
        except UpdateError as err:
            return _summary("unavailable", str(err), mode="manual")

    @_safe
    @_exclusive
    def check(self):
        self._plan = None
        try:
            _, old = self._local()
        except UpdateError as err:
            return _summary("unavailable", str(err), mode="manual")
        git = self._git()
        if not git:
            pending = self._transaction()
            if pending:
                return self._pending(*pending)
        new = verify_manifest(_fetch(RELEASE, MAX_MANIFEST, time.monotonic() + 10))
        items, mode = _diff(old, new)
        if _version(new) < _version(old):
            reason = "本地版本高于发布版本，已阻止降级。"
        elif new == old or not items:
            suffix = "（Git 工作区仅检查，不自动安装）" if git else ""
            return _summary("current", "已是最新程序文件。" + suffix, old, new)
        elif _version(new) == _version(old):
            reason = "同一版本的签名文件清单发生变化，请手动核对。"
        elif git:
            reason = "Git 工作区仅检查版本，请通过 Git 更新。"
        elif mode == "manual":
            reason = "涉及依赖、启动器、更新器、数据库迁移或文件删除，请使用完整交付包。"
        else:
            try:
                self._check_files(old, items)
            except UpdateError as err:
                reason = str(err)
            else:
                token = secrets.token_hex(24)
                self._plan = (token, time.monotonic() + 600, old, new)
                msg = ("更新后刷新页面即可生效。" if mode == "hot" else
                       "确认后仅下载变更文件，下次用启动脚本启动时生效。")
                return _summary("available", msg, old, new, items, mode, token)
        return _summary("manual", reason, old, new, items, "manual")

    @_safe
    @_exclusive
    def install(self, plan_id):
        plan = self._plan
        _require(plan and type(plan_id) is str and plan_id.isascii()
                 and hmac.compare_digest(plan[0], plan_id) and time.monotonic() < plan[1],
                 "更新计划无效或已过期，请重新检查更新。")
        self._plan = None
        _, _, old, new = plan
        items, mode = _diff(old, new)
        self._acquire()
        try:
            _require(not self._transaction(), "已有待生效的更新，请先重新启动。")
            self._check_files(old, items)
            deadline = time.monotonic() + 120
            raw = _fetch(RELEASE, MAX_MANIFEST, deadline)
            _require(verify_manifest(raw) == new, "发布版本已变化，请重新检查更新。")
            for item in items:
                path = item["path"]
                data = _fetch(path, item["size"], deadline)
                _require(_matches(data, new["files"][path]), "下载文件校验失败，原程序未更改。")
                _put(self._cache("stage", path), data)
            self._check_files(old, items)
            tx = {"old": _decode(self._local()[0], MAX_MANIFEST), "new": _decode(raw, MAX_MANIFEST),
                  "phase": "queued"}
            _require(tx["old"]["manifest"] == old, "本地版本已变化，请重新检查。")
            if mode == "restart":
                _put(self.journal, _canonical(tx), add=True)
                return self._pending(tx, old, new, items, mode)
            self._apply(tx, old, new, items)
            self._commit()
            return _summary("installed", "已安装增量更新，刷新页面即可使用。", new, new, items, mode)
        finally:
            self._release_lock()

    def _apply(self, tx, old, new, items, *, before_apply=None):
        self._check_files(old, items)
        for item in items:
            path = item["path"]
            _require(_matches(_read(self._cache("stage", path)), new["files"][path]),
                     "待更新文件校验失败，原程序未更改。")
        if before_apply is not None:
            if not before_apply():
                return False
            self._check_files(old, items)
        for item in items:
            path = item["path"]
            if item["kind"] == "change":
                data = _read(self.root / path)
                _require(_matches(data, old["files"][path]), "本地文件已变化，已停止更新。")
                _put(self._cache("backup", path), data)
        _put(self.state_dir / "previous.json", _canonical(tx["old"]))
        tx["phase"] = "applying"
        _put(self.journal, _canonical(tx))
        self._applied = (tx, old, new, items)
        try:
            for item in items:
                path = item["path"]
                target = self.root / path
                data = _read(self._cache("stage", path))
                _require(_matches(data, new["files"][path]), "待更新文件发生变化。")
                add = item["kind"] == "add"
                if not add:
                    _require(_matches(_read(target), old["files"][path]), "本地文件已变化。")
                _put(target, data, add=add)
            _require(self._local()[1] == old, "本地清单已变化。")
            _put(self.release, _canonical(tx["new"]))
            self._check_files(new)
            return True
        except BaseException:
            self._restore()
            raise

    def _clear(self, items):
        _info(self.journal)
        self.journal.unlink()
        self._applied = None
        _sync(self.state_dir)
        # Cache cleanup is not part of the transaction and must never undo a successful commit.
        for item in items:
            path = self._cache("stage", item["path"])
            try:
                if _info(path):
                    path.unlink()
            except (OSError, UpdateError):
                pass

    def _commit(self):
        _require(self._applied, "没有需要确认的更新。")
        _, _, new, items = self._applied
        try:
            self._check_files(new)
            self._clear(items)
        except BaseException:
            if self._applied:
                self._restore()
            raise

    def _restore(self):
        _require(self._applied, "没有需要回退的更新。")
        tx, old, new, items = self._applied
        # Idempotent recovery: only undo a file if it is still exactly the signed new copy.
        _require(self._local()[1] in (old, new), "安装版本已变化，请手动核对后恢复。")
        for item in reversed(items):
            path = item["path"]
            target = self.root / path
            data = _read(target)
            if item["kind"] == "add":
                if data is None:
                    continue
                _require(_matches(data, new["files"][path]), "新增文件已被修改，请手动恢复。")
                target.unlink()
                _sync(target.parent)
            elif not _matches(data, old["files"][path]):
                _require(_matches(data, new["files"][path]), "本地文件已被修改，请手动恢复。")
                backup = _read(self._cache("backup", path))
                _require(_matches(backup, old["files"][path]), "备份校验失败，请手动恢复。")
                _put(target, backup)
        if self._local()[1] != old:
            _put(self.release, _canonical(tx["old"]))
        self._check_files(old)
        self._clear(items)

    @_safe
    @_exclusive
    def apply_pending(self, *, before_apply=None) -> bool:
        """Offline startup hook. Keep the filesystem lock until ready or rollback."""
        if self._git() or not _directory(self.state_dir) or not _info(self.journal):
            return False
        self._acquire()
        try:
            pending = self._transaction()
            if pending:
                tx, old, new, items, _ = pending
                if tx["phase"] == "queued":
                    if self._apply(tx, old, new, items, before_apply=before_apply):
                        return True
                else:
                    self._applied = (tx, old, new, items)
                    self._restore()
        except BaseException:
            self._release_lock()
            raise
        self._release_lock()
        return False

    @_safe
    @_exclusive
    def finish_pending(self):
        try:
            _require(self._lock, "启动器未持有更新锁。")
            self._commit()
        finally:
            self._release_lock()

    @_safe
    @_exclusive
    def rollback_pending(self):
        try:
            _require(self._lock, "启动器未持有更新锁。")
            self._restore()
        finally:
            self._release_lock()
