"""명령줄 진입점: python -m qrtool <명령>

워크플로에서는 사용자 입력을 명령줄에 넣지 않고 환경변수(QR_INPUT_*)로만 넘긴다.
"""

from __future__ import annotations

import argparse
import getpass
import os
import re
import subprocess
import sys
import time
import traceback
from pathlib import Path

from . import accounts, gha, gitsync, ops, pagecheck, qrimage, site, store
from .config import format_kst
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
    "account": "관리 페이지 계정",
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


ADMIN_REQUEST = re.compile(r"^([a-z0-9][a-z0-9._-]{1,31})/([a-z0-9]{8,40})$")


def admin_requester() -> str | None:
    """관리 페이지가 넘긴 '아이디/요청번호'에서 아이디만 꺼낸다. 형식이 틀리면 무시."""
    raw = (os.environ.get("QR_INPUT_ADMIN_REQUEST") or "").strip()
    m = ADMIN_REQUEST.match(raw)
    if raw and not m:
        print("참고: 관리 페이지 요청 정보 형식이 맞지 않아 기록하지 않습니다.")
    return m.group(1) if m else None


def commit_trailer() -> str:
    lines = []
    actor = os.environ.get("GITHUB_ACTOR")
    requester = admin_requester()
    if requester:
        lines.append(f"요청자: {requester} (관리 페이지{f', GitHub 계정 {actor}' if actor else ''})")
    elif actor:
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
    repo = detect_repo(args.repo, root)
    api = args.api_url or _env("GITHUB_API_URL") or site.DEFAULT_API
    entries, warnings = site.build(root, Path(args.out), base_url=base, repo=repo, api_url=api)
    for w in warnings:
        gha.annotate("warning", "단축주소와 사이트 주소 불일치", w)
    print(f"사이트 빌드 완료: QR {len(entries)}개 → {args.out}")
    if repo is None:
        print("참고: 저장소 이름을 알 수 없어 관리 페이지(/admin/)는 만들지 않았습니다. --repo owner/name을 주세요.")
    else:
        n = len(accounts.load(root)["accounts"])
        print(f"관리 페이지 포함: /admin/ (계정 {n}개)")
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


