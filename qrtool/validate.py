"""입력값 검사. 모든 오류 메시지는 담당자가 읽을 한국어로 쓴다."""

from __future__ import annotations

import ipaddress
import re
import unicodedata
from urllib.parse import urlsplit

from .config import CODE_ALPHABET, CODE_LENGTH, MAX_NAME_LENGTH, MAX_URL_LENGTH
from .errors import RETRY_INPUT, UserError

# 주소 안에 있으면 안 되는 문자: 공백류, 제어문자, 따옴표·꺾쇠·역슬래시·백틱, 보이지 않는 문자
_FORBIDDEN_URL_CHARS = re.compile(
    r'[\s<>"\\`\x00-\x1f\x7f-\x9f\u200b-\u200f\u2028\u2029\u202a-\u202e\u2060-\u2064\ufeff]'
)
_LABEL = re.compile(r"^(?!-)[a-z0-9\u00a1-\U0010ffff-]{1,63}(?<!-)$")
CODE_PATTERN = re.compile(f"^[{CODE_ALPHABET}]{{{CODE_LENGTH}}}$")
_SCHEME = re.compile(r"^https?://", re.I)
_SCHEME_HELP = "http:// 또는 https://로 시작하는 전체 주소만 사용할 수 있습니다. 예: https://www.example.com/products"


def _url_error(cause: str) -> UserError:
    return UserError("목적지 주소가 올바르지 않습니다", cause, RETRY_INPUT)


def _describe_char(ch: str) -> str:
    if ch.isspace():
        return "공백"
    name = unicodedata.name(ch, "")
    printable = ch if ch.isprintable() and not unicodedata.category(ch).startswith("C") else ""
    code = f"U+{ord(ch):04X}"
    return f"'{printable}' ({code})" if printable else f"보이지 않는 문자 {code} {name}".strip()


def normalize_destination(raw: str | None) -> str:
    """목적지 URL을 검사해 앞뒤 공백만 뺀 원문 그대로 돌려준다.

    한글 경로, 쿼리, # 조각은 바꾸지 않고 보존한다.
    """
    url = (raw or "").strip()
    if not url:
        raise _url_error("목적지 주소가 비어 있습니다.")
    if len(url) > MAX_URL_LENGTH:
        raise _url_error(f"주소가 너무 깁니다({len(url)}자). {MAX_URL_LENGTH}자 이하만 사용할 수 있습니다.")
    if not _SCHEME.match(url):  # 가장 흔한 실수(https:// 빠짐)를 먼저 알려 준다
        raise _url_error(_SCHEME_HELP)
    bad = _FORBIDDEN_URL_CHARS.search(url)
    if bad:
        raise _url_error(
            f"주소 {bad.start() + 1}번째 글자에 사용할 수 없는 문자({_describe_char(bad.group())})가 있습니다. "
            "브라우저 주소창에서 주소를 다시 복사해 붙여 넣으세요. 공백은 %20으로 바꿔야 합니다."
        )
    try:
        parts = urlsplit(url)
    except ValueError as exc:  # 예: 대괄호가 짝이 맞지 않는 주소
        raise _url_error(f"주소 형식을 해석할 수 없습니다({exc}).") from None

    if parts.scheme.lower() not in ("http", "https"):
        raise _url_error(_SCHEME_HELP)
    if "@" in parts.netloc:
        raise _url_error("주소에 사용자 이름이나 비밀번호(@ 앞부분)가 들어 있습니다. 그런 주소는 사용할 수 없습니다.")

    host = parts.hostname or ""
    if not host:
        raise _url_error("주소에 사이트 이름(도메인)이 없습니다. 예: https://www.example.com/")
    try:
        port = parts.port
    except ValueError:
        raise _url_error("주소의 포트 번호(: 뒤 숫자)가 올바르지 않습니다.") from None
    if port == 0:
        raise _url_error("주소의 포트 번호(: 뒤 숫자)가 올바르지 않습니다.")

    _check_host(host, bracketed=parts.netloc.startswith("["))
    return url


def _check_host(host: str, *, bracketed: bool) -> None:
    if bracketed:
        try:
            ipaddress.IPv6Address(host)
        except ValueError:
            raise _url_error("대괄호 안의 IPv6 주소가 올바르지 않습니다.") from None
        return
    labels = host.split(".")
    if all(label.isdigit() for label in labels if label):
        try:
            ipaddress.IPv4Address(host)
        except ValueError:
            raise _url_error(f"'{host}'는 올바른 사이트 주소가 아닙니다.") from None
        return
    if host != "localhost" and len(labels) < 2:
        raise _url_error(f"'{host}'에는 점(.)으로 구분된 도메인이 없습니다. 예: www.example.com")
    for label in labels:
        if not _LABEL.match(label):
            raise _url_error(f"사이트 이름 '{host}'의 형식이 올바르지 않습니다.")
    if not host.isascii():
        try:
            host.encode("idna")
        except UnicodeError:
            raise _url_error(f"한글 등 국제 도메인 '{host}'을 해석할 수 없습니다.") from None


def normalize_name(raw: str | None) -> str:
    """관리명: 앞뒤 공백 제거, 연속 공백 하나로, 제어문자 금지."""
    name = " ".join((raw or "").split())
    if not name:
        raise UserError("관리명이 비어 있습니다", "관리명을 입력해야 목록에서 찾을 수 있습니다.", RETRY_INPUT)
    if len(name) > MAX_NAME_LENGTH:
        raise UserError(
            "관리명이 너무 깁니다",
            f"관리명은 {MAX_NAME_LENGTH}자 이하로 입력하세요(현재 {len(name)}자).",
            RETRY_INPUT,
        )
    for ch in name:
        if unicodedata.category(ch) in ("Cc", "Cf", "Co", "Cs"):
            raise UserError(
                "관리명에 사용할 수 없는 문자가 있습니다",
                f"보이지 않는 문자(U+{ord(ch):04X})가 들어 있습니다. 관리명을 직접 다시 입력하세요.",
                RETRY_INPUT,
            )
    return name


def normalize_code(raw: str | None) -> str:
    """코드 입력. 단축주소 전체를 붙여 넣어도 마지막 경로 조각을 코드로 쓴다."""
    text = (raw or "").strip()
    if "/" in text:
        text = text.split("?", 1)[0].split("#", 1)[0]
        segments = [s for s in text.split("/") if s]
        text = segments[-1] if segments else ""
    code = text.lower()
    if not CODE_PATTERN.match(code):
        raise UserError(
            "코드 형식이 올바르지 않습니다",
            f"입력한 값 '{(raw or '').strip()[:60]}'은 QR 코드가 아닙니다. 코드는 영문 소문자·숫자 "
            f"{CODE_LENGTH}자리입니다(예: README 목록의 '코드' 칸).",
            RETRY_INPUT,
        )
    return code
