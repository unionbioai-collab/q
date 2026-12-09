"""관리 페이지 시험용 가짜 GitHub API (로컬 전용).

관리 페이지가 쓰는 API만 흉내 낸다. 워크플로 실행 요청이 오면 실제 qrtool create/update를
워크플로와 같은 방식(환경변수 입력)으로 실행하고, 이어서 사이트를 다시 빌드한다(= 배포).

직접 실행하면 브라우저로 관리 페이지를 눌러 볼 수 있는 임시 환경을 띄운다:
    python tests/mock_github.py --info <정보 파일 경로>
시험 계정 아이디·비밀번호는 화면에 찍지 않고 --info 파일에만 적는다.
"""

from __future__ import annotations

import argparse
import itertools
import json
import os
import re
import secrets
import subprocess
import sys
import tempfile
import threading
import time
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler
from pathlib import Path
from urllib.parse import parse_qs, unquote, urlsplit

PROJECT = Path(__file__).resolve().parents[1]
if str(PROJECT) not in sys.path:
    sys.path.insert(0, str(PROJECT))

from qrtool.devserver import QuietServer  # noqa: E402

WORKFLOW_TITLES = {
    "qr-create.yml": "새 QR 발급",
    "qr-update.yml": "목적지 변경",
    "deploy.yml": "사이트 재배포",
    "account.yml": "관리 페이지 계정 저장",
}
APPLY_JOB = {
    "qr-create.yml": "QR 발급·저장",
    "qr-update.yml": "목적지 변경·저장",
    "deploy.yml": "데이터 검사·README 목록 맞추기",
    "account.yml": "계정 파일 저장",
}
COMMAND = {"qr-create.yml": ["create"], "qr-update.yml": ["update"], "deploy.yml": ["sync"], "account.yml": ["account", "apply"]}


def _now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _unescape(text: str) -> str:
    for a, b in (("%0D", "\r"), ("%0A", "\n"), ("%3A", ":"), ("%2C", ","), ("%25", "%")):
        text = text.replace(a, b)
    return text


