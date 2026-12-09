"""테스트 공통 도구. 모든 데이터는 임시 폴더에 만들고, 주소는 127.0.0.1 로컬 서버만 쓴다."""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
import tempfile
import threading
from http.server import BaseHTTPRequestHandler
from pathlib import Path

import pytest

PROJECT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT))

from qrtool.devserver import QuietServer, serve_in_thread  # noqa: E402
from qrtool.render import Repo  # noqa: E402

TEST_REPO = Repo(slug="local-test/q")  # 로컬 테스트 전용 이름. 운영 저장소에는 쓰이지 않는다.


def git(cwd: Path, *args: str) -> str:
    return subprocess.run(
        ["git", "-c", "user.name=test", "-c", "user.email=test@localhost", *args],
        cwd=cwd,
        check=True,
        capture_output=True,
        text=True,
        encoding="utf-8",
    ).stdout.strip()


class DestServer:
    """목적지 역할을 하는 로컬 서버. 받은 요청 경로를 기록하고, 페이지에 최종 주소를 표시한다."""

    def __init__(self):
        self.requests: list[str] = []
        outer = self

        class H(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def do_GET(self):
                outer.requests.append(self.path)
                body = (
                    "<!doctype html><html><body><p id=m>DEST-PAGE</p>"
                    "<script>document.getElementById('m').setAttribute('data-href', location.href)</script>"
                    "</body></html>"
                ).encode()
                self.send_response(200)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

        self.srv = QuietServer(("127.0.0.1", 0), H)
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()
        self.url = f"http://127.0.0.1:{self.srv.server_address[1]}"

    def close(self):
        self.srv.shutdown()
        self.srv.server_close()


@pytest.fixture
def dest():
    d = DestServer()
    yield d
    d.close()


class Workspace:
    """원격(bare) 저장소 + 작업 클론 + 사이트 서버를 갖춘 임시 운영 환경."""

    def __init__(self, base: Path, base_path: str = "/q/"):
        self.base = base
        self.origin = base / "origin.git"
        self.work = base / "work"
        self.site = base / "site_out"
        self.site.mkdir()
        subprocess.run(["git", "init", "--quiet", "--bare", "-b", "main", str(self.origin)], check=True)
        subprocess.run(["git", "clone", "--quiet", str(self.origin), str(self.work)], check=True, capture_output=True)
        git(self.work, "checkout", "--quiet", "-b", "main")
        shutil.copyfile(PROJECT / ".gitattributes", self.work / ".gitattributes")
        (self.work / "data" / "links").mkdir(parents=True)
        (self.work / "data" / "links" / ".gitkeep").write_text("")
        (self.work / "README.md").write_text("# 초기\n", encoding="utf-8")
        git(self.work, "add", "-A")
        git(self.work, "commit", "--quiet", "-m", "초기 상태")
        git(self.work, "push", "--quiet", "origin", "main")
        self.server, host = serve_in_thread(self.site, base_path)
        self.base_url = host + base_path.rstrip("/")

    def clone(self, name: str) -> Path:
        path = self.base / name
        subprocess.run(["git", "clone", "--quiet", "-b", "main", str(self.origin), str(path)], check=True, capture_output=True)
        return path

    def origin_head(self) -> str:
        return subprocess.run(
            ["git", "--git-dir", str(self.origin), "rev-parse", "main"], check=True, capture_output=True, text=True
        ).stdout.strip()

    def env(self, **extra: str) -> dict:
        env = dict(os.environ)
        for k in list(env):
            if k.startswith(("GITHUB_", "QR_")):
                del env[k]
        env.update({"QR_BASE_URL": self.base_url, "PYTHONPATH": str(PROJECT), "PYTHONUTF8": "1"})
        env.update(extra)
        return env

    def run(self, *args: str, cwd: Path | None = None, **env: str) -> subprocess.CompletedProcess:
        """실제 워크플로처럼 별도 프로세스로 실행. 사용자 입력은 환경변수로만 넘긴다."""
        return subprocess.run(
            [sys.executable, "-m", "qrtool", "--root", str(cwd or self.work), *args, "--repo", TEST_REPO.slug]
            if args and args[0] in ("create", "update", "sync", "readme")
            else [sys.executable, "-m", "qrtool", "--root", str(cwd or self.work), *args],
            env=self.env(**env),
            capture_output=True,
            text=True,
            encoding="utf-8",
        )

    def build(self) -> None:
        r = self.run("build", "--out", str(self.site))
        assert r.returncode == 0, r.stderr + r.stdout

    def close(self):
        self.server.shutdown()
        self.server.server_close()


@pytest.fixture
def ws(tmp_path):
    w = Workspace(tmp_path)
    yield w
    w.close()


def find_browser() -> str | None:
    """헤드리스 브라우저(Chrome/Chromium/Edge). 없으면 브라우저 테스트는 건너뛴다."""
    candidates = [
        os.environ.get("CHROME_BIN"),
        shutil.which("google-chrome"),
        shutil.which("chromium"),
        shutil.which("chromium-browser"),
        r"C:\Program Files\Google\Chrome\Application\chrome.exe",
        r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
    ]
    for c in candidates:
        if c and Path(c).exists():
            return c
    return None


def browser_open(url: str, *, javascript: bool = True, expect: str = "DEST-PAGE", attempts: int = 3) -> str:
    """헤드리스 브라우저로 url을 열고, 이동이 끝난 뒤의 DOM을 돌려준다.

    이 PC처럼 보안 프로그램이 로컬 연결을 가끔 끊는 환경을 위해 expect가 보일 때까지 몇 번 다시 연다.
    """
    exe = find_browser()
    assert exe
    dom = ""
    for _ in range(attempts):
        with tempfile.TemporaryDirectory() as profile:
            args = [exe, "--headless=new", "--disable-gpu", "--no-first-run", "--no-sandbox", f"--user-data-dir={profile}"]
            if not javascript:
                args.append("--disable-javascript")
            out = subprocess.run([*args, "--dump-dom", url], capture_output=True, text=True, encoding="utf-8", timeout=90)
        dom = out.stdout
        if expect in dom:
            break
    return dom
