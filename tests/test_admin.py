"""관리 페이지: 계정 암호화(파이썬↔브라우저 호환), 입력 검사 일치, 계정 도구, 사이트 빌드, 요청자 기록."""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from qrtool import accounts, site, validate
from qrtool.errors import UserError
from qrtool.render import Repo

PROJECT = Path(__file__).resolve().parent.parent
ADMIN = PROJECT / "admin"
NODE = shutil.which("node")
needs_node = pytest.mark.skipif(NODE is None, reason="node가 없어 브라우저 스크립트 검사를 건너뜀")
FAST_KDF = 100_000  # 시험 속도용(관리 페이지가 받아들이는 최솟값). 운영 파일은 600,000회.


def run_node(script: str, payload) -> object:
    """admin/*.js(ES 모듈)를 node에서 불러 실행하고 JSON 결과를 받는다."""
    proc = subprocess.run(
        [NODE, "--input-type=module", "-e", script],
        input=json.dumps(payload, ensure_ascii=False),
        capture_output=True,
        text=True,
        encoding="utf-8",
        cwd=ADMIN,
        timeout=120,
    )
    assert proc.returncode == 0, proc.stderr
    return json.loads(proc.stdout)


NODE_PRELUDE = """
import { pathToFileURL } from "node:url";
import { resolve } from "node:path";
const mod = (name) => import(pathToFileURL(resolve(name)).href);
let raw = ""; for await (const c of process.stdin) raw += c;
const input = JSON.parse(raw);
"""


def account_file(records: dict, iterations: int = FAST_KDF) -> dict:
    data = accounts.empty()
    data["kdf"]["iterations"] = iterations
    data["accounts"] = records
    return data


# ---- 암호화 -------------------------------------------------------------------------------


def test_python_roundtrip_and_wrong_password():
    rec = accounts.encrypt_token("hong", "k7Hm-x3Pq-9vRt-W2nc", "github_pat_ABC", FAST_KDF)
    assert accounts.decrypt_token("hong", "k7Hm-x3Pq-9vRt-W2nc", rec, FAST_KDF) == "github_pat_ABC"
    with pytest.raises(UserError):
        accounts.decrypt_token("hong", "k7Hm-x3Pq-9vRt-W2nC", rec, FAST_KDF)
    with pytest.raises(UserError):  # 다른 아이디로 옮겨 붙인 항목은 풀리지 않음
        accounts.decrypt_token("kim", "k7Hm-x3Pq-9vRt-W2nc", rec, FAST_KDF)
    # 같은 입력이라도 매번 salt·IV가 달라 암호문이 다르다
    assert accounts.encrypt_token("hong", "pw-pw-pw-pw-pw", "t", FAST_KDF)["ct"] != accounts.encrypt_token("hong", "pw-pw-pw-pw-pw", "t", FAST_KDF)["ct"]


@needs_node
def test_browser_vault_opens_python_records():
    pw = "한글도-되는-비밀번호 Ab3"  # NFC 정규화·공백·한글 포함
    token = "github_pat_11TEST_" + "x" * 70
    data = account_file(
        {
            "hong": accounts.encrypt_token("hong", pw, token, FAST_KDF),
            "kim": accounts.encrypt_token("kim", "다른비밀번호-1234", "github_pat_KIM", FAST_KDF),
        }
    )
    data["accounts"]["swapped"] = data["accounts"]["hong"]  # 다른 아이디 자리로 복사한 항목
    data["accounts"]["hong"]["token_expires"] = "2027-12-01"
    script = NODE_PRELUDE + """
const { unlock, LoginError } = await mod("vault.js");
const out = [];
for (const [id, pw] of input.tries) {
  try { const r = await unlock(input.file, id, pw); out.push({ ok: true, id: r.id, token: r.token, exp: r.tokenExpires }); }
  catch (e) { out.push({ ok: false, login: e instanceof LoginError }); }
}
console.log(JSON.stringify(out));
"""
    tries = [
        ["hong", pw],
        ["  HONG ", pw],  # 아이디 앞뒤 공백·대문자 허용
        ["hong", pw.replace("Ab3", "ab3")],
        ["swapped", pw],
        ["nobody", pw],
        ["hong", ""],
        ["__proto__", pw],
        ["kim", "다른비밀번호-1234"],
    ]
    res = run_node(script, {"file": data, "tries": tries})
    assert res[0] == {"ok": True, "id": "hong", "token": token, "exp": "2027-12-01"}
    assert res[1]["ok"] and res[1]["token"] == token
    for r in res[2:7]:
        assert r == {"ok": False, "login": True}
    assert res[7]["token"] == "github_pat_KIM"


@needs_node
def test_browser_vault_rejects_weak_iteration_count():
    data = account_file({"hong": accounts.encrypt_token("hong", "pw-pw-pw-pw-12", "t", 1000)}, iterations=1000)
    script = NODE_PRELUDE + """
const { unlock } = await mod("vault.js");
try { await unlock(input, "hong", "pw-pw-pw-pw-12"); console.log("true"); } catch { console.log("false"); }
"""
    assert run_node(script, data) is False


# ---- 입력 검사가 파이썬과 같은지 ---------------------------------------------------------------

