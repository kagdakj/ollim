import pytest

from app import create_app
from app.extensions import db
from config import TestConfig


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
