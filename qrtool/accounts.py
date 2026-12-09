"""관리 페이지 계정.

담당자마다 '이 저장소 전용 GitHub 토큰'을 그 담당자의 비밀번호로 암호화해 admin/accounts.json에 둔다.
이 파일은 공개 사이트에 그대로 올라가지만 비밀번호 없이는 토큰을 꺼낼 수 없다.
관리 페이지는 로그인할 때 브라우저 안에서만 토큰을 풀고(Web Crypto), 화면을 닫으면 사라진다.

암호화: PBKDF2-HMAC-SHA256(비밀번호, 무작위 salt 16바이트, 600,000회) → 256비트 키
        AES-256-GCM(무작위 IV 12바이트, 추가 인증 데이터 = "qr-admin:v1:<아이디>")
브라우저 쪽 구현: admin/vault.js (같은 형식)
"""

from __future__ import annotations

import base64
import hashlib
import json
import os
import re
import secrets
import unicodedata
import urllib.error
import urllib.request
from datetime import datetime
from pathlib import Path

from .config import now_kst
from .errors import UserError

ACCOUNTS_FILE = "admin/accounts.json"
KDF_ITERATIONS = 600_000
AAD_PREFIX = "qr-admin:v1:"
ID_PATTERN = re.compile(r"^[a-z0-9][a-z0-9._-]{1,31}$")
MIN_PASSWORD = 12
# 헷갈리는 글자(0/O/o, 1/l/I/i) 제외
_PW_ALPHABET = "abcdefghjkmnpqrstuvwxyzABCDEFGHJKLMNPQRSTUVWXYZ23456789"


def _b64(data: bytes) -> str:
    return base64.b64encode(data).decode("ascii")


def _unb64(text: str) -> bytes:
    return base64.b64decode(text.encode("ascii"), validate=True)


def _key(password: str, salt: bytes, iterations: int) -> bytes:
    pw = unicodedata.normalize("NFC", password).encode("utf-8")
    return hashlib.pbkdf2_hmac("sha256", pw, salt, iterations, dklen=32)


def normalize_id(raw: str) -> str:
    account_id = (raw or "").strip().lower()
    if not ID_PATTERN.match(account_id):
        raise UserError(
            "아이디 형식이 올바르지 않습니다",
            "아이디는 영문 소문자·숫자로 시작하고, 영문 소문자·숫자·점(.)·밑줄(_)·하이픈(-)으로 2~32자여야 합니다.",
            "예: hong, jh.kim, planning-01",
        )
    return account_id


def check_password(password: str, account_id: str) -> None:
    if len(password) < MIN_PASSWORD:
        raise UserError("비밀번호가 너무 짧습니다", f"{MIN_PASSWORD}자 이상이어야 합니다.", "비워 두면 안전한 비밀번호를 자동으로 만듭니다.")
    if len(set(password)) < 5 or account_id in password.lower():
        raise UserError("비밀번호가 너무 단순합니다", "같은 글자 반복이나 아이디가 들어간 비밀번호는 쓸 수 없습니다.", "비워 두면 자동으로 만듭니다.")


def generate_password() -> str:
    groups = ["".join(secrets.choice(_PW_ALPHABET) for _ in range(4)) for _ in range(4)]
    return "-".join(groups)  # 예: k7Hm-x3Pq-9vRt-W2nc (약 92비트)


def encrypt_token(account_id: str, password: str, token: str, iterations: int = KDF_ITERATIONS) -> dict:
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM

    salt, iv = os.urandom(16), os.urandom(12)
    ct = AESGCM(_key(password, salt, iterations)).encrypt(iv, token.encode("utf-8"), (AAD_PREFIX + account_id).encode())
    return {"salt": _b64(salt), "iv": _b64(iv), "ct": _b64(ct)}


def decrypt_token(account_id: str, password: str, record: dict, iterations: int = KDF_ITERATIONS) -> str:
    from cryptography.exceptions import InvalidTag
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM

    key = _key(password, _unb64(record["salt"]), iterations)
    try:
        pt = AESGCM(key).decrypt(_unb64(record["iv"]), _unb64(record["ct"]), (AAD_PREFIX + account_id).encode())
    except InvalidTag:
        raise UserError("아이디 또는 비밀번호가 맞지 않습니다", "", "") from None
    return pt.decode("utf-8")


# ---- 계정 파일 -------------------------------------------------------------------------------


def empty() -> dict:
    return {
        "version": 1,
        "kdf": {"name": "PBKDF2", "hash": "SHA-256", "iterations": KDF_ITERATIONS},
        "cipher": "AES-GCM",
        "aad_prefix": AAD_PREFIX,
        "accounts": {},
    }


def load(root: Path) -> dict:
    path = root / ACCOUNTS_FILE
    if not path.exists():
        return empty()
    data = json.loads(path.read_text(encoding="utf-8"))
    if data.get("version") != 1 or "accounts" not in data:
        raise UserError("계정 파일 형식이 맞지 않습니다", path.as_posix(), "Git 이력에서 정상 상태를 확인하세요.")
    return data


def save(root: Path, data: dict) -> Path:
    path = root / ACCOUNTS_FILE
    path.parent.mkdir(parents=True, exist_ok=True)
    data["accounts"] = dict(sorted(data["accounts"].items()))
    with open(path, "w", encoding="utf-8", newline="\n") as fh:
        fh.write(json.dumps(data, ensure_ascii=False, indent=2) + "\n")
    return path