URL_CASES = [
    "https://www.example.com/products",
    "  https://example.com/a?b=1#c  ",
    "HTTPS://EXAMPLE.COM/",
    "http://localhost:8080/x",
    "https://예시.한국/제품/안내서.pdf?쪽=3#목차",
    "https://example.com/%ED%95%9C%EA%B8%80",
    "https://[2001:db8::1]/a",
    "https://192.168.0.10/a",
    "https://example.com:443/",
    "www.example.com/페이지 1",
    "ftp://example.com/",
    "javascript:alert(1)",
    "https://example.com/a b",
    "https://example.com/<script>",
    'https://example.com/"x"',
    "https://example.com/​hidden",
    "https://user:pw@example.com/",
    "https://example/",
    "https://-bad-.com/",
    "https://999.1.1.1/",
    "https://01.2.3.4/",
    "https://example.com:0/",
    "https://example.com:99999/",
    "https://[zz::1]/",
    "https:///nohost",
    "",
    "https://example.com/" + "a" * 2000,
]

NAME_CASES = ["2027 KES 전시 패널 A", "  앞뒤   공백  ", "", "가" * 60, "가" * 61, "이름​", "탭\t포함"]


@needs_node
def test_browser_validation_matches_python():
    script = NODE_PRELUDE + """
const v = await mod("validate.js");
const run = (f, x) => { try { return { ok: true, value: f(x) }; } catch (e) { if (!(e instanceof v.InputError)) throw e; return { ok: false }; } };
console.log(JSON.stringify({
  urls: input.urls.map((u) => run(v.normalizeDestination, u)),
  names: input.names.map((n) => run(v.normalizeName, n)),
}));
"""
    res = run_node(script, {"urls": URL_CASES, "names": NAME_CASES})

    def py(f, x):
        try:
            return {"ok": True, "value": f(x)}
        except UserError:
            return {"ok": False}

    for url, js in zip(URL_CASES, res["urls"]):
        assert js == py(validate.normalize_destination, url), url
    for name, js in zip(NAME_CASES, res["names"]):
        assert js == py(validate.normalize_name, name), name


@needs_node
def test_browser_rejects_self_loop():
    script = NODE_PRELUDE + """
const v = await mod("validate.js");
console.log(JSON.stringify(input.map((u) => { try { v.rejectSelfLoop(u, "https://org.github.io/q/"); return true; } catch { return false; } })));
"""
    res = run_node(script, ["https://org.github.io/q/abc234/", "https://ORG.github.io/q", "https://org.github.io/qq/", "https://example.com/"])
    assert res == [False, False, True, True]


# ---- 화면 코드 안전 규칙 ----------------------------------------------------------------------


def test_admin_scripts_never_render_html_or_store_secrets():
    for js in ADMIN.glob("*.js"):
        text = js.read_text(encoding="utf-8")
        for bad in ("innerHTML", "outerHTML", "insertAdjacentHTML", "document.write", "eval(", "new Function",
                    "localStorage", "sessionStorage", "indexedDB", "document.cookie"):
            assert bad not in text, f"{js.name}: {bad}"
    html = (ADMIN / "index.html").read_text(encoding="utf-8")
    assert "<script>" not in html and "onclick=" not in html  # 인라인 스크립트 없음(CSP)
    assert "__API_ORIGIN__" in html


# ---- 계정 도구 ----------------------------------------------------------------------------


def cli(root: Path, *args: str, **env: str) -> subprocess.CompletedProcess:
    full = dict(os.environ)
    for k in list(full):
        if k.startswith(("GITHUB_", "QR_")):
            del full[k]
    full.update({"PYTHONPATH": str(PROJECT), "PYTHONUTF8": "1", **env})
    return subprocess.run(
        [sys.executable, "-m", "qrtool", "--root", str(root), *args],
        capture_output=True, text=True, encoding="utf-8", env=full, timeout=120,
    )


def test_account_cli_add_list_remove(tmp_path):
    token = "github_pat_TESTONLY_" + "a" * 40
    r = cli(tmp_path, "account", "add", "Hong", "--repo", "local-test/q", "--no-verify",
            QR_ADMIN_TOKEN=token, QR_ADMIN_PASSWORD="")
    assert r.returncode == 0, r.stderr
    pw = re.search(r"자동으로 만든 비밀번호:\s+(\S+)", r.stdout).group(1)
    assert re.fullmatch(r"(?:[A-Za-z2-9]{4}-){3}[A-Za-z2-9]{4}", pw)
    raw = (tmp_path / "admin" / "accounts.json").read_text(encoding="utf-8")
    assert token not in raw and pw not in raw
    data = json.loads(raw)
    assert list(data["accounts"]) == ["hong"] and data["kdf"]["iterations"] == accounts.KDF_ITERATIONS
    assert accounts.decrypt_token("hong", pw, data["accounts"]["hong"]) == token

    # 같은 아이디는 --replace 없이 덮어쓰지 않음
    r = cli(tmp_path, "account", "add", "hong", "--repo", "local-test/q", "--no-verify",
            QR_ADMIN_TOKEN=token, QR_ADMIN_PASSWORD="Another-Pass-2027")
    assert r.returncode == 1 and "이미 있는 아이디" in r.stderr
    r = cli(tmp_path, "account", "add", "hong", "--repo", "local-test/q", "--no-verify", "--replace",
            QR_ADMIN_TOKEN=token, QR_ADMIN_PASSWORD="Another-Pass-2027")
    assert r.returncode == 0, r.stderr
    assert "자동으로 만든" not in r.stdout

    r = cli(tmp_path, "account", "list")
    assert "hong" in r.stdout and token not in r.stdout
    r = cli(tmp_path, "account", "remove", "hong")
    assert r.returncode == 0 and "Revoke" in r.stdout
    assert json.loads((tmp_path / "admin" / "accounts.json").read_text(encoding="utf-8"))["accounts"] == {}


