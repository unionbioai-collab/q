"""GitHub Actions 연동: 실행 요약, 출력값, 주석."""

from __future__ import annotations

import os

from .errors import UserError
from .render import esc


def in_actions() -> bool:
    return os.environ.get("GITHUB_ACTIONS") == "true"


def run_id() -> int | None:
    value = os.environ.get("GITHUB_RUN_ID", "").strip()
    return int(value) if value.isdigit() else None


def run_url() -> str | None:
    server, repo, rid = (os.environ.get(k) for k in ("GITHUB_SERVER_URL", "GITHUB_REPOSITORY", "GITHUB_RUN_ID"))
    if server and repo and rid:
        return f"{server}/{repo}/actions/runs/{rid}"
    return None


def _escape_data(s: str) -> str:
    return s.replace("%", "%25").replace("\r", "%0D").replace("\n", "%0A")


def _escape_prop(s: str) -> str:
    return _escape_data(s).replace(":", "%3A").replace(",", "%2C")


def annotate(level: str, title: str, message: str) -> None:
    """::error / ::warning / ::notice 주석. 사용자 입력이 들어가도 명령으로 해석되지 않게 이스케이프."""
    if in_actions():
        print(f"::{level} title={_escape_prop(title)}::{_escape_data(message)}", flush=True)
    else:
        print(f"[{level}] {title}: {message}", flush=True)


def summary(markdown: str) -> None:
    path = os.environ.get("GITHUB_STEP_SUMMARY")
    if path:
        with open(path, "a", encoding="utf-8") as fh:
            fh.write(markdown.rstrip() + "\n\n")


def output(key: str, value: str) -> None:
    path = os.environ.get("GITHUB_OUTPUT")
    if path:
        if "\n" in value or "\r" in value:
            raise ValueError("출력값은 한 줄이어야 합니다")
        with open(path, "a", encoding="utf-8") as fh:
            fh.write(f"{key}={value}\n")


def failure_summary(job_title: str, err: UserError) -> str:
    # 원인에는 사용자 입력이 섞일 수 있으므로 HTML 블록 안에 이스케이프해서 넣는다.
    return (
        f"## ❌ {job_title} 실패 — {esc(err.title)}\n\n"
        f"<p><b>원인:</b> {esc(err.cause)}</p>\n\n"
        f"**다시 하는 방법:** {err.retry}\n"
    )
