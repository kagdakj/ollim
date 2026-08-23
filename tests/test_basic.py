import pytest

from app import create_app
from app.extensions import db
from config import BASE_DIR, TestConfig, database_url


def test_relative_sqlite_url_is_resolved_from_project_directory():
    assert database_url("sqlite:///instance/ollim.db") == f"sqlite:///{BASE_DIR / 'instance' / 'ollim.db'}"


@pytest.fixture()
def app():
    app = create_app(TestConfig)
    with app.app_context():
        db.create_all()
        yield app
        db.session.remove()
        db.drop_all()


@pytest.fixture()
def client(app):
    return app.test_client()


def test_app_factory_creates_app(app):
    assert app is not None
    assert app.config["TESTING"] is True


def test_home_redirects_when_unauthenticated(client):
    resp = client.get("/")
    assert resp.status_code == 302
    assert "/auth/login" in resp.headers["Location"]


def test_register_login_and_home_flow(client):
    resp = client.post(
        "/auth/register",
        data={"username": "tester", "email": "tester@example.com", "password": "secret123"},
        follow_redirects=True,
    )
    assert resp.status_code == 200
    assert "tester".encode() in resp.data or "Ollim".encode() in resp.data

    client.get("/auth/logout")

    resp = client.post(
        "/auth/login",
        data={"identifier": "tester", "password": "secret123"},
        follow_redirects=True,
    )
    assert resp.status_code == 200

    resp = client.get("/")
    assert resp.status_code == 200


def test_register_rejects_short_password(client):
    resp = client.post(
        "/auth/register",
        data={"username": "shorty", "email": "shorty@example.com", "password": "123"},
        follow_redirects=True,
    )
    assert resp.status_code == 200
    assert "비밀번호".encode() in resp.data


def test_drive_index_requires_login(client):
    resp = client.get("/drive/")
    assert resp.status_code in (302, 308)


def test_app_can_be_mounted_under_a_url_prefix():
    class PrefixedTestConfig(TestConfig):
        URL_PREFIX = "/ollim"
        APPLICATION_ROOT = URL_PREFIX
        SESSION_COOKIE_PATH = URL_PREFIX

    app = create_app(PrefixedTestConfig)
    client = app.test_client()

    resp = client.get("/ollim/")
    assert resp.status_code == 302
    assert resp.headers["Location"].endswith("/ollim/auth/login")

    assert client.get("/").status_code == 404
