import os
from pathlib import Path

from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parent
load_dotenv(BASE_DIR / ".env")


class Config:
    """Ollim 기본 설정.

    개발 단계: SQLite + 로컬 디스크 저장.
    운영 단계로 갈 때 DATABASE_URL 을 PostgreSQL 로,
    STORAGE_ROOT 를 Object Storage 마운트 경로(또는 별도 파일 서비스)로 바꾸면 된다.
    """

    SECRET_KEY = os.environ.get("SECRET_KEY", "dev-secret-change-me")

    SQLALCHEMY_DATABASE_URI = os.environ.get(
        "DATABASE_URL", f"sqlite:///{BASE_DIR / 'instance' / 'ollim.db'}"
    )
    SQLALCHEMY_TRACK_MODIFICATIONS = False

    # 실제 파일 바이너리가 저장되는 루트 디렉터리.
    # 구조: storage/users/<user_id>/files/<xx>/<uuid>.<ext>
    #      storage/communities/<community_id>/media/...
    STORAGE_ROOT = str(BASE_DIR / os.environ.get("STORAGE_ROOT", "storage"))

    # 요청 하나당 업로드 최대 용량 (기본 500MB, 필요에 맞게 조정)
    MAX_CONTENT_LENGTH = 500 * 1024 * 1024

    # 한 페이지에서 기본으로 보여줄 개수
    POSTS_PER_PAGE = 20
    FILES_PER_PAGE = 60


class TestConfig(Config):
    TESTING = True
    SQLALCHEMY_DATABASE_URI = "sqlite:///:memory:"
    WTF_CSRF_ENABLED = False