@pytest.mark.parametrize(
    "account_id, token, password, expect",
    [
        ("hong", "ghp_classicTOKEN", "Good-Pass-2027-x", "fine-grained"),
        ("hong", "github_pat_X", "short", "너무 짧습니다"),
        ("hong", "github_pat_X", "aaaaaaaaaaaaaaaa", "너무 단순합니다"),
        ("hong", "github_pat_X", "hong-hong-2027-pw", "너무 단순합니다"),
        ("홍길동", "github_pat_X", "Good-Pass-2027-x", "아이디 형식"),
        ("a", "github_pat_X", "Good-Pass-2027-x", "아이디 형식"),
    ],
)
def test_account_cli_rejects_bad_input(tmp_path, account_id, token, password, expect):
    r = cli(tmp_path, "account", "add", account_id, "--repo", "local-test/q", "--no-verify",
            QR_ADMIN_TOKEN=token, QR_ADMIN_PASSWORD=password)
    assert r.returncode == 1
    assert expect in r.stderr
    assert not (tmp_path / "admin" / "accounts.json").exists()


# ---- 사이트 빌드 --------------------------------------------------------------------------


def test_build_includes_admin_page(tmp_path):
    root = tmp_path / "repo"
    (root / "data" / "links").mkdir(parents=True)
    data = account_file({"hong": accounts.encrypt_token("hong", "Good-Pass-2027-x", "github_pat_X", FAST_KDF)})
    accounts.save(root, data)
    out = tmp_path / "site"
    site.build(root, out, base_url="https://org.github.io/q", repo=Repo("org/q"), api_url="https://api.github.com/")
    adm = out / "admin"
    assert sorted(p.name for p in adm.iterdir()) == sorted([*site.ADMIN_ASSETS, "accounts.json", "config.json"])
    html = (adm / "index.html").read_text(encoding="utf-8")
    assert "connect-src 'self' https://api.github.com;" in html and "__API_ORIGIN__" not in html
    # 캐시 대비: 화면 파일 주소에 내용 해시가 붙는다
    assert re.search(r'src="app\.js\?v=[0-9a-f]{10}"', html) and re.search(r'href="style\.css\?v=[0-9a-f]{10}"', html)
    app = (adm / "app.js").read_text(encoding="utf-8")
    for lib in ("vault.js", "validate.js", "github.js"):
        assert re.search(rf'from "\./{re.escape(lib)}\?v=[0-9a-f]{{10}}"', app), lib
    cfg = json.loads((adm / "config.json").read_text(encoding="utf-8"))
    assert cfg["repo"] == "org/q" and cfg["apiBase"] == "https://api.github.com"
    assert cfg["siteUrl"] == "https://org.github.io/q/" and cfg["workflows"]["create"] == "qr-create.yml"
    assert json.loads((adm / "accounts.json").read_text(encoding="utf-8")) == json.loads(
        (root / "admin" / "accounts.json").read_text(encoding="utf-8")
    )
    # 계정 파일이 없어도 빈 목록으로 만든다
    (root / "admin" / "accounts.json").unlink()
    site.build(root, out, base_url="https://org.github.io/q", repo=Repo("org/q"))
    assert json.loads((out / "admin" / "accounts.json").read_text(encoding="utf-8"))["accounts"] == {}
    # 저장소를 모르면 관리 페이지는 만들지 않는다
    site.build(root, out, base_url="https://org.github.io/q")
    assert not (out / "admin").exists()


def test_build_refuses_broken_account_file(tmp_path):
    root = tmp_path / "repo"
    (root / "data" / "links").mkdir(parents=True)
    (root / "admin").mkdir()
    (root / "admin" / "accounts.json").write_text('{"version": 9}', encoding="utf-8")
    with pytest.raises(UserError):
        site.build(root, tmp_path / "site", repo=Repo("org/q"))


# ---- 관리 페이지 요청자 기록 ------------------------------------------------------------------


@pytest.mark.parametrize(
    "raw, expect",
    [
        ("hong/abc123def456", "hong"),
        ("jh.kim/0123456789ab", "jh.kim"),
        ("", None),
        ("hong", None),
        ("Hong/abc123def456", None),
        ("hong/abc", None),
        ("hong/abc123def456\nmalicious", None),
        ("../x/abc123def456", None),
    ],
)
def test_admin_requester_parsing(monkeypatch, raw, expect):
    from qrtool import __main__ as main

    monkeypatch.setenv("QR_INPUT_ADMIN_REQUEST", raw)
    monkeypatch.setenv("GITHUB_ACTOR", "owner-account")
    assert main.admin_requester() == expect
    trailer = main.commit_trailer()
    if expect:
        assert f"요청자: {expect} (관리 페이지, GitHub 계정 owner-account)" in trailer
    else:
        assert "요청자: owner-account" in trailer


