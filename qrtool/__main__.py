"""명령줄 진입점: python -m qrtool <명령>

워크플로에서는 사용자 입력을 명령줄에 넣지 않고 환경변수(QR_INPUT_*)로만 넘긴다.
"""

from __future__ import annotations

import argparse
import os
import re
import subprocess
import sys
import time
import traceback
from pathlib import Path

from . import gha, gitsync, ops, pagecheck, qrimage, site, store
from .errors import UserError
from .render import Repo, entry_summary, esc

TITLES = {
    "create": "새 QR 발급",
    "update": "목적지 변경",
    "build": "사이트 빌드",
    "check": "데이터 검사",
    "readme": "README 생성",
    "sync": "README 목록 맞추기",
    "verify-public": "공개 주소 확인",
    "serve": "로컬 서버",
}


# ---- 공통 -----------------------------------------------------------------------------------


def _env(name: str) -> str | None:
    value = os.environ.get(name)
    return value if value is not None else None


def detect_repo(arg: str | None, root: Path) -> Repo | None:
    slug = arg or os.environ.get("GITHUB_REPOSITORY")
    if not slug:
        try:
            url = subprocess.run(
                ["git", "remote", "get-url", "origin"], cwd=root, capture_output=True, text=True, check=True
            ).stdout.strip()
        except (subprocess.CalledProcessError, FileNotFoundError):
            url = ""
        m = re.search(r"github\.com[:/]([^/]+/[^/]+?)(?:\.git)?/?$", url)
        slug = m.group(1) if m else None
    if not slug:
        return None
    return Repo(slug=slug, server_url=os.environ.get("GITHUB_SERVER_URL", "https://github.com"))


def require_repo(arg: str | None, root: Path) -> Repo:
    repo = detect_repo(arg, root)
    if repo is None:
        raise UserError(
            "저장소 이름을 알 수 없습니다",
            "README 링크를 만들려면 저장소 이름(owner/name)이 필요합니다.",
            "--repo owner/name 옵션을 주거나 origin 원격 저장소를 설정하세요.",
        )
    return repo


def require_main_branch() -> None:
    ref = os.environ.get("GITHUB_REF", "")
    if gha.in_actions() and ref and ref != "refs/heads/main":
        raise UserError(
            "main 브랜치에서만 실행할 수 있습니다",
            f"이 실행은 '{ref}'에서 시작됐습니다.",
            "Run workflow 창의 **Use workflow from**을 `main`으로 두고 다시 실행하세요.",
        )


def commit_trailer() -> str:
    lines = []
    actor = os.environ.get("GITHUB_ACTOR")
    if actor:
        lines.append(f"요청자: {actor}")
    url = gha.run_url()
    if url:
        lines.append(f"실행: {url}")
    return ("\n\n" + "\n".join(lines)) if lines else ""


def _notes_md(notes: list[str]) -> str:
    return "".join(f"<p>ℹ️ {esc(n)}</p>\n" for n in notes)


# ---- 명령 -----------------------------------------------------------------------------------


