"""HTML·README·실행 결과 요약 생성. 사용자 입력은 모두 이스케이프해서 출력한다."""

from __future__ import annotations

import html
import json
from dataclasses import dataclass
from urllib.parse import quote, urlsplit

from .config import WORKFLOW_CREATE, WORKFLOW_DEPLOY, WORKFLOW_UPDATE, format_kst
from .store import Entry


def esc(text: str) -> str:
    """HTML 본문·속성 어디에 넣어도 안전한 이스케이프."""
    return html.escape(text, quote=True)


def js_string(text: str) -> str:
    """<script> 안에 넣어도 안전한 JS 문자열 리터럴."""
    return (
        json.dumps(text, ensure_ascii=True)
        .replace("<", "\\u003c")
        .replace(">", "\\u003e")
        .replace("&", "\\u0026")
    )


_PAGE_STYLE = """
body{margin:0;font-family:-apple-system,BlinkMacSystemFont,"Apple SD Gothic Neo","Malgun Gothic",sans-serif;
background:#fff;color:#111;display:flex;min-height:100vh;align-items:center;justify-content:center}
main{max-width:30rem;padding:2rem 1.5rem;text-align:center}
.t{font-size:1.1rem;margin:0 0 1.5rem}
.btn{display:inline-block;padding:.9rem 2.2rem;border-radius:.5rem;background:#111;color:#fff;
text-decoration:none;font-weight:600;font-size:1.05rem}
.u{margin:1.5rem 0 0;font-size:.8rem;color:#666;word-break:break-all}
""".strip()


def redirect_html(entry: Entry) -> str:
    """코드별 이동 페이지. JS로 즉시 이동, JS가 꺼져 있으면 meta refresh, 둘 다 안 되면 '바로 열기'."""
    dest = entry.destination
    attr = esc(dest)
    return f"""<!DOCTYPE html>
<html lang="ko">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="robots" content="noindex, nofollow">
<title>페이지로 이동 중</title>
<script>location.replace({js_string(dest)});</script>
<meta http-equiv="refresh" content="0; url={attr}">
<style>{_PAGE_STYLE}</style>
</head>
<body>
<main>
<p class="t">연결된 페이지로 이동하고 있습니다.</p>
<p><a class="btn" id="open" href="{attr}">바로 열기</a></p>
<p class="u">{attr}</p>
</main>
</body>
</html>
"""


def not_found_html(base_path: str) -> str:
    """등록되지 않은 주소. 대문자로 입력했거나 끝의 /가 빠진 경우만 소문자 주소로 다시 시도한다."""
    return f"""<!DOCTYPE html>
<html lang="ko">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="robots" content="noindex, nofollow">
<title>찾을 수 없는 QR 주소</title>
<script>
(function () {{
  var base = {js_string(base_path)};
  var p = location.pathname;
  if (p.indexOf(base) !== 0) return;
  var rest = p.slice(base.length);
  var m = /^([A-Za-z0-9]{{6}})\\/?$/.exec(rest);
  if (m && m[1] !== m[1].toLowerCase()) {{
    location.replace(base + m[1].toLowerCase() + "/" + location.search + location.hash);
  }}
}})();
</script>
<style>{_PAGE_STYLE}</style>
</head>
<body>
<main>
<p class="t">등록되지 않았거나 잘못 입력된 QR 주소입니다.</p>
<p class="u">인쇄물의 QR을 다시 스캔해 주세요.</p>
</main>
</body>
</html>
"""


def index_html() -> str:
    return f"""<!DOCTYPE html>
<html lang="ko">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="robots" content="noindex, nofollow">
<title>인쇄물 QR</title>
<style>{_PAGE_STYLE}</style>
</head>
<body>
<main>
<p class="t">인쇄물 QR 이동용 주소입니다.</p>
<p class="u">브로셔나 전시 패널의 QR을 스캔하면 연결된 페이지가 열립니다.</p>
</main>
</body>
</html>
"""


# ---- 저장소 링크 ---------------------------------------------------------------------------


@dataclass(frozen=True)
class Repo:
    slug: str  # "owner/name"
    server_url: str = "https://github.com"
    branch: str = "main"

    @property
    def url(self) -> str:
        return f"{self.server_url}/{self.slug}"

    def workflow(self, filename: str) -> str:
        return f"{self.url}/actions/workflows/{filename}"

    @property
    def actions(self) -> str:
        return f"{self.url}/actions"

    def history(self, path: str) -> str:
        return f"{self.url}/commits/{self.branch}/{quote(path)}"

    def blob(self, path: str) -> str:
        return f"{self.url}/blob/{self.branch}/{quote(path)}"

    @property
    def pages_url(self) -> str:
        """GitHub Pages 기본 주소(사용자 지정 도메인 없음): https://<owner>.github.io/<name>/"""
        owner, name = self.slug.split("/", 1)
        host = f"{owner.lower()}.github.io"
        return f"https://{host}/" if name.lower() == host else f"https://{host}/{name}/"


def _link(href: str, text: str) -> str:
    return f'<a href="{esc(href)}">{esc(text)}</a>'


def _sorted(entries: dict[str, Entry]) -> list[Entry]:
    return sorted(entries.values(), key=lambda e: (e.created_at, e.code), reverse=True)