def test_workflows_take_admin_request_only_through_env():
    import yaml

    for name in ("qr-create.yml", "qr-update.yml"):
        wf = yaml.safe_load((PROJECT / ".github" / "workflows" / name).read_text(encoding="utf-8"))
        on = wf.get("on", wf.get(True))
        inp = on["workflow_dispatch"]["inputs"]["admin_request"]
        assert inp["required"] is False and inp["default"] == ""
        steps = next(iter(wf["jobs"].values()))["steps"]
        apply = next(s for s in steps if s.get("id") == "apply")
        assert apply["env"]["QR_INPUT_ADMIN_REQUEST"] == "${{ inputs.admin_request }}"
        assert wf["run-name"].endswith("inputs.admin_request) || '' }}")


# ---- 가짜 GitHub API로 관리 페이지와 같은 순서의 요청을 보내 본다 -----------------------------------


def _api(mock, method, path, body=None, retry=True):
    import urllib.request

    req = urllib.request.Request(
        mock.api_url + path,
        method=method,
        data=None if body is None else json.dumps(body).encode(),
        headers={"Authorization": f"Bearer {mock.token}", "Content-Type": "application/json"},
    )
    import time

    last = None
    for attempt in range(8 if retry else 1):  # 로컬 연결이 가끔 끊기는 PC 대비(읽기만 다시 시도)
        try:
            with urllib.request.urlopen(req, timeout=30) as r:
                raw = r.read()
                return json.loads(raw) if raw else None
        except OSError as e:
            last = e
            time.sleep(0.2 * (attempt + 1))
    raise last


def _dispatch(mock, workflow, inputs):
    """관리 페이지처럼: 응답을 못 받으면 실행이 생겼는지 먼저 보고, 없을 때만 다시 보낸다(중복 실행 방지)."""
    import time

    path = f"/repos/{mock.slug}/actions/workflows/{workflow}"
    for _ in range(5):
        try:
            return _api(mock, "POST", f"{path}/dispatches", {"ref": "main", "inputs": inputs}, retry=False)
        except OSError:
            time.sleep(1)
            runs = _api(mock, "GET", f"{path}/runs")["workflow_runs"]
            if any(r["display_title"].endswith(f" · {inputs['admin_request']}") for r in runs):
                return None
    raise AssertionError("요청을 보내지 못함")


def _wait_run(mock, workflow, marker, timeout=90):
    import time

    end = time.time() + timeout
    while time.time() < end:
        runs = _api(mock, "GET", f"/repos/{mock.slug}/actions/workflows/{workflow}/runs?event=workflow_dispatch")["workflow_runs"]
        run = next((r for r in runs if r["display_title"].endswith(f" · {marker}")), None)
        if run and run["status"] == "completed":
            return run
        time.sleep(0.5)
    raise AssertionError("실행이 끝나지 않음")


def test_admin_flow_through_mock_api(ws):
    from mock_github import MockGitHub

    from qrtool import store

    mock = MockGitHub(slug="local-test/q", token="github_pat_LOCAL", origin=ws.origin, site=ws.site,
                      base_url=ws.base_url, step_delay=0.05)
    mock.start()
    try:
        dest = "https://www.example.com/제품/안내서.pdf?쪽=3#목차"
        _dispatch(mock, "qr-create.yml", {"name": "관리 페이지 발급", "destination": dest, "admin_request": "hong/abc123def456"})
        run = _wait_run(mock, "qr-create.yml", "hong/abc123def456")
        assert run["conclusion"] == "success"
        entries = _api(mock, "POST", "/graphql", {})["data"]["repository"]["object"]["entries"]
        (made,) = [json.loads(e["object"]["text"]) for e in entries]
        assert made["destination"] == dest and made["created_run_id"] == run["id"]
        log = subprocess.run(["git", "--git-dir", str(ws.origin), "log", "-1", "--format=%B", "main"],
                             capture_output=True, text=True, encoding="utf-8").stdout
        assert "요청자: hong (관리 페이지, GitHub 계정 repo-owner)" in log
        assert (ws.site / made["code"] / "index.html").exists() and (ws.site / "admin" / "config.json").exists()

        # 잘못된 코드로 변경 → 실패하고 원인이 주석으로 남는다
        mock.force_code = "zzzzzz"
        _dispatch(mock, "qr-update.yml", {"code": made["code"], "destination": "https://example.com/b", "admin_request": "hong/0000aaaa1111"})
        run = _wait_run(mock, "qr-update.yml", "hong/0000aaaa1111")
        assert run["conclusion"] == "failure"
        assert len([d for d in mock.dispatch_log if d["workflow"] == "qr-update.yml"]) == 1  # 중복 실행 없음
        job = _api(mock, "GET", f"/repos/{mock.slug}/actions/runs/{run['id']}/jobs")["jobs"][0]
        notes = _api(mock, "GET", f"/repos/{mock.slug}/check-runs/{job['id']}/annotations")
        assert any(n["title"] == "목적지 변경 실패" and "zzzzzz" in n["message"] for n in notes)
        clone = ws.clone("check")
        assert store.load_all(clone)[made["code"]].destination == dest  # 데이터는 그대로
    finally:
        mock.close()


