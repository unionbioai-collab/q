"""Pages 사이트: 저장소 이름이 들어간 경로, 404, 안전한 출력, 데이터·생성물 일치 검사."""

from __future__ import annotations

import json
import re
from pathlib import Path

import pytest
from conftest import TEST_REPO, Workspace, browser_open, find_browser
from helpers import assert_lands_on, create, entry, run_action

from qrtool import ops, pagecheck, render, site, store
from qrtool.errors import UserError


@pytest.mark.parametrize("base_path", ["/q/", "/print-qr-links/"])
def test_project_path_with_repo_name(tmp_path, dest, base_path):
    ws = Workspace(tmp_path, base_path)
    try:
        code = create(ws, "경로 테스트", f"{dest.url}/경로?a=1#b").code
        ws.build()
        e = entry(ws, code)
        assert e.short_url == f"{ws.base_url}/{code}/" and base_path in e.short_url
        assert_lands_on(e.short_url, f"{dest.url}/경로?a=1#b", dest)

        # 끝의 / 없이 열면 Pages처럼 /가 붙은 주소로 보낸다
        no_slash = e.short_url.rstrip("/")
        status, body, _ = pagecheck.fetch(no_slash)
        assert status == 200 and pagecheck.parse(body.decode()).link == f"{dest.url}/경로?a=1#b"

        status, body, _ = pagecheck.fetch(f"{ws.base_url}/zzzzzz/")
        assert status == 404 and "등록되지 않았거나" in body.decode()
        status, body, _ = pagecheck.fetch(f"{ws.base_url}/")
        assert status == 200 and "인쇄물 QR" in body.decode()
        assert json.dumps(base_path) in (ws.site / "404.html").read_text(encoding="utf-8")

        if find_browser():  # 대문자로 입력한 주소도 404 페이지가 소문자 주소로 보내 준다
            dom = browser_open(f"{ws.base_url}/{code.upper()}")
            assert "DEST-PAGE" in dom
    finally:
        ws.close()


HOSTILE_NAME = "<img src=x onerror=alert(1)> | 패널 & \"따옴표\" ::error::x"
TRICKY_DEST_PATH = "/a?x=1&y='q'&z=%3Cb%3E#frag'x"


def test_user_input_is_escaped_everywhere(ws, dest):
    d = dest.url + TRICKY_DEST_PATH
    r = create(ws, HOSTILE_NAME, d)
    ws.build()
    e = entry(ws, r.code)
    assert e.name == HOSTILE_NAME and e.destination == d

    page = (ws.site / e.code / "index.html").read_text(encoding="utf-8")
    assert "<img" not in page and "'q'&z" not in page
    assert pagecheck.parse(page).all_equal(d)

    readme = (ws.work / "README.md").read_text(encoding="utf-8")
    assert "<img" not in readme
    assert render.esc(HOSTILE_NAME) in readme
    assert render.esc(d) in readme
    assert "<img" not in r.summary and render.esc(HOSTILE_NAME) in r.summary

    js = render.js_string("</script><script>alert(1)</script> ")
    assert "<" not in js and ">" not in js and json.loads(js) == "</script><script>alert(1)</script> "


def test_readme_is_generated_only_from_data(ws, dest):
    create(ws, "README 생성", f"{dest.url}/r")
    text = (ws.work / "README.md").read_text(encoding="utf-8")
    assert text == render.readme(store.load_all(ws.work), TEST_REPO)
    assert f"https://github.com/{TEST_REPO.slug}/actions/workflows/qr-create.yml" in text
    assert f"https://github.com/{TEST_REPO.slug}/actions/workflows/qr-update.yml" in text
    assert "공개 저장소입니다" in text
    site.check(ws.work, repo=TEST_REPO)

    (ws.work / "README.md").write_text(text.replace("README 생성", "손으로 고침"), encoding="utf-8")
    with pytest.raises(UserError, match="README"):
        site.check(ws.work, repo=TEST_REPO)
    r = ws.run("sync")
    assert r.returncode == 0, r.stderr
    assert (ws.work / "README.md").read_text(encoding="utf-8") == text


