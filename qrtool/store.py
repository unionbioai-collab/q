"""코드별 관리 데이터(data/links/<code>.json) 읽기·쓰기.

코드마다 파일을 따로 두어 GitHub에서 파일의 History만 열면 그 QR의 목적지 변경 이력을 볼 수 있다.
"""

from __future__ import annotations

import json
from dataclasses import asdict, dataclass, field
from pathlib import Path

from .config import DATA_DIR, QR_DIR
from .errors import UserError
from .validate import CODE_PATTERN


@dataclass
class Entry:
    code: str
    name: str
    destination: str
    short_url: str  # QR 이미지에 인코딩된 고정 주소. 발급 후 절대 바꾸지 않는다.
    created_at: str
    updated_at: str
    files: dict = field(default_factory=dict)  # {"svg": sha256, "png": sha256} 발급 원본 확인용
    created_run_id: int | None = None  # 같은 실행을 재시도해도 코드를 두 번 만들지 않기 위한 값
    last_run_id: int | None = None  # 오래된 실행을 재실행해 최신 변경을 덮어쓰지 않기 위한 값

    def svg_path(self, root: Path) -> Path:
        return root / QR_DIR / f"{self.code}.svg"

    def png_path(self, root: Path) -> Path:
        return root / QR_DIR / f"{self.code}.png"

    @property
    def svg_url(self) -> str:
        return f"{self.short_url}qr-{self.code}.svg"

    @property
    def png_url(self) -> str:
        return f"{self.short_url}qr-{self.code}.png"


_KEYS = [
    "code",
    "name",
    "destination",
    "short_url",
    "created_at",
    "updated_at",
    "files",
    "created_run_id",
    "last_run_id",
]


def data_dir(root: Path) -> Path:
    return root / DATA_DIR


def entry_path(root: Path, code: str) -> Path:
    return data_dir(root) / f"{code}.json"


def _broken(path: Path, why: str) -> UserError:
    return UserError(
        "저장된 QR 데이터에 문제가 있습니다",
        f"{path.as_posix()}: {why}",
        "저장소 관리자에게 알려 주세요. Git 이력에서 마지막 정상 상태를 확인해 복구할 수 있습니다.",
    )


def load(path: Path) -> Entry:
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise _broken(path, f"읽을 수 없습니다({exc})") from None
    missing = [k for k in ("code", "name", "destination", "short_url", "created_at", "updated_at") if k not in raw]
    if missing:
        raise _broken(path, f"필수 항목 없음: {', '.join(missing)}")
    unknown = set(raw) - set(_KEYS)
    if unknown:
        raise _broken(path, f"알 수 없는 항목: {', '.join(sorted(unknown))}")
    entry = Entry(**raw)
    if entry.code != path.stem or not CODE_PATTERN.match(entry.code):
        raise _broken(path, "파일 이름과 코드가 다르거나 코드 형식이 잘못됐습니다")
    if not entry.short_url.endswith(f"/{entry.code}/"):
        raise _broken(path, "단축주소가 코드와 맞지 않습니다")
    return entry


def load_all(root: Path) -> dict[str, Entry]:
    d = data_dir(root)
    if not d.exists():
        return {}
    return {p.stem: load(p) for p in sorted(d.glob("*.json"))}


def save(root: Path, entry: Entry) -> Path:
    path = entry_path(root, entry.code)
    path.parent.mkdir(parents=True, exist_ok=True)
    data = asdict(entry)
    ordered = {k: data[k] for k in _KEYS}
    text = json.dumps(ordered, ensure_ascii=False, indent=2) + "\n"
    with open(path, "w", encoding="utf-8", newline="\n") as fh:
        fh.write(text)
    return path
