"""데이터 검사와 Pages 사이트 빌드."""

from __future__ import annotations

import hashlib
import json
import shutil
from pathlib import Path
from urllib.parse import urlsplit

from . import accounts, qrimage, store
from .config import QR_DIR, README, WORKFLOW_ACCOUNT, WORKFLOW_CREATE, WORKFLOW_DEPLOY, WORKFLOW_UPDATE
from .errors import UserError
from .render import Repo, index_html, not_found_html, readme, redirect_html
from .store import Entry


def _problem(cause: str) -> UserError:
    return UserError(
        "저장된 데이터와 QR 파일이 서로 맞지 않습니다",
        cause,
        "저장소 관리자에게 알려 주세요. 사이트는 이전 배포 상태로 유지됩니다.",
    )


def check(root: Path, *, repo: Repo | None = None, decode: bool = False) -> dict[str, Entry]:
    """관리 데이터·QR 파일·README가 서로 맞는지 검사한다. 문제가 있으면 UserError."""
    entries = store.load_all(root)
    qr_dir = root / QR_DIR
    for e in entries.values():
        for kind, path in (("svg", e.svg_path(root)), ("png", e.png_path(root))):
            if not path.exists():
                raise _problem(f"코드 {e.code}의 {kind.upper()} 파일({path.relative_to(root).as_posix()})이 없습니다.")
            expected = e.files.get(kind)
            if not expected or qrimage.sha256(path.read_bytes()) != expected:
                raise _problem(f"코드 {e.code}의 {kind.upper()} 파일이 발급 당시 원본과 다릅니다.")
        if decode:
            for kind, decoded in (
                ("SVG", qrimage.decode_svg(e.svg_path(root).read_bytes())),
                ("PNG", qrimage.decode_png(e.png_path(root).read_bytes())),
            ):
                if decoded != [e.short_url]:
                    raise _problem(f"코드 {e.code}의 {kind}에서 읽은 주소가 단축주소와 다릅니다: {decoded!r}")
    if qr_dir.exists():
        orphans = sorted(p.name for p in qr_dir.iterdir() if p.stem not in entries)
        if orphans:
            raise _problem(f"관리 데이터가 없는 QR 파일이 있습니다: {', '.join(orphans)}")
    if repo is not None:
        readme_path = root / README
        current = readme_path.read_text(encoding="utf-8") if readme_path.exists() else ""
        if current != readme(entries, repo):
            raise _problem("README의 QR 목록이 관리 데이터와 다릅니다. '사이트 재배포' 워크플로를 실행하면 다시 맞춰집니다.")
    return entries


def base_path_of(base_url: str | None, entries: dict[str, Entry]) -> str:
    if base_url:
        path = urlsplit(base_url).path
    elif entries:
        any_entry = next(iter(entries.values()))
        path = urlsplit(any_entry.short_url).path[: -(len(any_entry.code) + 1)]
    else:
        path = "/"
    return path.rstrip("/") + "/"


def build(
    root: Path,
    out: Path,
    *,
    base_url: str | None = None,
    repo: Repo | None = None,
    api_url: str | None = None,
) -> tuple[dict[str, Entry], list[str]]:
    """out 폴더에 Pages용 사이트 전체를 새로 만든다. (항목, 경고 목록)을 돌려준다."""
    root = root.resolve()
    out = out.resolve()
    if out == root or out in root.parents or (root / ".git").resolve() == out:
        raise ValueError(f"출력 폴더가 저장소 자체를 가리킵니다: {out}")
    entries = check(root)
    warnings = []
    if base_url:
        prefix = base_url.rstrip("/") + "/"
        for e in entries.values():
            if not e.short_url.startswith(prefix):
                warnings.append(
                    f"코드 {e.code}의 QR은 {e.short_url}을 담고 있지만 현재 사이트 주소는 {prefix}입니다. "
                    "이 QR은 이 사이트로 연결되지 않을 수 있습니다."
                )

    if out.exists():
        shutil.rmtree(out)
    out.mkdir(parents=True)
    _write(out / "index.html", index_html())
    _write(out / "404.html", not_found_html(base_path_of(base_url, entries)))
    _write(out / ".nojekyll", "")
    for e in entries.values():
        d = out / e.code
        d.mkdir()
        _write(d / "index.html", redirect_html(e))
        shutil.copyfile(e.svg_path(root), d / f"qr-{e.code}.svg")
        shutil.copyfile(e.png_path(root), d / f"qr-{e.code}.png")
    if repo is not None:
        build_admin(root, out / ADMIN_DIR, repo=repo, base_url=base_url, api_url=api_url or DEFAULT_API)
    return entries, warnings