def entry_rows(entries: dict[str, Entry], repo: Repo) -> list[str]:
    rows = []
    for e in _sorted(entries):
        # 한글은 글자마다 줄바꿈될 수 있어 칸이 많으면 관리명 칸이 한 글자 폭으로 눌린다.
        # 그래서 칸을 셋으로 줄이고, 관리명·파일 칸은 줄바꿈하지 않게 한다(GitHub가 nowrap 속성은 남긴다).
        history = repo.history(f"data/links/{e.code}.json")
        rows.append(
            "<tr>"
            f"<td nowrap><b>{esc(e.name)}</b><br>코드 <code>{esc(e.code)}</code><br>{esc(format_kst(e.updated_at))}</td>"
            f"<td>단축주소 {_link(e.short_url, e.short_url)}<br>현재 목적지 {_link(e.destination, e.destination)}</td>"
            f"<td nowrap>{_link(e.svg_url, 'SVG')} · {_link(e.png_url, 'PNG')}<br>{_link(history, '변경 이력')}</td>"
            "</tr>"
        )
    return rows


def readme(entries: dict[str, Entry], repo: Repo) -> str:
    """저장소 첫 화면. 데이터에서만 만들어지므로 같은 데이터면 항상 같은 내용이 나온다."""
    if entries:
        latest = max(entries.values(), key=lambda e: e.updated_at)
        count_line = f"총 {len(entries)}개 · 마지막 변경 {format_kst(latest.updated_at)} (한국 시간)"
        table = "\n".join(
            [
                "<table>",
                "<thead><tr><th nowrap>관리명 · 코드 · 최종 변경일</th>"
                "<th>단축주소(QR에 담긴 주소) · 현재 목적지</th><th nowrap>QR 파일</th></tr></thead>",
                "<tbody>",
                *entry_rows(entries, repo),
                "</tbody>",
                "</table>",
            ]
        )
    else:
        count_line = "아직 발급한 QR이 없습니다. 위의 **관리 페이지**에서 시작하세요."
        table = ""

    return f"""# 인쇄물 QR 관리

브로셔·전시 패널에 인쇄한 QR이 어떤 페이지를 열지 관리합니다.
QR 이미지는 한 번 발급하면 바뀌지 않고, 연결할 웹페이지나 PDF(목적지)는 인쇄 후에도 언제든 바꿀 수 있습니다.

### **[관리 페이지 →]({repo.pages_url}admin/)**

담당자 아이디·비밀번호로 로그인해 QR 발급, 목적지 변경, 파일 받기를 한 화면에서 합니다. 계정은 저장소 관리자가 만들어 줍니다.

GitHub 계정(저장소 쓰기 권한)으로 직접 하려면:

| 하고 싶은 일 | 여기를 누르세요 |
|---|---|
| 새 인쇄물에 넣을 QR 만들기 | [새 QR 발급 →]({repo.workflow(WORKFLOW_CREATE)}) |
| 이미 인쇄한 QR이 열 페이지 바꾸기 | [목적지 변경 →]({repo.workflow(WORKFLOW_UPDATE)}) |
| 방금 실행한 작업 결과 보기 | [실행 결과 확인 →]({repo.actions}) |
| 사이트가 안 열릴 때 다시 배포 | [사이트 재배포 →]({repo.workflow(WORKFLOW_DEPLOY)}) |
| 처음 쓰는 분 · 자세한 방법 | [운영 안내](docs/운영안내.md) |

링크를 연 뒤 오른쪽의 **Run workflow** 버튼을 누르고 칸을 채워 실행합니다.

> [!WARNING]
> 공개 저장소입니다. 관리명·목적지 주소·변경 이력을 누구나 볼 수 있으니 내부 문서 주소나 비공개 정보는 넣지 마세요.

## QR 목록

{count_line}

관리명으로 찾을 때는 브라우저 찾기(Ctrl+F)를 쓰세요. **SVG**는 브로셔 편집용, **PNG**는 문서용입니다. 링크를 열고 마우스 오른쪽 버튼 → 다른 이름으로 저장.

{table}

<!-- 이 파일은 data/links/의 데이터로 자동 생성됩니다. 직접 고치지 마세요. -->
"""


# ---- GitHub Actions 실행 결과 요약 -------------------------------------------------------


def _kv_table(rows: list[tuple[str, str]]) -> str:
    body = "".join(f"<tr><th align=\"left\">{esc(k)}</th><td>{v}</td></tr>" for k, v in rows)
    return f"<table>{body}</table>"


def entry_summary(entry: Entry, repo: Repo | None, *, previous: str | None = None) -> str:
    rows = [
        ("관리명", esc(entry.name)),
        ("코드", f"<code>{esc(entry.code)}</code>"),
        ("단축주소 (QR에 담긴 주소)", _link(entry.short_url, entry.short_url)),
    ]
    if previous is not None:
        rows.append(("이전 목적지", esc(previous)))
    rows += [
        ("현재 목적지", _link(entry.destination, entry.destination)),
        ("최종 변경", esc(format_kst(entry.updated_at)) + " (한국 시간)"),
        ("SVG (브로셔 편집용)", _link(entry.svg_url, entry.svg_url)),
        ("PNG (문서용)", _link(entry.png_url, entry.png_url)),
    ]
    if repo:
        rows.append(("변경 이력", _link(repo.history(f"data/links/{entry.code}.json"), "이 코드의 변경 이력")))
    return _kv_table(rows)


def host_of(url: str) -> str:
    try:
        return urlsplit(url).hostname or ""
    except ValueError:
        return ""