def test_verify_token_checks_dispatch_permission_without_running_anything(ws):
    from mock_github import MockGitHub

    mock = MockGitHub(slug="local-test/q", token="github_pat_LOCAL", origin=ws.origin, site=ws.site, base_url=ws.base_url)
    mock.start()
    try:
        assert accounts.verify_token("github_pat_LOCAL", "local-test/q", api_base=mock.api_url) is None
        assert mock.runs == []  # 확인용 요청은 없는 브랜치라 실행되지 않음
        with pytest.raises(UserError, match="저장소를 열 수 없습니다"):
            accounts.verify_token("github_pat_WRONG", "local-test/q", api_base=mock.api_url)
        mock.can_dispatch = False
        with pytest.raises(UserError, match="워크플로를 실행할 수 없습니다"):
            accounts.verify_token("github_pat_LOCAL", "local-test/q", api_base=mock.api_url)
    finally:
        mock.close()


# ---- 관리 페이지에서 하위 계정 관리(관리자) ----------------------------------------------------------

import base64 as _base64  # noqa: E402

KID = "0123456789abcdef"


def _rb(n: int) -> str:
    return _base64.b64encode(os.urandom(n)).decode()


def _rec(*, escrow=True, ct=58) -> dict:
    r = {"salt": _rb(16), "iv": _rb(12), "ct": _rb(ct)}
    if escrow:
        r["escrow"] = {"kid": KID, "iv": _rb(12), "ct": _rb(26)}
    return r


def _boss_file(root: Path, *, admin=False) -> dict:
    boss = accounts.encrypt_token("boss", "Boss-Pass-2027-x", "github_pat_BOSS", FAST_KDF)
    if admin:
        boss.update(role="admin", admin_key={"kid": KID, "iv": _rb(12), "ct": _rb(48)})
    data = account_file({"boss": boss})
    accounts.save(root, data)
    return data


def _apply(root: Path, change: dict) -> tuple[bool, str]:
    return accounts.apply_change(root, json.dumps(change))


def test_apply_change_account_lifecycle(tmp_path):
    _boss_file(tmp_path)
    key = {"kid": KID, "iv": _rb(12), "ct": _rb(48)}
    assert _apply(tmp_path, {"op": "admin-init", "id": "boss", "admin_key": key}) == (True, "관리 페이지 관리자 지정: boss")
    assert _apply(tmp_path, {"op": "admin-init", "id": "boss", "admin_key": key})[0] is False  # 같은 요청 다시 실행

    hong = {**_rec(), "token_expires": "2027-12-08"}
    assert _apply(tmp_path, {"op": "add", "id": "Hong", "record": hong}) == (True, "관리 페이지 계정 추가: hong")
    assert _apply(tmp_path, {"op": "add", "id": "hong", "record": hong})[0] is False  # 다시 실행해도 그대로
    data = accounts.load(tmp_path)
    assert data["accounts"]["hong"]["role"] == "member" and data["accounts"]["hong"]["escrow"] == hong["escrow"]
    assert data["accounts"]["boss"]["role"] == "admin" and data["accounts"]["boss"]["admin_key"] == key

    new_hong = _rec()
    assert _apply(tmp_path, {"op": "reset", "id": "hong", "record": new_hong})[0] is True
    data = accounts.load(tmp_path)
    assert data["accounts"]["hong"]["ct"] == new_hong["ct"] and "token_expires" not in data["accounts"]["hong"]
    assert data["accounts"]["hong"]["role"] == "member" and "created_at" in data["accounts"]["hong"]

    # 토큰 교체: 모든 계정을 한 번에. 역할·관리자 키는 그대로
    boss_new = {k: v for k, v in _rec(escrow=False).items()} | {"token_expires": "2028-12-01"}
    hong_new = _rec() | {"token_expires": "2028-12-01"}
    assert _apply(tmp_path, {"op": "rotate", "records": {"boss": boss_new, "hong": hong_new}})[0] is True
    data = accounts.load(tmp_path)
    assert data["accounts"]["boss"]["admin_key"] == key and data["accounts"]["boss"]["ct"] == boss_new["ct"]
    assert data["accounts"]["hong"]["escrow"] == hong_new["escrow"]
    assert {r["token_expires"] for r in data["accounts"].values()} == {"2028-12-01"}

    assert _apply(tmp_path, {"op": "remove", "id": "hong"}) == (True, "관리 페이지 계정 삭제: hong")
    assert _apply(tmp_path, {"op": "remove", "id": "hong"})[0] is False
    assert list(accounts.load(tmp_path)["accounts"]) == ["boss"]


