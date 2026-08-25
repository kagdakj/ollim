"""이번 작업에서 고친/추가한 동작에 대한 회귀 테스트.

- 알림 읽음 처리 (안 읽은 알림이 한 화면에 안 들어갈 때도 뱃지가 사라져야 한다)
- 업로드 MIME 판별 (브라우저가 octet-stream 을 보내도 음악/영상으로 인식돼야 한다)
- 폴더째 업로드 (폴더 구조가 그대로 만들어지고, 사용자 루트를 벗어나지 않아야 한다)
- 영상 링크 임베드 (화이트리스트한 제공자만, 우리가 조립한 주소로만)
"""

import io
import os

import pytest

from app import create_app
from app.extensions import db
from config import TestConfig


@pytest.fixture()
def app(tmp_path):
    class Cfg(TestConfig):
        STORAGE_ROOT = str(tmp_path / "storage")

    application = create_app(Cfg)
    with application.app_context():
        db.create_all()
        yield application
        db.session.remove()
        db.drop_all()


@pytest.fixture()
def client(app):
    return app.test_client()


def register(client, name):
    return client.post(
        "/auth/register",
        data={"username": name, "email": f"{name}@example.com", "password": "secret123"},
        follow_redirects=True,
    )


# ---------- 알림 ----------


def test_notifications_page_clears_the_badge_even_past_one_page(app, client):
    """안 읽은 알림이 한 화면(50개)을 넘어도 알림함을 열면 뱃지가 0이 되어야 한다.

    예전에는 화면에 실린 50개만 읽음 처리해서, 51번째부터는 목록에 뜨지도 않으면서
    뱃지 숫자만 영원히 남았다.
    """
    from app.social.models import Notification
    from app.social.routes import PAGE_SIZE
    from app.users.models import User

    register(client, "alice")
    client.post("/auth/logout", follow_redirects=True)
    register(client, "bob")
    client.post("/auth/logout", follow_redirects=True)

    alice = User.query.filter_by(username="alice").one()
    bob = User.query.filter_by(username="bob").one()

    overflow = PAGE_SIZE + 20
    for i in range(overflow):
        db.session.add(Notification(user_id=alice.id, type="like", actor_id=bob.id, post_id=i + 1))
    db.session.commit()

    client.post(
        "/auth/login",
        data={"identifier": "alice", "password": "secret123"},
        follow_redirects=True,
    )
    assert client.get("/social/notifications/unread-count").get_json()["count"] == overflow

    assert client.get("/social/notifications").status_code == 200

    db.session.expire_all()
    assert client.get("/social/notifications/unread-count").get_json()["count"] == 0


def test_notifications_page_highlights_what_was_new_on_this_visit(app, client):
    """읽음 처리는 즉시 하되, 이번에 새로 본 알림은 이 화면에서 강조되어야 한다."""
    from app.social.models import Notification
    from app.users.models import User

    register(client, "alice")
    alice = User.query.filter_by(username="alice").one()
    db.session.add(Notification(user_id=alice.id, type="achievement"))
    db.session.commit()

    body = client.get("/social/notifications").get_data(as_text=True)
    assert "notification-unread" in body

    # 두 번째 방문에는 더 이상 새 알림이 아니다.
    body = client.get("/social/notifications").get_data(as_text=True)
    assert "notification-unread" not in body


# ---------- 업로드 MIME ----------


@pytest.mark.parametrize(
    "filename, expected_prefix",
    [
        ("song.mp3", "audio/"),
        ("song.m4a", "audio/"),
        ("song.flac", "audio/"),
        ("clip.mp4", "video/"),
        ("clip.mkv", "video/"),
        ("clip.mov", "video/"),
        ("photo.jpg", "image/"),
    ],
)
def test_extension_wins_over_a_generic_browser_content_type(app, filename, expected_prefix):
    """브라우저는 자기가 모르는 형식에 octet-stream 을 보낸다. 그때는 확장자를 믿어야 한다.

    예전에는 브라우저가 준 값을 먼저 써서, 음악을 올려도 is_audio 가 False 가 되고
    게시물에 플레이어 대신 다운로드 카드만 떴다.
    """
    from app.drive.services import guess_mime

    assert guess_mime(filename, "application/octet-stream").startswith(expected_prefix)
    assert guess_mime(filename, None).startswith(expected_prefix)


