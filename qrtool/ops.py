"""QR 발급·목적지 변경. 작업 폴더의 파일만 바꾸고, Git 커밋·푸시는 gitsync가 맡는다."""

from __future__ import annotations

import secrets
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import urlsplit

from . import qrimage, store
from .config import CODE_ALPHABET, CODE_LENGTH, QR_DIR, README, now_kst
from .errors import RETRY_INPUT, UserError
from .render import Repo, readme
from .store import Entry
from .validate import normalize_code, normalize_destination, normalize_name


@dataclass
class Result:
    action: str  # "create" | "update"
    entry: Entry
    changed: bool
    previous: str | None = None
    notes: list[str] = field(default_factory=list)


def normalize_base_url(raw: str | None) -> str:
    """Pages 기본 주소. 운영은 https만, 로컬 테스트는 localhost/127.0.0.1의 http도 허용."""
    base = (raw or "").strip().rstrip("/")
    if not base:
        raise UserError(
            "공개 사이트 기본 주소를 알 수 없습니다",
            "GitHub Pages 기본 주소(QR_BASE_URL)가 비어 있습니다.",
            "운영 안내의 '처음 설정' 절차대로 Settings → Pages → Source를 GitHub Actions로 설정했는지 확인한 뒤 다시 실행하세요.",
        )
    parts = urlsplit(base)
    local = parts.hostname in ("localhost", "127.0.0.1", "::1")
    if parts.scheme != "https" and not (local and parts.scheme == "http"):
        raise UserError("공개 사이트 기본 주소가 올바르지 않습니다", f"https 주소가 아닙니다: {base}", "Pages 설정을 확인하세요.")
    if parts.query or parts.fragment or not parts.hostname:
        raise UserError("공개 사이트 기본 주소가 올바르지 않습니다", f"주소 형식 오류: {base}", "Pages 설정을 확인하세요.")
    return base


def _site_key(url: str) -> str:
    """스킴을 뺀 '호스트/경로' 비교용 키."""
    p = urlsplit(url)
    return f"{(p.hostname or '').lower()}{p.path}".rstrip("/") + "/"


def _reject_self_loop(dest: str, bases: set[str]) -> None:
    key = _site_key(dest)
    for base in bases:
        if key.startswith(_site_key(base)):
            raise UserError(
                "목적지로 QR 단축주소를 지정할 수 없습니다",
                "목적지가 이 QR 사이트의 주소입니다. QR끼리 서로 가리키면 끝없이 이동할 수 있습니다.",
                RETRY_INPUT,
            )


def _bases(entries: dict[str, Entry], base_url: str | None) -> set[str]:
    bases = {e.short_url[: -(len(e.code) + 1)] for e in entries.values()}
    if base_url:
        bases.add(base_url.rstrip("/") + "/")
    return bases


def new_code(taken: set[str]) -> str:
    for _ in range(1000):
        code = "".join(secrets.choice(CODE_ALPHABET) for _ in range(CODE_LENGTH))
        if code not in taken:
            return code
    raise RuntimeError("코드를 만들지 못했습니다")  # 사실상 일어나지 않음


def _taken_codes(root: Path, entries: dict[str, Entry]) -> set[str]:
    taken = set(entries)
    qr_dir = root / QR_DIR
    if qr_dir.exists():
        taken |= {p.stem for p in qr_dir.iterdir()}
    return taken


def write_readme(root: Path, repo: Repo) -> Path:
    path = root / README
    text = readme(store.load_all(root), repo)
    with open(path, "w", encoding="utf-8", newline="\n") as fh:
        fh.write(text)
    return path


