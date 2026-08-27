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

    # 프리픽스 밖으로 들어온 요청은 앱이 받지 않는다.
    # 그냥 client.get("/") 로는 이걸 표현할 수 없다. test_client 가 APPLICATION_ROOT 를
    # SCRIPT_NAME 에 넣어주기 때문에, 그 요청은 WSGI 상으로는 "프록시가 프리픽스를 떼고
    # 넘긴 /ollim/" 과 완전히 같은 모양이 되어 정상적으로 앱에 도달한다.
    assert client.get("/", environ_overrides={"SCRIPT_NAME": ""}).status_code == 404


def test_prefix_survives_a_proxy_that_sends_both_path_and_header():
    """프리픽스를 경로에 그대로 두면서 X-Forwarded-Prefix 도 같이 보내는 프록시 설정.

    nginx 에서 흔한 조합인데, 예전에는 이 경우 SCRIPT_NAME 만 보고 경로를 안 떼서
    모든 요청이 404 가 됐다.
    """

    class PrefixedTestConfig(TestConfig):
        URL_PREFIX = "/ollim"
        APPLICATION_ROOT = URL_PREFIX
        SESSION_COOKIE_PATH = URL_PREFIX

    client = create_app(PrefixedTestConfig).test_client()

    resp = client.get("/ollim/", headers={"X-Forwarded-Prefix": "/ollim"})
    assert resp.status_code == 302
    assert resp.headers["Location"].endswith("/ollim/auth/login")