def test_uploaded_audio_is_recognised_as_audio(app, client):
    from app.drive.models import File

    register(client, "alice")
    resp = client.post(
        "/drive/_upload",
        data={
            "path": "",
            "files": (io.BytesIO(b"RIFF....WAVE"), "song.wav", "application/octet-stream"),
        },
        headers={"X-Requested-With": "fetch"},
        content_type="multipart/form-data",
    )
    assert resp.get_json()["stored"] == 1

    stored = File.query.one()
    assert stored.is_audio, f"expected audio, got {stored.mime_type!r}"


# ---------- 폴더째 업로드 ----------


def test_folder_upload_recreates_the_directory_structure(app, client):
    """폴더를 통째로 올리면 그 안의 폴더 구조가 드라이브에 그대로 만들어져야 한다."""
    from app.drive.models import File
    from app.drive.services import user_abs_path

    register(client, "alice")

    for rel_dir, name in [
        ("휴가 앨범", "표지.png"),
        ("휴가 앨범/1일차", "바다.png"),
        ("휴가 앨범/1일차/저녁", "노을.png"),
    ]:
        resp = client.post(
            "/drive/_upload",
            data={"path": rel_dir, "files": (io.BytesIO(b"x" * 16), name, "image/png")},
            headers={"X-Requested-With": "fetch"},
            content_type="multipart/form-data",
        )
        assert resp.get_json()["stored"] == 1, resp.get_json()

    root = user_abs_path("alice", "")
    assert os.path.isfile(os.path.join(root, "휴가 앨범", "표지.png"))
    assert os.path.isfile(os.path.join(root, "휴가 앨범", "1일차", "바다.png"))
    assert os.path.isfile(os.path.join(root, "휴가 앨범", "1일차", "저녁", "노을.png"))

    paths = sorted(f.storage_path for f in File.query.all())
    assert paths == [
        "alice/휴가 앨범/1일차/바다.png",
        "alice/휴가 앨범/1일차/저녁/노을.png",
        "alice/휴가 앨범/표지.png",
    ]


def test_folder_upload_cannot_escape_the_user_root(app, client):
    """경로 조각은 클라이언트가 보낸 값이다. 루트를 벗어나거나 예약된 이름을 만들 수 없어야 한다."""
    from app.drive.models import File

    register(client, "alice")
    resp = client.post(
        "/drive/_upload",
        data={"path": "../../../etc", "files": (io.BytesIO(b"x"), "passwd", "text/plain")},
        headers={"X-Requested-With": "fetch"},
        content_type="multipart/form-data",
    )
    assert resp.get_json()["stored"] == 1
    assert File.query.one().storage_path == "alice/etc/passwd"


def test_reserved_folder_segments_are_corrected_not_rejected(app):
    """폴더 하나 이름이 이상하다고 업로드 전체를 실패시키지 않는다. 이름을 교정한다."""
    from app.drive.services import safe_folder_path

    assert safe_folder_path("휴가/2024") == "휴가/2024"
    assert safe_folder_path("../../etc") == "etc"
    assert safe_folder_path("/절대/경로/") == "절대/경로"
    assert safe_folder_path("a\\b\\c") == "a/b/c"
    # 예약된 이름은 만들어도 목록에 안 보이거나 라우트와 충돌한다 -> 접두어를 붙여 교정.
    assert safe_folder_path("_upload") == "file_upload"
    assert safe_folder_path(".git") == "file_git"
    assert safe_folder_path("CON") == "file_CON"
    assert safe_folder_path("") == ""


