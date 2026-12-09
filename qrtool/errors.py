"""담당자에게 그대로 보여 줄 수 있는 오류."""

from __future__ import annotations


class UserError(Exception):
    """입력이나 데이터 문제로 작업을 멈춘 경우. 원인과 재시도 방법을 함께 담는다."""

    def __init__(self, title: str, cause: str, retry: str):
        super().__init__(f"{title}: {cause}")
        self.title = title
        self.cause = cause
        self.retry = retry


RETRY_INPUT = (
    "이 실행에서는 아무것도 바뀌지 않았습니다. 같은 워크플로 화면에서 "
    "**Run workflow**를 다시 눌러 값을 고쳐 입력하세요."
)