def create(
    root: Path,
    name_raw: str | None,
    destination_raw: str | None,
    *,
    base_url: str | None,
    repo: Repo,
    run_id: int | None = None,
) -> Result:
    name = normalize_name(name_raw)
    destination = normalize_destination(destination_raw)
    base = normalize_base_url(base_url)
    entries = store.load_all(root)
    _reject_self_loop(destination, _bases(entries, base))

    if run_id is not None:
        for e in entries.values():
            if e.created_run_id == run_id:  # 같은 실행을 다시 돌린 경우: 새 코드를 만들지 않는다
                return Result("create", e, changed=False, notes=["이 실행에서 이미 발급한 QR입니다. 새 코드를 만들지 않았습니다."])

    notes = []
    same_name = [e.code for e in entries.values() if e.name == name]
    if same_name:
        notes.append(f"같은 관리명을 쓰는 QR이 이미 있습니다(코드 {', '.join(sorted(same_name))}). 목록에서 헷갈리지 않게 관리명을 구분해 두면 좋습니다.")
    same_dest = [e.code for e in entries.values() if e.destination == destination]
    if same_dest:
        notes.append(f"같은 목적지를 여는 QR이 이미 있지만 인쇄물별로 따로 관리하도록 새 코드를 발급했습니다(기존 코드 {', '.join(sorted(same_dest))}).")

    code = new_code(_taken_codes(root, entries))
    short_url = f"{base}/{code}/"
    svg = qrimage.svg_bytes(short_url)
    png = qrimage.png_bytes(short_url)
    if qrimage.decoders_available():
        for kind, decoded in (("SVG", qrimage.decode_svg(svg)), ("PNG", qrimage.decode_png(png))):
            if decoded != [short_url]:
                raise RuntimeError(f"{kind} 디코딩 결과가 단축주소와 다릅니다: {decoded!r}")
        notes.append("발급한 SVG와 PNG를 디코딩해 단축주소가 정확히 들어 있는 것을 확인했습니다.")

    qr_dir = root / QR_DIR
    qr_dir.mkdir(parents=True, exist_ok=True)
    for ext, data in (("svg", svg), ("png", png)):
        with open(qr_dir / f"{code}.{ext}", "xb") as fh:  # 'x': 기존 파일은 절대 덮어쓰지 않음
            fh.write(data)

    now = now_kst().isoformat()
    entry = Entry(
        code=code,
        name=name,
        destination=destination,
        short_url=short_url,
        created_at=now,
        updated_at=now,
        files={"svg": qrimage.sha256(svg), "png": qrimage.sha256(png)},
        created_run_id=run_id,
        last_run_id=run_id,
    )
    store.save(root, entry)
    write_readme(root, repo)
    return Result("create", entry, changed=True, notes=notes)


def update(
    root: Path,
    code_raw: str | None,
    destination_raw: str | None,
    *,
    base_url: str | None,
    repo: Repo,
    run_id: int | None = None,
) -> Result:
    code = normalize_code(code_raw)
    destination = normalize_destination(destination_raw)
    entries = store.load_all(root)
    if code not in entries:
        raise UserError(
            "등록되지 않은 코드입니다",
            f"코드 '{code}'는 QR 목록에 없습니다. 기존 데이터는 바뀌지 않았습니다.",
            "저장소 첫 화면(README)의 QR 목록에서 '코드' 칸을 복사해 **Run workflow**로 다시 실행하세요.",
        )
    _reject_self_loop(destination, _bases(entries, base_url))
    entry = entries[code]

    if run_id is not None and entry.last_run_id is not None and run_id < entry.last_run_id:
        raise UserError(
            "더 최근 요청이 이미 반영되어 이 변경은 적용하지 않았습니다",
            f"이 실행보다 나중에 시작된 작업이 코드 '{code}'의 목적지를 이미 바꿨습니다. "
            f"현재 목적지: {entry.destination}",
            "이 실행의 목적지로 바꾸려면 [목적지 변경]에서 **Run workflow**를 새로 실행하세요(이전 실행의 Re-run이 아니라 새 실행).",
        )
    if entry.destination == destination:
        return Result("update", entry, changed=False, previous=entry.destination, notes=["이미 같은 목적지라서 바꿀 내용이 없습니다."])

    previous = entry.destination
    entry.destination = destination
    entry.updated_at = now_kst().isoformat()
    entry.last_run_id = run_id
    store.save(root, entry)
    write_readme(root, repo)
    return Result("update", entry, changed=True, previous=previous)