def cmd_account(args) -> int:
    root = Path(args.root)
    if args.action == "list":
        data = accounts.load(root)
        if not data["accounts"]:
            print("등록된 관리 페이지 계정이 없습니다.")
        for aid, rec in data["accounts"].items():
            exp = rec.get("token_expires")
            left = accounts.days_left(exp)
            if exp is None:
                exp_text = "토큰 만료일 모름"
            elif left is not None and left < 0:
                exp_text = f"토큰 만료됨({exp}) — 새 토큰으로 다시 등록 필요"
            else:
                exp_text = f"토큰 만료 {exp} (D-{left})"
            role = {"admin": "관리자", "member": "담당자"}.get(rec.get("role"), "계정 도구로 등록")
            print(f"- {aid}  [{role}]  등록 {format_kst(rec['created_at']) if rec.get('created_at') else '날짜 모름'}  {exp_text}")
        return 0

    if args.action == "apply":  # 관리 페이지가 워크플로로 보낸 계정 변경(암호화된 값만)
        require_main_branch()
        raw = _env("QR_INPUT_CHANGE") or ""
        holder: dict = {}

        def apply():
            holder["changed"], holder["title"] = accounts.apply_change(root, raw)
            return holder["changed"]

        def message(changed: bool):
            return f"{holder['title']}{commit_trailer()}" if changed else None

        if args.no_git:
            apply()
        else:
            gitsync.transaction(root, apply, message, paths=[accounts.ACCOUNTS_FILE])
        title = holder["title"]
        print(f"{title} — {'반영' if holder['changed'] else '바뀐 것 없음(이미 반영됨)'}")
        gha.summary(
            f"## ✅ {esc(title)}\n\n"
            + ("계정 파일(`admin/accounts.json`)에 반영했습니다. 관리 페이지에서 바로 로그인할 수 있습니다.\n"
               if holder["changed"] else "이미 반영된 요청이라 바꾼 것이 없습니다.\n")
        )
        return 0

    if not args.id:
        raise UserError("아이디가 필요합니다", "", "예: python -m qrtool account add hong")
    account_id = accounts.normalize_id(args.id)
    if args.action == "remove":
        path = accounts.remove(root, account_id)
        print(f"계정 '{account_id}'를 {path.as_posix()}에서 지웠습니다.")
        print("중요: GitHub → Settings → Developer settings → Fine-grained tokens에서 이 담당자의 토큰도 바로 삭제(Revoke)하세요.")
        print("그다음 이 파일을 커밋·푸시해야 관리 페이지에 반영됩니다.")
        return 0

    repo = require_repo(args.repo, root)
    token = os.environ.get("QR_ADMIN_TOKEN")
    if token is None:
        token = getpass.getpass("이 담당자용 GitHub 토큰(github_pat_…) — 붙여 넣어도 화면에 보이지 않습니다: ")
    token = token.strip()
    accounts.check_token_kind(token)
    expires = None
    if not args.no_verify:
        print("토큰으로 저장소 권한을 확인하는 중…")
        expires = accounts.verify_token(token, repo.slug)
        print("토큰 확인 완료" + (f" (만료일 {expires})" if expires else ""))

    password = os.environ.get("QR_ADMIN_PASSWORD")
    if password is None:
        password = getpass.getpass(f"'{account_id}'의 비밀번호({accounts.MIN_PASSWORD}자 이상, 그냥 Enter = 자동 생성): ")
        if password:
            if getpass.getpass("비밀번호 확인: ") != password:
                raise UserError("비밀번호가 서로 다릅니다", "", "다시 실행하세요.")
    generated = not password
    if generated:
        password = accounts.generate_password()
    accounts.check_password(password, account_id)
    was_admin = accounts.load(root)["accounts"].get(account_id, {}).get("role") == "admin"
    path = accounts.add(root, account_id, password, token, expires=expires, replace=args.replace)
    if was_admin:
        print("참고: 관리자 계정을 새로 등록해 관리자 지정이 풀렸습니다. 관리 페이지에 로그인해 '관리자로 지정'을 다시 누르세요.")
        print("      예전 관리자 키로 보관한 하위 계정 비밀번호는 더 볼 수 없고, 다음 토큰 교체 때 새 비밀번호가 발급됩니다.")
    print(f"계정 '{account_id}'를 {path.as_posix()}에 저장했습니다(토큰은 비밀번호로 암호화됨).")
    if generated:
        print()
        print(f"  자동으로 만든 비밀번호:  {password}")
        print()
        print("이 비밀번호는 다시 볼 수 없습니다. 담당자에게 직접(메신저 1:1 등) 전달하세요.")
    print("이 파일을 커밋·푸시하면 1~3분 뒤 관리 페이지에서 로그인할 수 있습니다.")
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

    sp = sub.add_parser("build", help="Pages 사이트 빌드(관리 페이지 포함)")
    sp.add_argument("--out", default="_site")
    sp.add_argument("--api-url", help="GitHub API 주소 (기본: GITHUB_API_URL 또는 https://api.github.com)")
    common(sp, base=True)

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
    sp = sub.add_parser("account", help="관리 페이지 계정 추가·삭제·목록")
    sp.add_argument("action", choices=["add", "remove", "list", "apply"])
    sp.add_argument("id", nargs="?", help="담당자 아이디(영문 소문자·숫자·._-)")
    sp.add_argument("--replace", action="store_true", help="같은 아이디가 있으면 새 비밀번호·토큰으로 바꿈")
    sp.add_argument("--no-verify", action="store_true", help="GitHub에 토큰을 확인하지 않음(시험용)")
    sp.add_argument("--no-git", action="store_true", help="apply: 파일만 바꾸고 커밋·푸시하지 않음(로컬 시험용)")
    common(sp)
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
    "account": cmd_account,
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
