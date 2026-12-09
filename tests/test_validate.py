import pytest

from qrtool.errors import UserError
from qrtool.validate import normalize_code, normalize_destination, normalize_name

VALID = [
    "https://www.example.com/",
    "https://example.com/제품/소개?lang=ko&ref=전시#사양",
    "http://example.com:8080/a/b.pdf",
    "  https://example.com/trim  ",  # 앞뒤 공백만 제거
    "https://example.com/%EC%A0%9C%ED%92%88?q=a%20b",
    "https://한국.kr/안내",
    "http://127.0.0.1:8000/x",
    "http://localhost:3000/",
    "https://[2001:db8::1]/v6",
    "https://example.com/path?x=1&y=it's",
    "HTTPS://Example.COM/CaseKept",
]

INVALID = [
    "",
    "   ",
    "example.com/page",
    "www.example.com",
    "ftp://example.com/file",
    "javascript:alert(1)",
    "data:text/html,hi",
    "https://",
    "https:example.com",
    "https:/example.com",
    "https://exa mple.com/",
    "https://example.com/a b",
    "https://example.com/<script>",
    'https://example.com/"x"',
    "https://example.com/\\evil",
    "https://user:pass@example.com/",
    "https://example.com@evil.com/",
    "https://example.com:99999/",
    "https://example.com:0/",
    "https://-bad-.com/",
    "http://1.2.3/",
    "https://example/",
    "https://example.com/​",
    "https://example.com/\nnext",
    "https://[::zz]/",
    "https://example.com/" + "a" * 2000,
]


@pytest.mark.parametrize("url", VALID)
def test_valid_urls_are_kept_as_entered(url):
    assert normalize_destination(url) == url.strip()


@pytest.mark.parametrize("url", INVALID)
def test_invalid_urls_are_rejected_with_korean_message(url):
    with pytest.raises(UserError) as ei:
        normalize_destination(url)
    assert ei.value.title == "목적지 주소가 올바르지 않습니다"
    assert ei.value.cause and ei.value.retry


def test_name_normalization():
    assert normalize_name("  2027  KES   패널 A ") == "2027 KES 패널 A"
    for bad in ("", "   ", "a" * 61, "이름​"):
        with pytest.raises(UserError):
            normalize_name(bad)


@pytest.mark.parametrize(
    "raw",
    ["b7k2mx", " B7K2MX ", "https://org.github.io/q/b7k2mx/", "https://org.github.io/q/b7k2mx", "org.github.io/q/b7k2mx/?x#y"],
)
def test_code_accepts_code_or_pasted_short_url(raw):
    assert normalize_code(raw) == "b7k2mx"


@pytest.mark.parametrize("raw", ["", "abc", "b7k2mx1", "b0k2mx", "../../x", "b7k2m!"])
def test_code_rejects_bad_format(raw):
    with pytest.raises(UserError):
        normalize_code(raw)


def test_missing_scheme_is_reported_before_other_problems():
    with pytest.raises(UserError) as ei:
        normalize_destination("www.example.com/페이지 1")
    assert ei.value.cause.startswith("http:// 또는 https://로 시작하는")
