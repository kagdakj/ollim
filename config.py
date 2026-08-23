import os
from pathlib import Path

from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parent
load_dotenv(BASE_DIR / ".env")


def _url_prefix(value):
    """Normalize an optional URL mount point, e.g. ``/ollim``."""
    value = (value or "").strip()
    if not value or value == "/":
        return ""
    return "/" + value.strip("/")


def database_url(value):
    """Resolve relative SQLite database files from the project directory."""
    value = value.strip()
    sqlite_prefix = "sqlite:///"
    if not value.startswith(sqlite_prefix):
        return value

    database_path = value[len(sqlite_prefix) :]
    if not database_path or database_path == ":memory:" or database_path.startswith(("/", "file:")):
        return value

    return f"{sqlite_prefix}{BASE_DIR / database_path}"


def sqlite_database_path(database_url_value):
    """Return the filesystem path for an ordinary SQLite URL, if applicable."""
    sqlite_prefix = "sqlite:///"
    if not database_url_value.startswith(sqlite_prefix):
        return None

    database_path = database_url_value[len(sqlite_prefix) :]
    if not database_path or database_path == ":memory:" or database_path.startswith("file:"):
        return None
    return Path(database_path)


class Config:
    """Ollim 기본 설정.

    개발 단계: SQLite + 로컬 디스크 저장.
    운영 단계로 갈 때 DATABASE_URL 을 PostgreSQL 로,
    STORAGE_ROOT 를 Object Storage 마운트 경로(또는 별도 파일 서비스)로 바꾸면 된다.
    """

    SECRET_KEY = os.environ.get("SECRET_KEY", "dev-secret-change-me")

    # Set URL_PREFIX when the app is served below a path such as /ollim.
    # Leave empty when it is served at the domain root.
    URL_PREFIX = _url_prefix(os.environ.get("URL_PREFIX"))
    APPLICATION_ROOT = URL_PREFIX or "/"
    SESSION_COOKIE_PATH = APPLICATION_ROOT

    SQLALCHEMY_DATABASE_URI = database_url(
        os.environ.get("DATABASE_URL", f"sqlite:///{BASE_DIR / 'instance' / 'ollim.db'}")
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