# ---------- 영상 링크 임베드 ----------


@pytest.mark.parametrize(
    "url, expected",
    [
        (
            "https://www.youtube.com/watch?v=dQw4w9WgXcQ",
            "https://www.youtube-nocookie.com/embed/dQw4w9WgXcQ",
        ),
        (
            "https://youtu.be/dQw4w9WgXcQ?t=42",
            "https://www.youtube-nocookie.com/embed/dQw4w9WgXcQ",
        ),
        (
            "https://www.youtube.com/shorts/abc_123-XY",
            "https://www.youtube-nocookie.com/embed/abc_123-XY",
        ),
        ("https://www.nicovideo.jp/watch/sm9", "https://embed.nicovideo.jp/watch/sm9"),
        ("https://nico.ms/sm38888888", "https://embed.nicovideo.jp/watch/sm38888888"),
        ("https://vimeo.com/76979871", "https://player.vimeo.com/video/76979871"),
    ],
)
def test_known_providers_get_an_in_site_player(url, expected):
    from app.utils.embeds import embed_for

    embed = embed_for(url)
    assert embed is not None and embed.url == expected


@pytest.mark.parametrize(
    "url",
    [
        "https://evil.example.com/watch?v=abc",
        "javascript:alert(1)",
        "data:text/html,<script>alert(1)</script>",
        'https://youtube.com/watch?v="><script>alert(1)</script>',
        "https://www.nicovideo.jp/watch/not-an-id",
        "https://vimeo.com/notanumber",
        "ftp://example.com/a.mp4",
        "",
    ],
)
def test_unknown_or_hostile_links_are_not_embedded(url):
    """임베드 주소는 우리가 제공자별로 조립한 것만 나간다. 임의의 주소를 iframe 에 넣지 않는다."""
    from app.utils.embeds import embed_for

    assert embed_for(url) is None


def test_direct_media_links_use_the_browser_player():
    from app.utils.embeds import embed_for

    assert embed_for("https://example.com/a/clip.mp4").kind == "video"
    assert embed_for("https://example.com/a/song.mp3").kind == "audio"


def test_embeds_are_extracted_from_post_text_without_duplicates():
    from app.utils.embeds import extract_embeds

    text = (
        "이거 보세요 https://youtu.be/dQw4w9WgXcQ 그리고\n"
        "https://www.nicovideo.jp/watch/sm9 도요.\n"
        "https://www.youtube.com/watch?v=dQw4w9WgXcQ (같은 영상)"
    )
    found = extract_embeds(text)
    assert [e.provider for e in found] == ["YouTube", "니코니코 동화"]


def test_post_page_renders_the_player_for_a_pasted_link(app, client):
    """붙여넣은 링크가 실제로 게시물 화면에서 플레이어로 나오는지 (템플릿까지 확인)."""
    register(client, "alice")
    client.post(
        "/posts/new",
        data={"content": "노래 https://www.youtube.com/watch?v=dQw4w9WgXcQ 들어보세요"},
        follow_redirects=True,
    )

    body = client.get("/posts/1").get_data(as_text=True)
    assert "https://www.youtube-nocookie.com/embed/dQw4w9WgXcQ" in body
    assert "<iframe" in body


# ---------- 마크다운 ----------


def test_bare_urls_become_links():
    from app.utils.markdown import render_markdown

    html = str(render_markdown("보세요 https://example.com/page 여기"))
    assert '<a href="https://example.com/page"' in html


def test_markdown_does_not_format_inside_code_or_relink_url_of_a_markdown_link():
    from app.utils.markdown import render_markdown

    html = str(render_markdown("`**굵게아님**` 그리고 [글](https://example.com/a)"))
    assert "<strong>" not in html
    assert html.count("<a ") == 1


def test_markdown_still_escapes_html():
    from app.utils.markdown import render_markdown

    html = str(render_markdown("<script>alert(1)</script>"))
    assert "<script>" not in html
    assert "&lt;script&gt;" in html