def add(root: Path, account_id: str, password: str, token: str, *, expires: str | None, replace: bool = False) -> Path:
    data = load(root)
    if account_id in data["accounts"] and not replace:
        raise UserError("이미 있는 아이디입니다", account_id, "비밀번호나 토큰을 바꾸려면 --replace를 붙이세요.")
    record = encrypt_token(account_id, password, token, data["kdf"]["iterations"])
    record["created_at"] = now_kst().isoformat()
    if expires:
        record["token_expires"] = expires
    data["accounts"][account_id] = record
    return save(root, data)


def remove(root: Path, account_id: str) -> Path:
    data = load(root)
    if account_id not in data["accounts"]:
        raise UserError("없는 아이디입니다", account_id, "account list로 아이디를 확인하세요.")
    del data["accounts"][account_id]
    return save(root, data)


# ---- 토큰 확인 -------------------------------------------------------------------------------


def check_token_kind(token: str) -> None:
    if not token:
        raise UserError("토큰이 비어 있습니다", "", "GitHub에서 만든 토큰을 붙여 넣으세요.")
    if not token.startswith("github_pat_"):
        raise UserError(
            "세분화된(fine-grained) 토큰만 쓸 수 있습니다",
            "붙여 넣은 값은 github_pat_로 시작하지 않습니다. 클래식 토큰은 계정의 모든 저장소 권한을 가져 위험합니다.",
            "운영 안내의 '관리 페이지 계정 만들기'대로 이 저장소만 고른 fine-grained 토큰을 만드세요.",
        )


def verify_token(token: str, repo_slug: str, api_base: str = "https://api.github.com") -> str | None:
    """토큰으로 저장소와 Actions를 읽어 본다. 토큰 만료일(YYYY-MM-DD)을 알면 돌려준다."""

    def get(path: str, body: dict | None = None):
        req = urllib.request.Request(
            f"{api_base}{path}",
            method="GET" if body is None else "POST",
            data=None if body is None else json.dumps(body).encode(),
            headers={
                "Authorization": f"Bearer {token}",
                "Accept": "application/vnd.github+json",
                "X-GitHub-Api-Version": "2022-11-28",
                "User-Agent": "qrtool-account",
                **({} if body is None else {"Content-Type": "application/json"}),
            },
        )
        last = None
        for attempt in range(4):  # 연결이 잠깐 끊기면 다시 시도(확인용 요청은 무엇도 실행하지 않으므로 안전)
            try:
                with urllib.request.urlopen(req, timeout=20) as resp:
                    return resp.status, resp.headers
            except urllib.error.HTTPError as exc:
                return exc.code, exc.headers
            except OSError as exc:  # URLError·연결 끊김·시간 초과
                last = exc
        raise UserError("GitHub에 연결하지 못했습니다", str(last), "인터넷 연결을 확인하고 다시 실행하세요.")

    status, headers = get(f"/repos/{repo_slug}")
    if status != 200:
        raise UserError("토큰으로 저장소를 열 수 없습니다", f"HTTP {status} — 토큰이 틀렸거나 저장소 {repo_slug}를 고르지 않았습니다.", "토큰 설정을 확인하세요.")
    status, _ = get(f"/repos/{repo_slug}/actions/workflows")
    if status != 200:
        raise UserError("토큰에 Actions 권한이 없습니다", f"HTTP {status}", "토큰 권한에서 Actions를 'Read and write'로 주세요.")
    status, _ = get(f"/repos/{repo_slug}/contents/data")
    if status not in (200, 404):
        raise UserError("토큰에 Contents 읽기 권한이 없습니다", f"HTTP {status}", "토큰 권한에서 Contents를 'Read-only'로 주세요.")
    # 공개 저장소는 권한 없는 토큰으로도 읽기는 되므로, 실행 권한은 '없는 브랜치로 실행 요청'으로 확인한다.
    # 권한이 있으면 422(브랜치 없음)로 거절되고 아무것도 실행되지 않는다. 권한이 없으면 403/404.
    status, _ = get(f"/repos/{repo_slug}/actions/workflows/qr-create.yml/dispatches",
                    {"ref": "refs/heads/__qrtool_token_check__", "inputs": {}})
    if status in (401, 403, 404):
        raise UserError(
            "토큰으로 워크플로를 실행할 수 없습니다",
            f"HTTP {status} — 저장소 {repo_slug}를 고르지 않았거나 Actions 권한이 'Read and write'가 아닙니다.",
            "토큰 설정에서 Repository access를 'Only select repositories → q'로, Actions를 'Read and write'로 주세요.",
        )
    if status != 422:
        raise UserError("토큰 실행 권한을 확인하지 못했습니다", f"예상하지 못한 응답 HTTP {status}", "잠시 후 다시 실행하세요.")
    raw =(headers or {}).get("github-authentication-token-expiration") if headers else None
    if raw:
        m = re.match(r"(\d{4}-\d{2}-\d{2})", raw)
        if m:
            return m.group(1)
    return None


def days_left(expires: str | None) -> int | None:
    if not expires:
        return None
    try:
        d = datetime.strptime(expires, "%Y-%m-%d").date()
    except ValueError:
        return None
    return (d - now_kst().date()).days
