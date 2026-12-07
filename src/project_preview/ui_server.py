from __future__ import annotations

import hmac
import json
import logging
import mimetypes
import socket
import time
import webbrowser
from contextlib import suppress
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from importlib.resources import files
from urllib.parse import urlsplit


logger = logging.getLogger(__name__)


class LocalThreadingHTTPServer(ThreadingHTTPServer):
    def server_bind(self) -> None:
        if hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
            self.allow_reuse_address = False
            self.socket.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        super().server_bind()


def local_handler(session_token: str, *, page_name: str, assets: set[str], dispatch, dev: bool,
                  request_bytes: int) -> type[BaseHTTPRequestHandler]:
    static = files("project_preview").joinpath("static")
    styles = sorted(name for name in assets if name.endswith(".css"))
    scripts = (page_name, "dev-reload.js", *sorted(assets - set(styles)))
    started = time.time_ns()

    def dev_version() -> dict[str, str] | None:
        def signature(names) -> str:
            return "-".join(str(static.joinpath(name).stat().st_mtime_ns) for name in names)

        try:
            return {"page": f"{started}-{signature(scripts)}", "style": signature(styles)}
        except (AttributeError, OSError):
            return None

    class Handler(BaseHTTPRequestHandler):
        server_version = "GALHCG"
        sys_version = ""

        def log_message(self, fmt, *args):
            if not (dev and self.path == "/__dev/version"):
                logger.info("%s - %s", self.client_address[0], fmt % args)

        def _send(self, body: bytes, content_type: str, status: int = 200) -> None:
            self.send_response(status)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Referrer-Policy", "no-referrer")
            self.send_header("Cache-Control", "no-store")
            self.send_header("Content-Security-Policy",
                             "default-src 'self'; connect-src 'self'; style-src 'self' 'unsafe-inline'; "
                             "script-src 'self'; img-src 'self' data:; object-src 'none'; base-uri 'none'; frame-ancestors 'none'")
            # Switching a browser instance cancels its reads while a response may still be writing.
            with suppress(BrokenPipeError, ConnectionAbortedError, ConnectionResetError):
                self.end_headers()
                self.wfile.write(body)

        def _json(self, result: dict, status: int = 200) -> None:
            self._send(json.dumps(result, ensure_ascii=False, separators=(",", ":")).encode("utf-8"),
                       "application/json; charset=utf-8", status)

        def _error(self, code: str, message: str, status: int) -> None:
            self._json({"ok": False, "error": code, "message": message}, status)

        def _origin_allowed(self) -> bool:
            host = self.headers.get("Host", "").lower()
            port = self.server.server_port
            origin = self.headers.get("Origin")
            if host in {f"localhost:{port}", f"127.0.0.1:{port}"} and (
                origin is None or origin.lower() == f"http://{host}"
            ):
                return True
            self._error("origin_denied", "只接受本地界面来源。", 403)
            return False

        def do_GET(self) -> None:
            if not self._origin_allowed():
                return
            path = urlsplit(self.path).path
            try:
                if dev and path == "/__dev/version":
                    version = dev_version()
                    self._json(version if version is not None else {}, 200 if version is not None else 503)
                    return
                if path == "/":
                    page = static.joinpath(page_name).read_text(encoding="utf-8")
                    page = page.replace("__LOCAL_UI_TOKEN__", session_token)
                    if dev:
                        version = dev_version() or {"page": "", "style": ""}
                        script = (f'<script defer src="/assets/dev-reload.js" data-dev-page="{version["page"]}" '
                                  f'data-dev-style="{version["style"]}"></script>')
                        page = page.replace("</head>", script + "\n</head>", 1)
                    self._send(page.encode("utf-8"), "text/html; charset=utf-8")
                    return
                if path.startswith("/assets/"):
                    name = path.removeprefix("/assets/")
                    if name in assets or (dev and name == "dev-reload.js"):
                        media = mimetypes.guess_type(name)[0] or "application/octet-stream"
                        self._send(static.joinpath(name).read_bytes(), f"{media}; charset=utf-8")
                        return
            except OSError:
                self._error("ui_unavailable", "前端静态资源未安装。", 500)
                return
            self._error("not_found", "本地界面路由不存在。", 404)

        def do_POST(self) -> None:
            if not self._origin_allowed():
                return
            supplied = self.headers.get("X-Local-UI-Token", "").encode("utf-8")
            if not hmac.compare_digest(supplied, session_token.encode("utf-8")):
                self._error("session_denied", "本地界面会话无效，请重新打开页面。", 403)
                return
            if self.headers.get_content_type() != "application/json":
                self._error("invalid_content_type", "请求必须使用 application/json。", 415)
                return
            try:
                length = int(self.headers.get("Content-Length", "0"))
            except ValueError:
                self._error("invalid_request", "Content-Length 无效。", 400)
                return
            if not 0 <= length <= request_bytes:
                self._error("request_too_large", "请求超过本地界面输入上限。", 413)
                return
            try:
                body = json.loads(self.rfile.read(length) if length else b"{}")
            except (ValueError, RecursionError):
                self._error("invalid_json", "请求 JSON 格式无效。", 400)
                return
            if not isinstance(body, dict):
                self._error("invalid_request", "请求必须是 JSON 对象。", 400)
                return
            try:
                self._json(dispatch(urlsplit(self.path).path, body))
            except Exception:
                logger.exception("Local UI request failed")
                self._error("internal_error", "本地查询失败，请检查服务终端诊断。", 500)

    return Handler


def serve_handler(handler, database, *, port: int = 0, open_browser: bool = True) -> None:
    with LocalThreadingHTTPServer(("127.0.0.1", port), handler) as server:
        url = f"http://127.0.0.1:{server.server_port}/"
        logger.info("CodeGraph database: %s", database)
        logger.info("Local semantic review UI is available at %s", url)
        if open_browser:
            try:
                webbrowser.open(url, new=2)
            except Exception:
                logger.warning("Could not open a browser; visit %s manually.", url)
        try:
            server.serve_forever(poll_interval=0.25)
        except KeyboardInterrupt:
            logger.info("Stopping local semantic review UI.")
