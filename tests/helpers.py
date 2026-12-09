from __future__ import annotations

import uuid
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import unquote

from conftest import Workspace, browser_open, find_browser

from qrtool import pagecheck, store


def _outputs(path: Path) -> dict[str, str]:
    if not path.exists():
        return {}
    return dict(line.split("=", 1) for line in path.read_text(encoding="utf-8").splitlines() if "=" in line)


class Run:
    def __init__(self, proc, outputs, summary):
        self.proc = proc
        self.returncode = proc.returncode
        self.stdout = proc.stdout
        self.stderr = proc.stderr
        self.outputs = outputs
        self.summary = summary

    @property
    def code(self) -> str:
        return self.outputs["code"]


def run_action(ws: Workspace, cmd: str, *, cwd: Path | None = None, run_id: int | None = None, **inputs: str) -> Run:
    """워크플로와 같은 방식(환경변수 입력, 실행 요약·출력 파일)으로 create/update를 실행."""
    tag = uuid.uuid4().hex
    out, summ = ws.base / f"out-{tag}.txt", ws.base / f"summary-{tag}.md"
    env = {"GITHUB_OUTPUT": str(out), "GITHUB_STEP_SUMMARY": str(summ)}
    for k, v in inputs.items():
        env[f"QR_INPUT_{k.upper()}"] = v
    if run_id is not None:
        env["GITHUB_RUN_ID"] = str(run_id)
    proc = ws.run(cmd, cwd=cwd, **env)
    return Run(proc, _outputs(out), summ.read_text(encoding="utf-8") if summ.exists() else "")


def create(ws: Workspace, name: str, destination: str, **kw) -> Run:
    r = run_action(ws, "create", name=name, destination=destination, **kw)
    assert r.returncode == 0, r.stderr + r.stdout
    return r


def update(ws: Workspace, code: str, destination: str, **kw) -> Run:
    return run_action(ws, "update", code=code, destination=destination, **kw)


def entry(ws: Workspace, code: str, root: Path | None = None) -> store.Entry:
    return store.load_all(root or ws.work)[code]


def served_targets(url: str) -> pagecheck.Targets:
    status, body, ctype = pagecheck.fetch(url)
    assert status == 200, f"{url} → HTTP {status}"
    assert ctype.startswith("text/html")
    return pagecheck.parse(body.decode("utf-8"))


class _Dom(HTMLParser):
    def __init__(self):
        super().__init__()
        self.href = None
        self.marker = False

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        if a.get("id") == "m":
            self.marker = True
            self.href = a.get("data-href")


def assert_lands_on(short_url: str, destination: str, dest_server) -> list[str]:
    """단축주소를 열면 destination에 도착하는지 확인. 확인 방법 목록을 돌려준다."""
    methods = []
    t = served_targets(short_url)
    assert t.all_equal(destination), f"이동 대상 불일치: {t} != {destination}"
    methods.append("HTML(즉시 이동·meta refresh·바로 열기 링크)")
    if find_browser():
        dom = _Dom()
        dom.feed(browser_open(short_url))
        assert dom.marker, "브라우저가 목적지 페이지에 도착하지 못함"
        assert unquote(dom.href) == destination, f"브라우저 최종 주소 불일치: {unquote(dom.href)}"
        methods.append("헤드리스 브라우저(JavaScript 켬)")
        before = len(dest_server.requests)
        dom2 = _Dom()
        dom2.feed(browser_open(short_url, javascript=False))
        assert dom2.marker, "JavaScript 없이 meta refresh로 이동하지 못함"
        expected_path = destination.split("://", 1)[1].split("/", 1)[1].split("#", 1)[0]
        assert any(unquote(p).lstrip("/") == expected_path for p in dest_server.requests[before:])
        methods.append("헤드리스 브라우저(JavaScript 끔)")
    return methods