def cmd_create(args) -> int:
    root = Path(args.root)
    require_main_branch()
    repo = require_repo(args.repo, root)
    name = args.name if args.name is not None else _env("QR_INPUT_NAME")
    dest = args.destination if args.destination is not None else _env("QR_INPUT_DESTINATION")
    base = args.base_url or _env("QR_BASE_URL")
    rid = gha.run_id()

    def apply():
        return ops.create(root, name, dest, base_url=base, repo=repo, run_id=rid)

    def message(r: ops.Result):
        return f"QR 발급: {r.entry.code} {r.entry.name}{commit_trailer()}" if r.changed else None

    result, sha = (apply(), None) if args.no_git else gitsync.transaction(root, apply, message)
    e = result.entry
    print(f"발급 완료: 코드 {e.code}, 단축주소 {e.short_url}, 목적지 {e.destination}")
    for n in result.notes:
        print(f"참고: {n}")
    gha.output("code", e.code)
    gha.output("changed", "true" if result.changed else "false")
    gha.summary(
        "## ✅ 새 QR 발급 완료\n\n"
        + entry_summary(e, repo)
        + "\n\n"
        + _notes_md(result.notes)
        + "\n**다음 단계**\n\n"
        "1. 이 실행의 **공개 사이트 배포** 작업이 끝나면(보통 1~3분) 단축주소가 목적지로 이동합니다. 아래 '공개 주소 확인' 결과를 보세요.\n"
        "2. 위의 SVG(브로셔 편집용) 또는 PNG(문서용) 링크를 열어 저장합니다. 같은 파일은 README 목록에서도 언제든 받을 수 있습니다.\n"
        "3. **초도 인쇄 전에** 실제 인쇄 크기로 출력해 휴대폰 카메라로 스캔해 보세요.\n"
    )
    return 0


def cmd_update(args) -> int:
    root = Path(args.root)
    require_main_branch()
    repo = require_repo(args.repo, root)
    code = args.code if args.code is not None else _env("QR_INPUT_CODE")
    dest = args.destination if args.destination is not None else _env("QR_INPUT_DESTINATION")
    base = args.base_url or _env("QR_BASE_URL")
    rid = gha.run_id()

    def apply():
        return ops.update(root, code, dest, base_url=base, repo=repo, run_id=rid)

    def message(r: ops.Result):
        return f"목적지 변경: {r.entry.code} {r.entry.name}{commit_trailer()}" if r.changed else None

    result, sha = (apply(), None) if args.no_git else gitsync.transaction(root, apply, message)
    e = result.entry
    print(f"목적지 변경 {'완료' if result.changed else '없음'}: 코드 {e.code}, 현재 목적지 {e.destination}")
    gha.output("code", e.code)
    gha.output("changed", "true" if result.changed else "false")
    gha.summary(
        ("## ✅ 목적지 변경 완료\n\n" if result.changed else "## ✅ 바꿀 내용 없음\n\n")
        + entry_summary(e, repo, previous=result.previous if result.changed else None)
        + "\n\n"
        + _notes_md(result.notes)
        + "\n**알아 둘 점**\n\n"
        "- 이미 인쇄한 QR과 처음 받은 QR 파일은 그대로 쓰면 됩니다. QR 안의 단축주소는 바뀌지 않습니다.\n"
        "- 이 실행의 **공개 사이트 배포**가 끝나야 새 목적지로 이동합니다(보통 1~3분). "
        "휴대폰 브라우저 캐시 때문에 최대 10분 정도 이전 목적지가 열릴 수 있습니다.\n"
    )
    return 0


def cmd_readme(args) -> int:
    root = Path(args.root)
    repo = require_repo(args.repo, root)
    if args.check:
        site.check(root, repo=repo)
        print("README가 관리 데이터와 일치합니다.")
    else:
        ops.write_readme(root, repo)
        print("README를 다시 만들었습니다.")
    return 0


def cmd_check(args) -> int:
    root = Path(args.root)
    repo = detect_repo(args.repo, root) if args.readme else None
    if args.readme and repo is None:
        repo = require_repo(args.repo, root)
    entries = site.check(root, repo=repo, decode=args.decode)
    print(f"데이터 검사 통과: QR {len(entries)}개" + (" (SVG·PNG 디코딩 포함)" if args.decode else ""))
    return 0


def cmd_build(args) -> int:
    root = Path(args.root)
    base = args.base_url or _env("QR_BASE_URL")
    if base:
        base = ops.normalize_base_url(base)
    entries, warnings = site.build(root, Path(args.out), base_url=base)
    for w in warnings:
        gha.annotate("warning", "단축주소와 사이트 주소 불일치", w)
    print(f"사이트 빌드 완료: QR {len(entries)}개 → {args.out}")
    return 0


