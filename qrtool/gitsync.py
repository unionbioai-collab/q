"""최신 원격 상태 위에서 작업을 적용하고 커밋·푸시한다.

푸시가 거절되면(다른 실행이 먼저 저장한 경우) 원격 최신 상태를 다시 받아 같은 작업을 처음부터
다시 적용한다. 그래서 동시에 여러 요청이 와도 앞선 항목이 덮어써지거나 사라지지 않는다.
"""

from __future__ import annotations

import os
import random
import subprocess
import time
from pathlib import Path
from typing import Callable, TypeVar

from .config import BOT_EMAIL, BOT_NAME, DATA_DIR, QR_DIR, README
from .errors import UserError

T = TypeVar("T")

MANAGED_PATHS = [DATA_DIR, QR_DIR, README]


def git(root: Path, *args: str, check: bool = True) -> subprocess.CompletedProcess:
    env = dict(os.environ)
    env.setdefault("GIT_AUTHOR_NAME", BOT_NAME)
    env.setdefault("GIT_AUTHOR_EMAIL", BOT_EMAIL)
    env.setdefault("GIT_COMMITTER_NAME", env["GIT_AUTHOR_NAME"])
    env.setdefault("GIT_COMMITTER_EMAIL", env["GIT_AUTHOR_EMAIL"])
    env["GIT_TERMINAL_PROMPT"] = "0"
    return subprocess.run(
        ["git", *args], cwd=root, env=env, check=check, capture_output=True, text=True, encoding="utf-8"
    )


def head(root: Path) -> str:
    return git(root, "rev-parse", "HEAD").stdout.strip()


def transaction(
    root: Path,
    apply: Callable[[], T],
    message: Callable[[T], str | None],
    *,
    remote: str = "origin",
    branch: str = "main",
    attempts: int = 8,
    paths: list[str] | None = None,
) -> tuple[T, str | None]:
    """apply()를 원격 최신 상태 위에서 실행하고 커밋·푸시. (결과, 커밋 SHA 또는 None)을 돌려준다.

    apply가 UserError를 던지면 작업 폴더를 원격 상태로 되돌리고 그대로 전달한다(아무것도 저장하지 않음).
    message(result)가 None이면 바뀐 것이 없다는 뜻으로 커밋하지 않는다.
    """
    paths = list(paths or MANAGED_PATHS)  # 이 작업이 바꾸는 파일·폴더(커밋·정리 대상)
    last_error = ""
    for attempt in range(1, attempts + 1):
        git(root, "fetch", "--quiet", remote, branch)
        git(root, "reset", "--quiet", "--hard", f"{remote}/{branch}")
        git(root, "clean", "-fdq", "--", *paths)
        try:
            result = apply()
        except BaseException:
            git(root, "reset", "--quiet", "--hard", f"{remote}/{branch}")
            git(root, "clean", "-fdq", "--", *paths)
            raise
        msg = message(result)
        existing = [p for p in paths if (root / p).exists()]  # 새 저장소에는 qr/ 폴더가 아직 없다
        if existing:
            git(root, "add", "--all", "--", *existing)
        staged = git(root, "diff", "--cached", "--quiet", check=False).returncode != 0
        if msg is None or not staged:
            git(root, "reset", "--quiet", "--hard", f"{remote}/{branch}")
            return result, None
        git(root, "commit", "--quiet", "-m", msg)
        push = git(root, "push", "--quiet", remote, f"HEAD:refs/heads/{branch}", check=False)
        if push.returncode == 0:
            return result, head(root)
        last_error = (push.stderr or push.stdout).strip()
        # 다른 실행이 먼저 푸시한 경우만 재시도. 권한·보호 규칙 거절([remote rejected])은 재시도해도 소용없다.
        raced = any(
            s in last_error
            for s in ("fetch first", "non-fast-forward", "failed to update ref", "cannot lock ref", "incorrect old value")
        )
        if not raced:
            break
        print(f"다른 실행이 먼저 저장해 다시 시도합니다({attempt}/{attempts}).", flush=True)
        time.sleep(random.uniform(1.0, 3.0) * min(attempt, 4))
    # 저장하지 못한 커밋·파일은 작업 폴더에서도 지워 원격 상태와 같게 둔다
    git(root, "reset", "--quiet", "--hard", f"{remote}/{branch}", check=False)
    git(root, "clean", "-fdq", "--", *paths, check=False)
    raise UserError(
        "변경 내용을 저장소에 저장하지 못했습니다",
        f"푸시 실패: {last_error[-500:] or '알 수 없는 오류'}",
        "잠시 후 같은 워크플로를 **Run workflow**로 다시 실행하세요. 저장되지 않았으므로 중복 발급되지 않습니다.",
    )