def test_apply_change_admin_password_keeps_role_and_members(tmp_path):
    data = _boss_file(tmp_path, admin=True)
    member = {**_rec(), "role": "member", "created_at": "2026-12-09T10:00:00+09:00"}
    data["accounts"]["kim"] = member
    data["accounts"]["boss"]["token_expires"] = "2027-12-08"
    accounts.save(tmp_path, data)
    record = _rec(escrow=False) | {"token_expires": "2027-12-08"}
    key = {"kid": KID, "iv": _rb(12), "ct": _rb(48)}
    change = {"op": "admin-password", "id": "boss", "record": record, "admin_key": key}
    assert _apply(tmp_path, change) == (True, "관리 페이지 관리자 비밀번호 변경: boss")
    assert _apply(tmp_path, change)[0] is False  # 같은 요청을 다시 실행
    after = accounts.load(tmp_path)["accounts"]
    assert after["boss"]["role"] == "admin" and after["boss"]["admin_key"] == key
    assert {k: after["boss"][k] for k in ("salt", "iv", "ct", "token_expires")} == record
    assert after["kim"] == member  # 담당자 항목은 그대로


@pytest.mark.parametrize(
    "change, expect",
    [
        ("{not json", "JSON"),
        ({"op": "delete-all"}, "op는"),
        ({"op": "add", "id": "kim", "record": _rec(), "role": "admin"}, "add 요청 형식"),
        ({"op": "add", "id": "kim", "record": {**_rec(), "role": "admin"}}, "알 수 없는 값"),
        ({"op": "add", "id": "kim", "record": {**_rec(), "salt": _rb(8)}}, "salt 길이"),
        ({"op": "add", "id": "kim", "record": {**_rec(), "iv": "@@@"}}, "base64"),
        ({"op": "add", "id": "kim", "record": {**_rec(), "token_expires": "내년"}}, "token_expires"),
        ({"op": "add", "id": "kim", "record": {**_rec(), "escrow": {"kid": "XYZ", "iv": _rb(12), "ct": _rb(26)}}}, "kid"),
        ({"op": "add", "id": "홍길동", "record": _rec()}, "아이디 형식"),
        ({"op": "add", "id": "boss", "record": _rec()}, "이미 있는 아이디"),
        ({"op": "remove", "id": "boss"}, "관리자 계정은"),
        ({"op": "reset", "id": "boss", "record": _rec()}, "관리자 비밀번호는"),
        ({"op": "reset", "id": "nobody", "record": _rec()}, "없는 아이디"),
        ({"op": "admin-init", "id": "boss", "admin_key": {"kid": KID, "iv": _rb(12), "ct": _rb(48)}}, "이미 관리자"),
        ({"op": "admin-password", "id": "kim", "record": _rec(escrow=False),
          "admin_key": {"kid": KID, "iv": _rb(12), "ct": _rb(48)}}, "관리자 계정이 아닙니다"),
        ({"op": "admin-password", "id": "boss", "record": _rec(),
          "admin_key": {"kid": KID, "iv": _rb(12), "ct": _rb(48)}}, "escrow가 없어야"),
        ({"op": "admin-password", "id": "boss", "record": _rec(escrow=False),
          "admin_key": {"kid": "fedcba9876543210", "iv": _rb(12), "ct": _rb(48)}}, "관리자 키가 맞지 않습니다"),
        ({"op": "admin-password", "id": "boss", "record": _rec(escrow=False)}, "admin-password 요청 형식"),
        ({"op": "rotate", "records": {"boss": _rec(escrow=False)}}, "그사이 계정 목록"),
        ({"op": "rotate", "records": {"boss": _rec(escrow=False), "kim": _rec(), "lee": _rec()}}, "그사이 계정 목록"),
    ],
)
def test_apply_change_rejects_bad_or_unsafe_requests(tmp_path, change, expect):
    data = _boss_file(tmp_path, admin=True)
    data["accounts"]["kim"] = {**_rec(), "role": "member", "created_at": "2026-12-09T10:00:00+09:00"}
    accounts.save(tmp_path, data)
    before = (tmp_path / accounts.ACCOUNTS_FILE).read_bytes()
    raw = change if isinstance(change, str) else json.dumps(change, ensure_ascii=False)
    with pytest.raises(UserError) as err:
        accounts.apply_change(tmp_path, raw)
    assert expect in f"{err.value}"
    assert (tmp_path / accounts.ACCOUNTS_FILE).read_bytes() == before  # 실패하면 파일은 그대로


def test_apply_change_rejects_oversized_request(tmp_path):
    _boss_file(tmp_path)
    with pytest.raises(UserError, match="너무 깁니다"):
        accounts.apply_change(tmp_path, " " * (accounts.MAX_CHANGE + 1))


def test_account_apply_cli_records_requester(tmp_path):
    _boss_file(tmp_path)
    change = json.dumps({"op": "add", "id": "hong", "record": _rec()})
    r = cli(tmp_path, "account", "apply", "--no-git", QR_INPUT_CHANGE=change, QR_INPUT_ADMIN_REQUEST="boss/abc123def456")
    assert r.returncode == 0, r.stderr
    assert "관리 페이지 계정 추가: hong — 반영" in r.stdout
    assert "hong" in accounts.load(tmp_path)["accounts"]
    r = cli(tmp_path, "account", "list")
    assert "[계정 도구로 등록]" in r.stdout and "[담당자]" in r.stdout


