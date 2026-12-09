"""로컬 확인용 서버. GitHub Pages 프로젝트 사이트처럼 /<저장소 이름>/ 아래에서 _site를 제공한다.

- /q/abc123  → 301 /q/abc123/ (Pages와 같은 동작)
- 없는 경로   → 404.html을 404 상태로
"""

from __future__ import annotations

import mimetypes
import os
import posixpath
import threading
from functools import partial
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import unquote, urlsplit

mimetypes.add_type("image/svg+xml", ".svg")
# Windows 레지스트리 설정에 따라 .js가 text/plain이 되면 모듈 스크립트가 막히므로 고정
mimetypes.add_type("text/javascript", ".js")
mimetypes.add_type("text/css", ".css")
mimetypes.add_type("application/json", ".json")


class _Handler(BaseHTTPRequestHandler):
    def __init__(self, *args, site: Path, base_path: str, **kwargs):
        self.site = site
        self.base_path = base_path
        super().__init__(*args, **kwargs)

    def log_message(self, fmt, *args):  # 테스트 출력이 지저분해지지 않게
        pass

    def _send(self, status: int, body: bytes, ctype: str, extra: dict | None = None, head_only=False):
        self.send_response(status)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "max-age=600")  # Pages와 같은 캐시 헤더
        for k, v in (extra or {}).items():
            self.send_header(k, v)
        self.end_headers()
        if not head_only:
            self.wfile.write(body)

    def _not_found(self, head_only=False):
        page = self.site / "404.html"
        body = page.read_bytes() if page.exists() else b"Not Found"
        self._send(404, body, "text/html; charset=utf-8", head_only=head_only)

    def do_HEAD(self):
        self.do_GET(head_only=True)

    def do_GET(self, head_only=False):
        parts = urlsplit(self.path)
        path = unquote(parts.path)
        if not path.startswith(self.base_path) and path + "/" != self.base_path:
            return self._not_found(head_only)
        rel = path[len(self.base_path):] if path.startswith(self.base_path) else ""
        rel = posixpath.normpath("/" + rel).lstrip("/")
        target = (self.site / rel).resolve() if rel else self.site.resolve()
        if self.site.resolve() not in (target, *target.parents):
            return self._not_found(head_only)
        if not _exact_case(self.site.resolve(), rel):  # Pages처럼 대소문자를 구분(Windows 파일 시스템 대비)
            return self._not_found(head_only)
        if target.is_dir():
            if not parts.path.endswith("/"):
                loc = parts.path + "/" + (f"?{parts.query}" if parts.query else "")
                return self._send(301, b"", "text/html", {"Location": loc}, head_only)
            target = target / "index.html"
        if not target.is_file():
            return self._not_found(head_only)
        ctype = mimetypes.guess_type(target.name)[0] or "application/octet-stream"
        if ctype.startswith("text/"):
            ctype += "; charset=utf-8"
        self._send(200, target.read_bytes(), ctype, head_only=head_only)


def _exact_case(root: Path, rel: str) -> bool:
    current = root
    for part in [p for p in rel.split("/") if p]:
        try:
            names = os.listdir(current)
        except OSError:
            return False
        if part not in names:
            return False
        current = current / part
    return True


class QuietServer(ThreadingHTTPServer):
    """브라우저가 연결을 먼저 끊는 경우의 오류 출력은 생략한다."""

    daemon_threads = True

    def handle_error(self, request, client_address):
        import sys

        if isinstance(sys.exc_info()[1], (ConnectionError, TimeoutError)):
            return
        super().handle_error(request, client_address)


def make_server(site: Path, base_path: str = "/q/", host: str = "127.0.0.1", port: int = 0) -> ThreadingHTTPServer:
    base_path = "/" + base_path.strip("/") + "/" if base_path.strip("/") else "/"
    handler = partial(_Handler, site=Path(site), base_path=base_path)
    return QuietServer((host, port), handler)


def serve_in_thread(site: Path, base_path: str = "/q/", port: int = 0) -> tuple[ThreadingHTTPServer, str]:
    srv = make_server(site, base_path, port=port)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    host, real_port = srv.server_address[:2]
    return srv, f"http://{host}:{real_port}"