def cmd_sync(args) -> int:
    root = Path(args.root)
    repo = require_repo(args.repo, root)

    def apply():
        site.check(root)  # 데이터·QR 파일 일치 확인(README 제외)
        ops.write_readme(root, repo)
        return True

    _, sha = gitsync.transaction(root, apply, lambda _: f"README 목록 갱신{commit_trailer()}")
    print("README 목록을 데이터에 맞게 갱신했습니다." if sha else "README 목록이 이미 최신입니다.")
    return 0


def cmd_verify_public(args) -> int:
    root = Path(args.root)
    code = args.code if args.code is not None else (_env("QR_VERIFY_CODE") or "")
    code = code.strip()
    if not code:
        print("확인할 코드가 없어 건너뜁니다.")
        return 0
    entry = store.load_all(root).get(code)
    if entry is None:
        print(f"코드 {code}가 데이터에 없어 건너뜁니다.")
        return 0
    stamp = os.environ.get("GITHUB_RUN_ID") or str(int(time.time()))
    probe = f"{entry.short_url}?check={stamp}"
    deadline = time.monotonic() + args.timeout
    last = ""
    while True:
        status, body, _ = pagecheck.fetch(probe)
        if status == 200:
            targets = pagecheck.parse(body.decode("utf-8", "replace"))
            if targets.all_equal(entry.destination):
                break
            last = f"페이지는 열리지만 아직 이전 목적지를 가리킵니다({targets.link})."
        else:
            last = f"HTTP {status}"
        if time.monotonic() > deadline:
            gha.annotate("warning", "공개 주소 확인 지연", f"{args.timeout}초 안에 새 내용이 확인되지 않았습니다: {last}")
            gha.summary(
                "## ⏳ 공개 주소 확인 지연\n\n"
                f"<p>{esc(entry.short_url)} 에서 {args.timeout}초 동안 새 목적지가 확인되지 않았습니다. 마지막 상태: {esc(last)}</p>\n\n"
                "배포는 끝났으므로 보통 몇 분 안에 반영됩니다. 10분 뒤에도 그대로면 README의 **사이트 재배포**를 실행하세요.\n"
            )
            return 1
        time.sleep(args.interval)

    checks = []
    for label, url, sig in (("SVG", entry.svg_url, b"<svg"), ("PNG", entry.png_url, b"\x89PNG")):
        status, body, ctype = pagecheck.fetch(url)
        ok = status == 200 and sig in body[:200]
        if ok and qrimage.decoders_available():
            decoded = qrimage.decode_svg(body) if label == "SVG" else qrimage.decode_png(body)
            ok = decoded == [entry.short_url]
        checks.append((label, url, ok))
    lines = "".join(
        f"<li>{'✅' if ok else '❌'} {label} 파일: {esc(url)}</li>" for label, url, ok in checks
    )
    gha.summary(
        "## 🌐 공개 주소 확인\n\n"
        f"<ul><li>✅ {esc(entry.short_url)} → {esc(entry.destination)}</li>{lines}</ul>\n"
    )
    print(f"공개 주소 확인: {entry.short_url} → {entry.destination}")
    for label, url, ok in checks:
        print(f"  {label} {'정상' if ok else '문제 있음'}: {url}")
    return 0 if all(ok for *_, ok in checks) else 1


def cmd_serve(args) -> int:
    from .devserver import make_server

    srv = make_server(Path(args.site), args.base_path, port=args.port)
    host, port = srv.server_address[:2]
    print(f"로컬 서버: http://{host}:{port}{'/' + args.base_path.strip('/') + '/' if args.base_path.strip('/') else '/'}  (Ctrl+C로 종료)")
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass
    return 0