def test_redeploy_steps_work_on_brand_new_repository(ws):
    """처음 만든 저장소(QR 0개, qr/ 폴더 없음)에서 사이트 재배포의 검사·README 맞추기·빌드가 된다."""
    assert not (ws.work / "qr").exists()
    r = ws.run("check", "--decode")
    assert r.returncode == 0, r.stderr
    r = ws.run("sync")
    assert r.returncode == 0, r.stderr + r.stdout
    readme_text = (ws.work / "README.md").read_text(encoding="utf-8")
    assert "아직 발급한 QR이 없습니다" in readme_text
    r = ws.run("sync")  # 두 번째는 바꿀 것이 없음
    assert r.returncode == 0 and "이미 최신" in r.stdout
    ws.build()
    status, body, _ = pagecheck.fetch(f"{ws.base_url}/")
    assert status == 200


def test_check_detects_tampered_or_missing_files(ws, dest):
    code = create(ws, "변조 검사", f"{dest.url}/t").code
    png = entry(ws, code).png_path(ws.work)
    original = png.read_bytes()
    png.write_bytes(original + b"x")
    with pytest.raises(UserError, match="원본과 다릅니다"):
        site.check(ws.work)
    png.write_bytes(original)
    (ws.work / "qr" / "abcdef.png").write_bytes(original)
    with pytest.raises(UserError, match="관리 데이터가 없는"):
        site.check(ws.work)
    (ws.work / "qr" / "abcdef.png").unlink()
    png.unlink()
    with pytest.raises(UserError, match="없습니다"):
        site.check(ws.work)
    # 검사에 실패하면 빌드도 하지 않는다(기존 배포 유지)
    r = ws.run("build", "--out", str(ws.base / "never"))
    assert r.returncode == 1 and not (ws.base / "never").exists()


def test_build_refuses_to_overwrite_repository(ws):
    with pytest.raises(ValueError):
        site.build(ws.work, ws.work)
    with pytest.raises(ValueError):
        site.build(ws.work, ws.work.parent)


def test_destination_cannot_point_back_into_qr_site(ws, dest):
    code = create(ws, "순환 방지", f"{dest.url}/x").code
    for loop in (entry(ws, code).short_url, f"{ws.base_url}/", f"{ws.base_url}/bbbbbb/"):
        r = run_action(ws, "update", code=code, destination=loop)
        assert r.returncode == 1 and "단축주소를 지정할 수 없습니다" in r.summary


def test_base_url_must_be_https_outside_local_testing():
    assert ops.normalize_base_url("https://org.github.io/q/") == "https://org.github.io/q"
    assert ops.normalize_base_url("http://127.0.0.1:8000/q") == "http://127.0.0.1:8000/q"
    for bad in ("", "http://org.github.io/q", "https://org.github.io/q?x=1", "ftp://org.github.io/q"):
        with pytest.raises(UserError):
            ops.normalize_base_url(bad)


def test_short_url_mismatch_with_current_site_is_warned(ws, dest):
    create(ws, "주소 바뀜", f"{dest.url}/x")
    _, warnings = site.build(ws.work, ws.base / "other", base_url="https://elsewhere.example/q")
    assert warnings and "연결되지 않을 수 있습니다" in warnings[0]


def test_workflows_never_put_inputs_into_shell():
    """워크플로의 run: 셸 명령에는 ${{ }} 표현식이 하나도 없다(입력값은 env로만 전달)."""
    import yaml

    wf_dir = Path(__file__).resolve().parents[1] / ".github" / "workflows"
    files = sorted(wf_dir.glob("*.yml"))
    assert len(files) == 6  # 발급·변경·재배포·배포(내부)·검사·관리 페이지 계정
    runs = 0
    for wf in files:
        doc = yaml.safe_load(wf.read_text(encoding="utf-8"))
        for job_name, job in doc["jobs"].items():
            for step in job.get("steps", []):
                if "run" in step:
                    runs += 1
                    assert "${{" not in step["run"], f"{wf.name}/{job_name}: run에 표현식이 직접 들어감"
                for key, value in (step.get("env") or {}).items():
                    assert isinstance(value, str)
    assert runs >= 10
    create = yaml.safe_load((wf_dir / "qr-create.yml").read_text(encoding="utf-8"))
    trigger = create.get(True) or create.get("on")
    assert list(trigger) == ["workflow_dispatch"]  # 수동 실행 전용(쓰기 권한자만 실행 가능)