def _write(path: Path, text: str) -> None:
    with open(path, "w", encoding="utf-8", newline="\n") as fh:
        fh.write(text)


# ---- 관리 페이지 ----------------------------------------------------------------------------

ADMIN_DIR = "admin"
ADMIN_SOURCE = Path(__file__).resolve().parent.parent / "admin"  # 관리 페이지 화면 파일(코드와 함께 배포)
ADMIN_ASSETS = ("index.html", "style.css", "app.js", "github.js", "validate.js", "vault.js")
DEFAULT_API = "https://api.github.com"


def _origin(url: str) -> str:
    parts = urlsplit(url)
    if parts.scheme not in ("https", "http") or not parts.netloc:
        raise ValueError(f"API 주소가 올바르지 않습니다: {url}")
    return f"{parts.scheme}://{parts.netloc}"


def build_admin(root: Path, out: Path, *, repo: Repo, base_url: str | None, api_url: str) -> None:
    """관리 페이지(/admin/)를 만든다. 계정 파일은 저장소의 admin/accounts.json(암호문)만 그대로 올린다."""
    out.mkdir(parents=True)
    api_url = api_url.rstrip("/")
    texts = {name: (ADMIN_SOURCE / name).read_text(encoding="utf-8") for name in ADMIN_ASSETS}
    # Pages는 파일을 10분 캐시하므로, 화면 파일이 바뀌면 주소(?v=내용 해시)도 바뀌게 해 옛 화면이 남지 않게 한다.
    ver = lambda name: hashlib.sha256(texts[name].encode("utf-8")).hexdigest()[:10]  # noqa: E731
    for lib in ("vault.js", "validate.js", "github.js"):
        texts["app.js"] = _must_replace(texts["app.js"], f'from "./{lib}"', f'from "./{lib}?v={ver(lib)}"')
    html = texts["index.html"].replace("__API_ORIGIN__", _origin(api_url))
    html = _must_replace(html, 'href="style.css"', f'href="style.css?v={ver("style.css")}"')
    texts["index.html"] = _must_replace(html, 'src="app.js"', f'src="app.js?v={ver("app.js")}"')
    for name, text in texts.items():
        _write(out / name, text)
    data = accounts.load(root)  # 형식 확인
    _write(out / "accounts.json", json.dumps(data, ensure_ascii=False, indent=2) + "\n")
    config = {
        "repo": repo.slug,
        "repoUrl": repo.url,
        "branch": repo.branch,
        "apiBase": api_url,
        "siteUrl": base_url.rstrip("/") + "/" if base_url else None,
        "guideUrl": repo.blob("docs/운영안내.md"),
        "workflows": {
            "create": WORKFLOW_CREATE,
            "update": WORKFLOW_UPDATE,
            "deploy": WORKFLOW_DEPLOY,
            "account": WORKFLOW_ACCOUNT,
        },
    }
    _write(out / "config.json", json.dumps(config, ensure_ascii=False, indent=2) + "\n")


def _must_replace(text: str, old: str, new: str) -> str:
    if old not in text:
        raise ValueError(f"관리 페이지 파일에서 '{old}'를 찾지 못했습니다")
    return text.replace(old, new)