# ---- 진입점 ---------------------------------------------------------------------------------


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="qrtool", description="인쇄물 QR 관리 도구")
    p.add_argument("--root", default=".", help="저장소 폴더 (기본: 현재 폴더)")
    sub = p.add_subparsers(dest="cmd", required=True)

    def common(sp, *, repo=True, base=False, git=False):
        if repo:
            sp.add_argument("--repo", help="GitHub 저장소 owner/name (기본: GITHUB_REPOSITORY 또는 origin)")
        if base:
            sp.add_argument("--base-url", help="Pages 기본 주소 (기본: QR_BASE_URL 환경변수)")
        if git:
            sp.add_argument("--no-git", action="store_true", help="파일만 바꾸고 커밋·푸시하지 않음(로컬 시험용)")

    sp = sub.add_parser("create", help="새 QR 발급")
    sp.add_argument("--name", help="관리명 (기본: QR_INPUT_NAME)")
    sp.add_argument("--destination", help="목적지 URL (기본: QR_INPUT_DESTINATION)")
    common(sp, base=True, git=True)

    sp = sub.add_parser("update", help="목적지 변경")
    sp.add_argument("--code", help="코드 또는 단축주소 (기본: QR_INPUT_CODE)")
    sp.add_argument("--destination", help="새 목적지 URL (기본: QR_INPUT_DESTINATION)")
    common(sp, base=True, git=True)

    sp = sub.add_parser("readme", help="README 목록 생성/검사")
    sp.add_argument("--check", action="store_true")
    common(sp)

    sp = sub.add_parser("check", help="데이터·QR 파일 일치 검사")
    sp.add_argument("--decode", action="store_true", help="모든 SVG·PNG를 디코딩해 단축주소 확인")
    sp.add_argument("--readme", action="store_true", help="README도 데이터와 같은지 확인")
    common(sp)

    sp = sub.add_parser("build", help="Pages 사이트 빌드")
    sp.add_argument("--out", default="_site")
    common(sp, repo=False, base=True)

    sp = sub.add_parser("sync", help="README를 데이터에 맞추고 커밋·푸시")
    common(sp)

    sp = sub.add_parser("verify-public", help="배포된 단축주소가 현재 목적지로 이동하는지 확인")
    sp.add_argument("--code", help="확인할 코드 (기본: QR_VERIFY_CODE)")
    sp.add_argument("--timeout", type=int, default=240)
    sp.add_argument("--interval", type=int, default=10)

    sp = sub.add_parser("serve", help="로컬 확인용 서버")
    sp.add_argument("--site", default="_site")
    sp.add_argument("--base-path", default="/q/")
    sp.add_argument("--port", type=int, default=8000)
    return p


COMMANDS = {
    "create": cmd_create,
    "update": cmd_update,
    "readme": cmd_readme,
    "check": cmd_check,
    "build": cmd_build,
    "sync": cmd_sync,
    "verify-public": cmd_verify_public,
    "serve": cmd_serve,
}


def main(argv: list[str] | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8")
        except (AttributeError, ValueError):
            pass
    args = build_parser().parse_args(argv)
    title = TITLES.get(args.cmd, args.cmd)
    try:
        return COMMANDS[args.cmd](args)
    except UserError as err:
        gha.annotate("error", f"{title} 실패", f"{err.title}: {err.cause}")
        gha.summary(gha.failure_summary(title, err))
        print(f"실패 — {err.title}\n원인: {err.cause}\n다시 하는 방법: {err.retry}", file=sys.stderr)
        return 1
    except Exception as exc:  # 예상하지 못한 오류도 담당자가 다음 행동을 알 수 있게
        traceback.print_exc()
        err = UserError(
            "예상하지 못한 오류가 났습니다",
            f"{type(exc).__name__}: {exc}",
            "**Run workflow**로 한 번 더 실행해 보세요. 같은 오류가 반복되면 이 실행 화면 주소를 저장소 관리자에게 전달하세요.",
        )
        gha.annotate("error", f"{title} 실패", f"{err.title}: {err.cause}")
        gha.summary(gha.failure_summary(title, err))
        return 1


if __name__ == "__main__":
    sys.exit(main())
