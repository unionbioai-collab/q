"""요구사항 문서의 '완료 검수' 4개 항목을 로컬에서 그대로 재현한다.

- 운영과 같은 구조: 원격 저장소(bare) ← 작업 클론, /q/ 경로 아래 사이트 서버
- 입력은 워크플로처럼 환경변수로만 넘기고, 결과는 실행 요약 파일로 확인
- 목적지 A·B는 로컬 목적지 서버 주소(한글 경로·쿼리·# 포함)
"""

from __future__ import annotations

import re
import shutil
import subprocess

from conftest import git
from helpers import assert_lands_on, create, entry, run_action, update

from qrtool import pagecheck, qrimage


def dest_a(dest):
    return f"{dest.url}/전시/사전등록?행사=KES2027&utm_source=panel#신청"


def dest_b(dest):
    return f"{dest.url}/제품/소개.pdf?v=2&lang=ko#page=3"


def test_1_issue_and_decode_images(ws, dest):
    """테스트 주소 A를 등록하고 최초 PNG를 디코딩하면 A가 아니라 고정 단축주소가 나온다. SVG도 같다."""
    a = dest_a(dest)
    r = create(ws, "검수1 전시 패널", a)
    e = entry(ws, r.code)

    assert re.fullmatch(r"[2-9b-df-hj-np-tv-xz]{6}", e.code)
    assert e.short_url == f"{ws.base_url}/{e.code}/"
    png = e.png_path(ws.work).read_bytes()
    svg = e.svg_path(ws.work).read_bytes()
    assert qrimage.decode_png(png) == [e.short_url]
    assert qrimage.decode_svg(svg) == [e.short_url]
    assert e.short_url != a and a not in qrimage.decode_png(png)

    # 원격 저장소에 저장됐고, README와 실행 요약에 결과가 한국어로 나온다
    assert ws.origin_head() == git(ws.work, "rev-parse", "HEAD")
    readme = (ws.work / "README.md").read_text(encoding="utf-8")
    assert e.code in readme and e.short_url in readme
    assert "새 QR 발급 완료" in r.summary and e.short_url in r.summary and e.code in r.summary


def test_2_change_destination_after_printing(ws, dest):
    """보관해 둔 최초 PNG가 목적지 변경 후에도 같은 단축주소를 담고, 그 주소가 B로 이동한다."""
    a, b = dest_a(dest), dest_b(dest)
    code = create(ws, "검수2 브로셔", a).code
    e = entry(ws, code)
    archived = ws.base / "보관용_최초_PNG.png"
    shutil.copyfile(e.png_path(ws.work), archived)  # 인쇄용으로 받아 둔 파일
    ws.build()

    short_url = qrimage.decode_png(archived.read_bytes())[0]
    assert short_url == e.short_url
    assert_lands_on(short_url, a, dest)

    r = update(ws, code, b)
    assert r.returncode == 0, r.stderr
    assert "목적지 변경 완료" in r.summary
    ws.build()

    # 보관해 둔 동일한 PNG를 다시 디코딩
    assert qrimage.decode_png(archived.read_bytes()) == [short_url]
    assert archived.read_bytes() == entry(ws, code).png_path(ws.work).read_bytes(), "QR 원본 파일이 바뀜"
    methods = assert_lands_on(short_url, b, dest)
    print("확인 방법:", ", ".join(methods))

    # 이전 목적지는 Git 이력으로 확인할 수 있다
    log = git(ws.work, "log", "--format=%s", "--", f"data/links/{code}.json").splitlines()
    assert log[0].startswith("목적지 변경:") and log[1].startswith("QR 발급:")
    old = git(ws.work, "show", f"HEAD~1:data/links/{code}.json")
    assert a in old and b not in old


def test_3_each_print_is_independent(ws, dest):
    """같은 A를 가리키는 QR 두 개 중 하나만 B로 바꾸면 나머지는 여전히 A."""
    a, b = dest_a(dest), dest_b(dest)
    first = create(ws, "검수3 패널 왼쪽", a)
    second = create(ws, "검수3 패널 오른쪽", a)
    assert first.code != second.code
    assert "같은 목적지를 여는 QR이 이미 있지만" in second.summary

    assert update(ws, first.code, b).returncode == 0
    ws.build()
    assert_lands_on(entry(ws, first.code).short_url, b, dest)
    assert_lands_on(entry(ws, second.code).short_url, a, dest)
    assert entry(ws, second.code).destination == a


def _snapshot(ws):
    files = sorted(p.relative_to(ws.work).as_posix() for p in (ws.work / "data").rglob("*") if p.is_file())
    return ws.origin_head(), {f: (ws.work / f).read_bytes() for f in files}, (ws.work / "README.md").read_bytes()


def test_4_errors_change_nothing_and_list_links_download(ws, dest):
    a = dest_a(dest)
    code = create(ws, "검수4 카탈로그", a).code
    before = _snapshot(ws)

    for bad in ["www.example.com/page", "javascript:alert(1)", "https://exa mple.com", "ftp://example.com/x"]:
        r = run_action(ws, "create", name="잘못된 URL", destination=bad)
        assert r.returncode == 1, bad
        assert "목적지 주소가 올바르지 않습니다" in r.summary and "원인" in r.summary and "다시 하는 방법" in r.summary
        r = run_action(ws, "update", code=code, destination=bad)
        assert r.returncode == 1, bad
        assert _snapshot(ws) == before, f"잘못된 URL({bad}) 때문에 데이터가 바뀜"

    r = update(ws, "zzzzzz", dest_b(dest))
    assert r.returncode == 1
    assert "등록되지 않은 코드입니다" in r.summary and "zzzzzz" in r.summary
    assert _snapshot(ws) == before
    assert git(ws.work, "status", "--porcelain") == ""

    # README 목록의 두 파일 링크에서 유효한 SVG·PNG를 받는다
    ws.build()
    readme = (ws.work / "README.md").read_text(encoding="utf-8")
    links = dict((text, href) for href, text in re.findall(r'<a href="([^"]+)">(SVG|PNG)</a>', readme))
    assert set(links) == {"SVG", "PNG"}
    e = entry(ws, code)
    status, svg, ctype = pagecheck.fetch(links["SVG"])
    assert status == 200 and ctype.startswith("image/svg+xml")
    assert svg == e.svg_path(ws.work).read_bytes() and qrimage.decode_svg(svg) == [e.short_url]
    status, png, ctype = pagecheck.fetch(links["PNG"])
    assert status == 200 and ctype == "image/png"
    assert png == e.png_path(ws.work).read_bytes() and qrimage.decode_png(png) == [e.short_url]


def test_full_check_passes_on_fresh_clone(ws, dest):
    create(ws, "검수 데이터 일관성", dest_a(dest))
    fresh = ws.clone("fresh")
    r = ws.run("check", "--decode", "--readme", "--repo", "local-test/q", cwd=fresh)
    assert r.returncode == 0, r.stderr + r.stdout
    assert "디코딩 포함" in r.stdout
    out = subprocess.run(["git", "status", "--porcelain"], cwd=fresh, capture_output=True, text=True).stdout
    assert out == ""