class MockGitHub:
    def __init__(self, *, slug: str, token: str, origin: Path, site: Path, base_url: str, step_delay: float = 0.6):
        self.slug = slug
        self.token = token
        self.tokens = {token}  # 유효한 토큰들(토큰 교체 시험: 새 토큰을 미리 넣어 둔다)
        self.origin = origin  # 원격(bare) 저장소. 실행마다 새로 클론한다(워크플로의 checkout 역할)
        self.site = site
        self.base_url = base_url
        self.step_delay = step_delay
        self.api_url = ""  # start() 후 채워짐
        self.runs: list[dict] = []
        self.jobs: dict[int, list[dict]] = {}
        self.annotations: dict[int, list[dict]] = {}
        self.graphql_enabled = True
        self.lock = threading.Lock()  # 실제 Actions처럼 실행은 동시에 들어오지만 각자 git 트랜잭션으로 저장
        self._ids = itertools.count(1001)
        self.dispatch_log: list[dict] = []
        self.can_dispatch = True  # 시험: 실행 권한 없는 토큰 흉내
        self.force_code: str | None = None  # 시험: 다음 목적지 변경을 없는 코드로 보내 실패를 재현

    # ---- 서버 -----------------------------------------------------------------------------

    def start(self) -> str:
        mock = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def _cors(self):
                self.send_header("Access-Control-Allow-Origin", "*")
                self.send_header("Access-Control-Allow-Headers", "Authorization, Content-Type, Accept")
                self.send_header("Access-Control-Allow-Methods", "GET, POST")

            def _json(self, status, obj=None, raw: str | None = None, ctype="application/json; charset=utf-8"):
                body = b"" if status == 204 else (raw if raw is not None else json.dumps(obj, ensure_ascii=False)).encode()
                self.send_response(status)
                self._cors()
                if status != 204:
                    self.send_header("Content-Type", ctype)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def do_OPTIONS(self):
                self._json(204)

            def _authorized(self, public_read=False):
                auth = self.headers.get("Authorization")
                if auth is None and public_read:  # 공개 저장소: 토큰 없이 읽기 가능
                    return True
                if auth is None or not auth.startswith("Bearer ") or auth[7:] not in mock.tokens:
                    self._json(401, {"message": "Bad credentials"})
                    return False
                return True

            def do_GET(self):
                if self._authorized(public_read=True):
                    mock.handle(self, "GET", None)

            def do_POST(self):
                if self.path == "/__mock__/control":  # 시험 조작(로컬 전용): 토큰 취소, 실패 재현
                    length = int(self.headers.get("Content-Length") or 0)
                    ctl = json.loads(self.rfile.read(length) or b"{}")
                    if ctl.get("revoke_token") is True:
                        mock.tokens.clear()
                    elif ctl.get("revoke_token"):
                        mock.tokens.discard(ctl["revoke_token"])
                    if ctl.get("add_token"):
                        mock.tokens.add(ctl["add_token"])
                    if "force_code" in ctl:
                        mock.force_code = ctl["force_code"]
                    return self._json(204)
                if self._authorized():
                    length = int(self.headers.get("Content-Length") or 0)
                    body = json.loads(self.rfile.read(length) or b"{}")
                    mock.handle(self, "POST", body)

        self.server = QuietServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.api_url = f"http://127.0.0.1:{self.server.server_address[1]}"
        return self.api_url

    def close(self):
        self.server.shutdown()
        self.server.server_close()

    # ---- 라우팅 ---------------------------------------------------------------------------

    def handle(self, h, method: str, body):
        parts = urlsplit(h.path)
        path = unquote(parts.path)
        query = parse_qs(parts.query)
        repo = f"/repos/{self.slug}"
        if method == "POST" and path == "/graphql":
            return self._graphql(h, body)
        if not path.startswith(repo):
            return h._json(404, {"message": "Not Found"})
        rest = path[len(repo):]
        if method == "GET" and rest == "":
            return h._json(200, {"full_name": self.slug, "default_branch": "main"})
        if method == "GET" and rest == "/actions/workflows":
            return h._json(200, {"total_count": len(WORKFLOW_TITLES),
                                 "workflows": [{"path": f".github/workflows/{w}", "name": t} for w, t in WORKFLOW_TITLES.items()]})
        if method == "GET" and rest == "/contents/data":
            return h._json(200, [{"type": "dir", "name": "links", "path": "data/links"}])
        if method == "GET" and rest.split("?")[0] == "/contents/admin/accounts.json":
            text = self._origin_file("admin/accounts.json")
            if text is None:
                return h._json(404, {"message": "Not Found"})
            return h._json(200, raw=text, ctype="application/vnd.github.raw+json; charset=utf-8")
        m = re.fullmatch(r"/contents/(data/links(?:/[^/]+)?)", rest)
        if method == "GET" and m:
            return self._contents(h, m.group(1))
        m = re.fullmatch(r"/actions/workflows/([\w.-]+)/dispatches", rest)
        if method == "POST" and m:
            return self._dispatch(h, m.group(1), body)
        m = re.fullmatch(r"/actions/workflows/([\w.-]+)/runs", rest)
        if method == "GET" and m:
            runs = [r for r in reversed(self.runs) if r["path"].endswith(m.group(1))]
            if query.get("event"):
                runs = [r for r in runs if r["event"] == query["event"][0]]
            return h._json(200, {"total_count": len(runs), "workflow_runs": runs[: int(query.get("per_page", ["30"])[0])]})
        m = re.fullmatch(r"/actions/runs/(\d+)", rest)
        if method == "GET" and m:
            run = next((r for r in self.runs if r["id"] == int(m.group(1))), None)
            return h._json(200, run) if run else h._json(404, {"message": "Not Found"})
        m = re.fullmatch(r"/actions/runs/(\d+)/jobs", rest)
        if method == "GET" and m:
            return h._json(200, {"jobs": self.jobs.get(int(m.group(1)), [])})
        m = re.fullmatch(r"/check-runs/(\d+)/annotations", rest)
        if method == "GET" and m:
            return h._json(200, self.annotations.get(int(m.group(1)), []))
        return h._json(404, {"message": "Not Found"})

    def _origin_file(self, path: str) -> str | None:
        proc = subprocess.run(["git", "--git-dir", str(self.origin), "show", f"main:{path}"],
                              capture_output=True, text=True, encoding="utf-8")
        return proc.stdout if proc.returncode == 0 else None

    def _origin_files(self) -> dict[str, str]:
        g = ["git", "--git-dir", str(self.origin)]
        ls = subprocess.run([*g, "ls-tree", "--name-only", "main", "data/links/"], capture_output=True, text=True, encoding="utf-8")
        out = {}
        for p in ls.stdout.split():
            if p.endswith(".json"):
                out[p] = subprocess.run([*g, "show", f"main:{p}"], capture_output=True, text=True, encoding="utf-8").stdout
        return out

    def _graphql(self, h, body):
        if not self.graphql_enabled:
            return h._json(200, {"errors": [{"message": "disabled for test"}]})
        files = self._origin_files()
        entries = [{"name": Path(p).name, "object": {"text": t}} for p, t in files.items()]
        return h._json(200, {"data": {"repository": {"object": {"entries": entries}}}})

    def _contents(self, h, path):
        files = self._origin_files()
        if path == "data/links":
            return h._json(200, [{"type": "file", "name": Path(p).name, "path": p} for p in files])
        if path in files:
            return h._json(200, raw=files[path], ctype="application/vnd.github.raw+json; charset=utf-8")
        return h._json(404, {"message": "Not Found"})

    # ---- 워크플로 실행 흉내 ----------------------------------------------------------------

    def _dispatch(self, h, workflow, body):
        if not self.can_dispatch:
            return h._json(403, {"message": "Resource not accessible by personal access token"})
        if workflow not in WORKFLOW_TITLES or body.get("ref") != "main":
            return h._json(422, {"message": "No ref found or workflow not found"})
        inputs = body.get("inputs") or {}
        self.dispatch_log.append({"workflow": workflow, "inputs": inputs})
        run_id = next(self._ids)
        title = WORKFLOW_TITLES[workflow]
        if workflow == "qr-create.yml":
            title += f" · {inputs.get('name', '')}"
        elif workflow == "qr-update.yml":
            title += f" · {inputs.get('code', '')}"
        if inputs.get("admin_request"):
            title += f" · {inputs['admin_request']}"
        run = {
            "id": run_id, "name": WORKFLOW_TITLES[workflow], "display_title": title, "event": "workflow_dispatch",
            "path": f".github/workflows/{workflow}", "status": "queued", "conclusion": None,
            "html_url": f"https://github.com/{self.slug}/actions/runs/{run_id}", "created_at": _now(),
        }
        self.runs.append(run)
        self.jobs[run_id] = []
        threading.Thread(target=self._execute, args=(workflow, inputs, run), daemon=True).start()
        return h._json(204)

    def _job(self, run_id, name, check_id):
        job = {"id": check_id, "name": name, "status": "in_progress", "conclusion": None,
               "check_run_url": f"{self.api_url}/repos/{self.slug}/check-runs/{check_id}"}
        self.jobs[run_id].append(job)
        return job

    def _env(self, run_id, inputs, workflow):
        env = {k: v for k, v in os.environ.items() if not k.startswith(("GITHUB_", "QR_"))}
        env.update({
            "PYTHONPATH": str(PROJECT), "PYTHONUTF8": "1", "GITHUB_ACTIONS": "true", "GITHUB_REF": "refs/heads/main",
            "GITHUB_RUN_ID": str(run_id), "GITHUB_ACTOR": "repo-owner", "GITHUB_REPOSITORY": self.slug,
            "GITHUB_SERVER_URL": "https://github.com", "QR_BASE_URL": self.base_url,
        })
        if workflow == "qr-create.yml":
            env["QR_INPUT_NAME"] = inputs.get("name", "")
        if workflow == "qr-update.yml":
            env["QR_INPUT_CODE"] = self.force_code or inputs.get("code", "")
            self.force_code = None
        if workflow == "account.yml":
            env["QR_INPUT_CHANGE"] = inputs.get("change", "")
        env["QR_INPUT_DESTINATION"] = inputs.get("destination", "")
        env["QR_INPUT_ADMIN_REQUEST"] = inputs.get("admin_request", "")
        return env

    def _execute(self, workflow, inputs, run):
        time.sleep(self.step_delay)
        run["status"] = "in_progress"
        apply = self._job(run["id"], APPLY_JOB[workflow], run["id"] * 10 + 1)
        env = self._env(run["id"], inputs, workflow)
        time.sleep(self.step_delay)
        cmd = COMMAND[workflow]
        checkout = Path(tempfile.mkdtemp(prefix=f"mock-run-{run['id']}-"))
        subprocess.run(["git", "clone", "--quiet", "-b", "main", str(self.origin), str(checkout)], check=True, capture_output=True)
        proc = subprocess.run([sys.executable, "-m", "qrtool", *cmd], cwd=checkout, env=env,
                              capture_output=True, text=True, encoding="utf-8")
        run["log"] = proc.stdout + proc.stderr
        notes = []
        for line in proc.stdout.splitlines():
            m = re.match(r"::(error|warning) title=([^:]*)::(.*)", line)
            if m:
                notes.append({"annotation_level": "failure" if m.group(1) == "error" else "warning",
                              "title": _unescape(m.group(2)), "message": _unescape(m.group(3))})
        if proc.returncode != 0:
            notes.append({"annotation_level": "failure", "title": "", "message": "Process completed with exit code 1."})
        self.annotations[apply["id"]] = notes
        apply.update(status="completed", conclusion="success" if proc.returncode == 0 else "failure")
        if proc.returncode != 0:
            run.update(status="completed", conclusion="failure")
            return
        deploy = self._job(run["id"], "공개 사이트 배포 / 빌드·배포", run["id"] * 10 + 2)
        time.sleep(self.step_delay)
        with self.lock:  # pages.yml의 concurrency(pages-deploy)처럼 배포는 하나씩, 항상 최신 main으로
            build_dir = Path(tempfile.mkdtemp(prefix="mock-build-"))
            subprocess.run(["git", "clone", "--quiet", "-b", "main", str(self.origin), str(build_dir)], check=True, capture_output=True)
            out = build_dir.parent / f"{build_dir.name}-site"
            b = subprocess.run([sys.executable, "-m", "qrtool", "--root", str(build_dir), "build", "--out", str(out),
                                "--repo", self.slug, "--api-url", self.api_url], env=env,
                               capture_output=True, text=True, encoding="utf-8")
            if b.returncode == 0:
                _replace_tree(out, self.site)
        deploy.update(status="completed", conclusion="success" if b.returncode == 0 else "failure")
        run.update(status="completed", conclusion="success" if b.returncode == 0 else "failure")


