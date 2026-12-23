"""Minimal loopback ESMTP server stub built on stdlib socketserver (no smtpd module)."""

from __future__ import annotations

import base64
import socketserver
import threading


class _Handler(socketserver.StreamRequestHandler):
    def setup(self):
        super().setup()
        self.connection.settimeout(5.0)
        self.server.sockets.add(self.connection)

    def _reply(self, line: str) -> None:
        self.wfile.write(line.encode("utf-8") + b"\r\n")
        self.wfile.flush()

    def handle(self):
        srv = self.server
        srv.connections += 1
        try:
            if srv.drop_on_connect:
                return
            self._reply("220 127.0.0.1 ESMTP stub ready")
            mail_from = None
            rcpts: list[str] = []
            authed = False
            while True:
                raw = self.rfile.readline(65536)
                if not raw:
                    return
                line = raw.decode("utf-8", errors="replace").strip()
                if not line:
                    continue
                upper = line.upper()
                srv.commands.append(line)

                if upper.startswith(("EHLO", "HELO")):
                    if srv.auth_required or srv.expect_auth:
                        self._reply("250-localhost\r\n250 AUTH LOGIN PLAIN")
                    else:
                        self._reply("250 localhost")
                    continue
                if upper.startswith("AUTH"):
                    ok = self._handle_auth(line)
                    if ok:
                        authed = True
                        self._reply("235 2.7.0 Authentication successful")
                    else:
                        srv.auth_failures += 1
                        self._reply("535 5.7.8 Username and Password not accepted")
                    continue
                if upper.startswith("MAIL FROM"):
                    if srv.auth_required and not authed:
                        self._reply("530 5.7.0 Authentication required")
                        continue
                    mail_from = self._extract_addr(line)
                    rcpts = []
                    self._reply("250 2.1.0 Ok")
                    continue
                if upper.startswith("RCPT TO"):
                    if srv.reject_rcpt:
                        self._reply("550 5.1.1 Mailbox not found")
                        continue
                    rcpts.append(self._extract_addr(line))
                    self._reply("250 2.1.1 Ok")
                    continue
                if upper == "DATA":
                    if not mail_from or not rcpts:
                        self._reply("503 Need MAIL and RCPT first")
                        continue
                    self._reply("354 End data with <CRLF>.<CRLF>")
                    if srv.drop_mode == "before_data":
                        return
                    body_lines: list[bytes] = []
                    while True:
                        bline = self.rfile.readline(1048576)
                        if not bline:
                            return
                        if bline in (b".\r\n", b".\n"):
                            break
                        if bline.startswith(b".."):
                            bline = bline[1:]
                        body_lines.append(bline)
                    payload = b"".join(body_lines)
                    if srv.drop_mode == "after_data":
                        srv.dropped_bodies.append(payload)
                        return
                    if srv.reject_data_554:
                        self._reply("554 5.5.0 Transaction failed")
                        continue
                    srv.messages.append({"from": mail_from, "to": list(rcpts), "data": payload})
                    self._reply("250 2.0.0 Ok: queued")
                    mail_from = None
                    rcpts = []
                    continue
                if upper == "QUIT":
                    self._reply("221 2.0.0 Bye")
                    return
                if upper == "NOOP":
                    self._reply("250 Ok")
                    continue
                if upper == "RSET":
                    mail_from, rcpts = None, []
                    self._reply("250 Ok")
                    continue
                self._reply("250 Ok")
        except (OSError, ValueError):
            return
        finally:
            srv.sockets.discard(self.connection)

    def _handle_auth(self, line: str) -> bool:
        srv = self.server
        parts = line.split()
        mech = parts[1].upper() if len(parts) > 1 else ""
        try:
            if mech == "LOGIN":
                if len(parts) >= 3:
                    user = base64.b64decode(parts[2]).decode("utf-8")
                else:
                    self._reply("334 VXNlcm5hbWU6")
                    user = base64.b64decode(self.rfile.readline().strip()).decode("utf-8")
                self._reply("334 UGFzc3dvcmQ6")
                password = base64.b64decode(self.rfile.readline().strip()).decode("utf-8")
            elif mech == "PLAIN":
                token = parts[2] if len(parts) >= 3 else None
                if token is None:
                    self._reply("334 ")
                    token = self.rfile.readline().strip().decode("ascii")
                decoded = base64.b64decode(token).decode("utf-8")
                _, user, password = decoded.split("\x00")
            else:
                return False
        except Exception:
            return False
        srv.last_auth = (user, password)
        return user == srv.expected_user and password == srv.expected_password

    @staticmethod
    def _extract_addr(line: str) -> str:
        if "<" in line and ">" in line:
            return line.split("<", 1)[1].split(">", 1)[0].strip()
        return line.split(":", 1)[1].strip()


class _Server(socketserver.ThreadingTCPServer):
    daemon_threads = True
    allow_reuse_address = True
    block_on_close = False

    def __init__(self, addr, handler):
        super().__init__(addr, handler)
        self.messages: list[dict] = []
        self.dropped_bodies: list[bytes] = []
        self.commands: list[str] = []
        self.sockets: set = set()
        self.connections = 0
        self.auth_failures = 0
        self.last_auth = None
        self.expected_user = "user"
        self.expected_password = "secret"
        self.auth_required = False
        self.expect_auth = True
        self.reject_rcpt = False
        self.reject_data_554 = False
        self.drop_on_connect = False
        self.drop_mode: str | None = None


class SmtpStub:
    def __init__(self) -> None:
        self._server = _Server(("127.0.0.1", 0), _Handler)
        self.host = "127.0.0.1"
        self.port = int(self._server.server_address[1])
        self._thread = threading.Thread(target=self._server.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True)
        self._closed = False

    def start(self) -> SmtpStub:
        self._thread.start()
        return self

    def close(self) -> None:
        if self._closed:
            return
        self._closed = True
        self._server.shutdown()
        for s in list(self._server.sockets):
            try:
                s.shutdown(2)
            except OSError:
                pass
            try:
                s.close()
            except OSError:
                pass
        self._server.server_close()
        self._thread.join(timeout=3.0)

    def __enter__(self) -> SmtpStub:
        return self.start()

    def __exit__(self, *exc) -> None:
        self.close()

    @property
    def messages(self):
        return self._server.messages

    @property
    def dropped_bodies(self):
        return self._server.dropped_bodies

    def __getattr__(self, name):
        return getattr(self._server, name)

    def __setattr__(self, name, value):
        if name.startswith("_") or name in ("host", "port"):
            object.__setattr__(self, name, value)
        else:
            setattr(self.__dict__["_server"], name, value)
