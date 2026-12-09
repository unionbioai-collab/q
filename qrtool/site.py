"""데이터 검사와 Pages 사이트 빌드."""

from __future__ import annotations

import shutil
from pathlib import Path
from urllib.parse import urlsplit

from . import qrimage, store
from .config import QR_DIR, README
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


def build(root: Path, out: Path, *, base_url: str | None = None) -> tuple[dict[str, Entry], list[str]]:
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
    return entries, warnings


def _write(path: Path, text: str) -> None:
    with open(path, "w", encoding="utf-8", newline="\n") as fh:
        fh.write(text)