def _replace_tree(src: Path, dst: Path) -> None:
    import shutil

    for child in list(dst.iterdir()):
        shutil.rmtree(child) if child.is_dir() else child.unlink()
    for child in src.iterdir():
        (shutil.copytree if child.is_dir() else shutil.copy2)(child, dst / child.name)


# ---- 직접 실행: 브라우저로 눌러 보는 임시 환경 ------------------------------------------------------


def main():
    from qrtool import accounts
    from qrtool.devserver import serve_in_thread

    ap = argparse.ArgumentParser()
    ap.add_argument("--info", required=True, help="시험 계정·주소를 적을 파일")
    ap.add_argument("--port", type=int, default=8765)
    args = ap.parse_args()

    base = Path(tempfile.mkdtemp(prefix="qr-admin-demo-"))
    origin, work, site = base / "origin.git", base / "work", base / "site"
    site.mkdir()
    subprocess.run(["git", "init", "--quiet", "--bare", "-b", "main", str(origin)], check=True)
    subprocess.run(["git", "clone", "--quiet", str(origin), str(work)], check=True, capture_output=True)
    git = lambda *a: subprocess.run(["git", *a], cwd=work, check=True, capture_output=True)  # noqa: E731
    git("checkout", "--quiet", "-b", "main")
    (work / ".gitattributes").write_bytes((PROJECT / ".gitattributes").read_bytes())
    (work / "data" / "links").mkdir(parents=True)
    (work / "data" / "links" / ".gitkeep").write_text("")
    (work / "README.md").write_text("# 시험\n", encoding="utf-8")

    slug = "local-test/q"
    token = "github_pat_LOCALTEST_" + secrets.token_hex(16)
    password = accounts.generate_password()
    data = accounts.empty()
    data["accounts"]["tester"] = accounts.encrypt_token("tester", password, token)
    data["accounts"]["tester"]["created_at"] = _now()
    data["accounts"]["tester"]["token_expires"] = time.strftime("%Y-%m-%d", time.localtime(time.time() + 20 * 86400))
    accounts.save(work, data)
    for k, v in (("user.name", "test"), ("user.email", "test@localhost")):
        git("config", k, v)
    git("add", "-A")
    git("commit", "--quiet", "-m", "초기 상태")
    git("push", "--quiet", "origin", "main")

    server, host = serve_in_thread(site, "/q/", port=args.port)
    base_url = host + "/q"
    mock = MockGitHub(slug=slug, token=token, origin=origin, site=site, base_url=base_url)
    spare = "github_pat_LOCALSPARE_" + secrets.token_hex(16)  # 토큰 교체 시험용(이 모의 서버에서만 유효)
    mock.tokens.add(spare)
    api = mock.start()
    subprocess.run([sys.executable, "-m", "qrtool", "--root", str(work), "build", "--out", str(base / "_first"),
                    "--repo", slug, "--api-url", api, "--base-url", base_url], check=True, capture_output=True)
    _replace_tree(base / "_first", site)
    Path(args.info).write_text(
        json.dumps({"admin": f"{base_url}/admin/", "api": api, "id": "tester", "password": password, "origin": str(origin),
                    "old_token": token, "spare_token": spare},
                   ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    print(f"관리 페이지: {base_url}/admin/  (계정 정보: {args.info})", flush=True)
    try:
        while True:
            time.sleep(3600)
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