@needs_node
def test_browser_admin_creates_members_and_rotates_token(tmp_path):
    """브라우저(vault.js)가 만든 관리자 키·하위 계정·토큰 교체를 서버(apply_change)가 받아 저장하고, 다시 풀리는지."""
    boss_pw, old, new = "Boss-Pass-2027-x", "github_pat_OLD_" + "o" * 40, "github_pat_NEW_" + "n" * 40
    data = account_file({"boss": accounts.encrypt_token("boss", boss_pw, old, FAST_KDF)})
    accounts.save(tmp_path, data)

    step1 = run_node(NODE_PRELUDE + """
const v = await mod("vault.js");
const me = await v.unlock(input.file, "boss", input.pw);
const admin = await v.createAdminKey(me.key, "boss");
const record = await v.sealToken(input.file, "hong", "Abcd123!", me.token);
record.escrow = await v.sealEscrow(admin, "hong", "Abcd123!");
console.log(JSON.stringify({ sealed: admin.sealed, record }));
""", {"file": data, "pw": boss_pw})
    assert _apply(tmp_path, {"op": "admin-init", "id": "boss", "admin_key": step1["sealed"]})[0]
    assert _apply(tmp_path, {"op": "add", "id": "hong", "record": step1["record"]})[0]
    data = accounts.load(tmp_path)
    assert accounts.decrypt_token("hong", "Abcd123!", data["accounts"]["hong"], FAST_KDF) == old

    step2 = run_node(NODE_PRELUDE + """
const v = await mod("vault.js");
const f = input.file;
const me = await v.unlock(f, "boss", input.pw);
const admin = await v.openAdminKey(me.key, "boss", f.accounts.boss.admin_key);
const shown = await v.openEscrow(admin, "hong", f.accounts.hong.escrow);
const moved = await v.openEscrow(admin, "kim", f.accounts.hong.escrow);        // 다른 아이디 자리로 옮기면 안 풀림
const wrongAdmin = await v.openAdminKey(me.key, "kim", f.accounts.boss.admin_key);
const hong = await v.unlock(f, "hong", shown);
const records = {
  boss: await v.resealToken(me.key, "boss", f.accounts.boss.salt, input.newToken),
  hong: { ...(await v.resealToken(await v.passwordKey(f, shown, f.accounts.hong.salt), "hong", f.accounts.hong.salt, input.newToken)),
          escrow: f.accounts.hong.escrow },
};
console.log(JSON.stringify({ shown, moved, wrongAdmin, hongToken: hong.token, records }));
""", {"file": data, "pw": boss_pw, "newToken": new})
    assert step2["shown"] == "Abcd123!" and step2["moved"] is None and step2["wrongAdmin"] is None
    assert step2["hongToken"] == old
    assert _apply(tmp_path, {"op": "rotate", "records": step2["records"]})[0]
    data = accounts.load(tmp_path)
    assert accounts.decrypt_token("boss", boss_pw, data["accounts"]["boss"], FAST_KDF) == new
    assert accounts.decrypt_token("hong", "Abcd123!", data["accounts"]["hong"], FAST_KDF) == new  # 비밀번호 그대로

    step3 = run_node(NODE_PRELUDE + """
const v = await mod("vault.js");
const f = input.file;
const me = await v.unlock(f, "boss", input.pw);
const admin = await v.openAdminKey(me.key, "boss", f.accounts.boss.admin_key);
console.log(JSON.stringify({ token: me.token, shown: await v.openEscrow(admin, "hong", f.accounts.hong.escrow) }));
""", {"file": data, "pw": boss_pw})
    assert step3 == {"token": new, "shown": "Abcd123!"}

    # 관리자 본인 비밀번호 변경: 같은 관리자 키를 새 비밀번호로 감싼다
    step4 = run_node(NODE_PRELUDE + """
const v = await mod("vault.js");
const f = input.file;
const me = await v.unlock(f, "boss", input.pw);
const salt = v.newSalt();
const newKey = await v.passwordKey(f, input.newPw, salt);
const record = { ...(await v.resealToken(newKey, "boss", salt, me.token)) };
const admin_key = await v.rewrapAdminKey(me.key, newKey, "boss", f.accounts.boss.admin_key);
console.log(JSON.stringify({ record, admin_key }));
""", {"file": data, "pw": boss_pw, "newPw": "New-Boss-9!x"})
    assert step4["admin_key"]["kid"] == data["accounts"]["boss"]["admin_key"]["kid"]
    assert _apply(tmp_path, {"op": "admin-password", "id": "boss", **step4})[0]
    data = accounts.load(tmp_path)
    assert accounts.decrypt_token("boss", "New-Boss-9!x", data["accounts"]["boss"], FAST_KDF) == new
    with pytest.raises(UserError):
        accounts.decrypt_token("boss", boss_pw, data["accounts"]["boss"], FAST_KDF)  # 예전 비밀번호는 안 됨
    step5 = run_node(NODE_PRELUDE + """
const v = await mod("vault.js");
const f = input.file;
const me = await v.unlock(f, "boss", "New-Boss-9!x");
const admin = await v.openAdminKey(me.key, "boss", f.accounts.boss.admin_key);
let old = "ok"; try { await v.unlock(f, "boss", input.pw); } catch { old = "rejected"; }
console.log(JSON.stringify({ shown: await v.openEscrow(admin, "hong", f.accounts.hong.escrow), old }));
""", {"file": data, "pw": boss_pw})
    assert step5 == {"shown": "Abcd123!", "old": "rejected"}


