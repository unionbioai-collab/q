"""공통 설정값."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

# 한국 표준시(일광절약시간 없음). Windows에는 IANA 시간대 DB가 없을 수 있어 고정 오프셋을 쓴다.
KST = timezone(timedelta(hours=9), "KST")

# 코드: 영문 소문자·숫자. 헷갈리는 글자(0/o, 1/l/i)와 모음을 빼서 우연한 단어가 생기지 않게 한다.
CODE_ALPHABET = "23456789bcdfghjkmnpqrstvwxz"
CODE_LENGTH = 6

DATA_DIR = "data/links"  # 코드별 관리 데이터(JSON)
QR_DIR = "qr"  # 발급 시 한 번 만들어 보관하는 QR 원본 파일
README = "README.md"

# QR 이미지
QR_BORDER = 4  # 흰 여백(모듈 수). QR 규격 최소값 4
QR_ERROR = "m"  # 최소 오류정정 수준. 같은 버전에 여유가 있으면 더 높은 수준으로 자동 상향
PNG_SCALE = 24  # PNG 한 모듈 = 24px (정수 픽셀)
PNG_DPI = 300  # 문서에 넣었을 때 기본 크기 약 8cm

MAX_URL_LENGTH = 2000
MAX_NAME_LENGTH = 60

# 워크플로 파일 이름(README 링크에 사용)
WORKFLOW_CREATE = "qr-create.yml"
WORKFLOW_UPDATE = "qr-update.yml"
WORKFLOW_DEPLOY = "deploy.yml"
WORKFLOW_ACCOUNT = "account.yml"

BOT_NAME = "github-actions[bot]"
BOT_EMAIL = "41898282+github-actions[bot]@users.noreply.github.com"


def now_kst() -> datetime:
    return datetime.now(KST).replace(microsecond=0)


def format_kst(iso: str) -> str:
    """ISO 시각 문자열을 'YYYY-MM-DD HH:MM' (KST)로 표시."""
    dt = datetime.fromisoformat(iso)
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=KST)
    return dt.astimezone(KST).strftime("%Y-%m-%d %H:%M")
