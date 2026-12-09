"""배포된(또는 로컬에서 띄운) 이동 페이지를 받아 목적지를 읽어 낸다."""

from __future__ import annotations

import http.client
import json
import re
import time
import urllib.error
import urllib.request
from dataclasses import dataclass
from html.parser import HTMLParser


@dataclass
class Targets:
    js: str | None = None  # location.replace(...) 대상
    meta: str | None = None  # meta refresh 대상
    link: str | None = None  # '바로 열기' 링크

    def all_equal(self, expected: str) -> bool:
        return self.js == expected and self.meta == expected and self.link == expected


class _Parser(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.t = Targets()
        self._in_script = False
        self._script = ""

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        if tag == "meta" and (a.get("http-equiv") or "").lower() == "refresh":
            m = re.match(r"\s*\d+\s*;\s*url=(.*)$", a.get("content") or "", re.I | re.S)
            if m:
                self.t.meta = m.group(1).strip()
        elif tag == "a" and a.get("id") == "open":
            self.t.link = a.get("href")
        elif tag == "script":
            self._in_script = True

    def handle_endtag(self, tag):
        if tag == "script":
            self._in_script = False
            m = re.search(r"location\.replace\((\".*?(?<!\\)\")\)", self._script, re.S)
            if m and self.t.js is None:
                self.t.js = json.loads(m.group(1))
            self._script = ""

    def handle_data(self, data):
        if self._in_script:
            self._script += data


def parse(html_text: str) -> Targets:
    p = _Parser()
    p.feed(html_text)
    return p.t


def fetch(url: str, timeout: float = 20, attempts: int = 6) -> tuple[int, bytes, str]:
    """GET. 연결이 끊기는 일시적 네트워크 오류는 몇 번 다시 시도한다."""
    req = urllib.request.Request(url, headers={"User-Agent": "qrtool-check", "Cache-Control": "no-cache"})
    for attempt in range(attempts):
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                return resp.status, resp.read(), resp.headers.get("Content-Type", "")
        except urllib.error.HTTPError as exc:
            return exc.code, exc.read(), exc.headers.get("Content-Type", "")
        except (ConnectionError, http.client.RemoteDisconnected, urllib.error.URLError, TimeoutError):
            if attempt == attempts - 1:
                raise
            time.sleep(0.2 * (attempt + 1))
    raise AssertionError("unreachable")