@needs_node
def test_member_password_rule_and_generator():
    res = run_node(NODE_PRELUDE + """
const { checkMemberPassword } = await mod("validate.js");
const { generatePassword } = await mod("vault.js");
const check = (p) => { try { checkMemberPassword(p); return "ok"; } catch (e) { return e.message; } };
const made = Array.from({ length: 500 }, () => generatePassword());
console.log(JSON.stringify({ cases: input.map(check), made: made.map(check), lens: [...new Set(made.map((p) => p.length))] }));
""", ["Abcd123!", "a1!a1!a1", "Abc12!", "abcdefgh", "abcd1234", "abcd!@#$", "1234!@#$", "비밀번호12!a", "ab cd12!x", "x" * 62 + "1!", "x" * 63 + "1!"])
    cases = res["cases"]
    assert cases[:2] == ["ok", "ok"]
    assert "8자 이상" in cases[2]
    assert all("각각 1개 이상" in c for c in cases[3:7])
    assert all("영문·숫자·특수문자만" in c for c in cases[7:9])
    assert cases[9] == "ok" and "64자 이하" in cases[10]
    assert set(res["made"]) == {"ok"} and res["lens"] == [10]


def test_account_workflow_takes_change_only_through_env():
    import yaml

    text = (PROJECT / ".github" / "workflows" / "account.yml").read_text(encoding="utf-8")
    wf = yaml.safe_load(text)
    on = wf.get("on", wf.get(True))
    assert set(on) == {"workflow_dispatch"}
    save = wf["jobs"]["save"]
    assert save["permissions"] == {"contents": "write"} and "배포" not in save["name"]
    apply = next(s for s in save["steps"] if s.get("id") == "apply")
    assert apply["env"]["QR_INPUT_CHANGE"] == "${{ inputs.change }}"
    assert apply["run"] == "python -m qrtool account apply"
    assert wf["jobs"]["deploy"]["uses"] == "./.github/workflows/pages.yml" and "배포" in wf["jobs"]["deploy"]["name"]
    # 모든 워크플로: 실행 명령(run)에 입력값을 직접 넣지 않는다
    for path in (PROJECT / ".github" / "workflows").glob("*.yml"):
        for job in (yaml.safe_load(path.read_text(encoding="utf-8")).get("jobs") or {}).values():
            for step in job.get("steps") or []:
                assert "${{ inputs" not in step.get("run", "") and "github.event.inputs" not in step.get("run", ""), path.name


def test_account_change_through_mock_api(ws):
    import urllib.request

    from mock_github import MockGitHub

    mock = MockGitHub(slug="local-test/q", token="github_pat_LOCAL", origin=ws.origin, site=ws.site,
                      base_url=ws.base_url, step_delay=0.05)
    mock.start()
    try:
        record = _rec()
        change = json.dumps({"op": "add", "id": "hong", "record": record})
        _dispatch(mock, "account.yml", {"change": change, "admin_request": "boss/acct00000001"})
        run = _wait_run(mock, "account.yml", "boss/acct00000001")
        assert run["conclusion"] == "success", run.get("log")
        log = subprocess.run(["git", "--git-dir", str(ws.origin), "log", "-1", "--format=%B%n%H", "main"],
                             capture_output=True, text=True, encoding="utf-8").stdout
        assert log.startswith("관리 페이지 계정 추가: hong") and "요청자: boss (관리 페이지" in log
        files = subprocess.run(["git", "--git-dir", str(ws.origin), "show", "--name-only", "--format=", "main"],
                               capture_output=True, text=True, encoding="utf-8").stdout.split()
        assert files == ["admin/accounts.json"]  # 계정 파일만 바뀜
        # 공개 저장소처럼 토큰 없이 최신 계정 파일을 읽을 수 있다(로그인 화면)
        for attempt in range(5):  # 로컬 연결이 가끔 끊기는 PC 대비
            try:
                with urllib.request.urlopen(mock.api_url + f"/repos/{mock.slug}/contents/admin/accounts.json?ref=main", timeout=30) as r:
                    public = json.loads(r.read())
                break
            except OSError:
                if attempt == 4:
                    raise
        assert public["accounts"]["hong"]["ct"] == record["ct"]
        assert json.loads((ws.site / "admin" / "accounts.json").read_text(encoding="utf-8"))["accounts"]["hong"]["role"] == "member"

        # 잘못된 요청은 실패하고 원인이 남는다
        _dispatch(mock, "account.yml", {"change": json.dumps({"op": "remove", "id": "nobody!"}), "admin_request": "boss/acct00000002"})
        run = _wait_run(mock, "account.yml", "boss/acct00000002")
        assert run["conclusion"] == "failure"
        job = _api(mock, "GET", f"/repos/{mock.slug}/actions/runs/{run['id']}/jobs")["jobs"][0]
        notes = _api(mock, "GET", f"/repos/{mock.slug}/check-runs/{job['id']}/annotations")
        assert any(n["title"] == "관리 페이지 계정 실패" and "아이디 형식" in n["message"] for n in notes), notes
    finally:
        mock.close()
