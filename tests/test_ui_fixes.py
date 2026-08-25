"""이번 작업에서 고친 화면 동작들에 대한 회귀 테스트.

- 영상 첨부의 미리보기 한 장(포스터): 주인만 올릴 수 있고, 볼 수 있는 사람은 누구나 받는다
- 본문에 붙여넣은 영상 주소: 플레이어로 바뀌었으면 글에서는 지운다
- 프로필/커뮤니티 배너: 사진 업로드 + 비율/위치 저장 (범위를 벗어난 값은 잘라낸다)
- 안 읽은 개수 API: 뒤로가기(bfcache)로 되살아난 화면이 뱃지만 다시 맞출 수 있어야 한다
- 모바일 내비게이션: 메뉴가 두 벌로 갈라지지 않고, 커뮤니티가 하단 탭바에서 보인다
"""

import io

import pytest
from PIL import Image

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


def login(client, name):
    return client.post(
        "/auth/login",
        data={"username": name, "password": "secret123"},
        follow_redirects=True,
    )


def png_bytes(color=(120, 160, 200), size=(64, 40)):
    buf = io.BytesIO()
    Image.new("RGB", size, color).save(buf, "PNG")
    return buf.getvalue()


def make_video_post(client, filename="clip.mp4"):
    """영상 하나만 붙인 게시물을 만들고 (post_id, file_id) 를 돌려준다."""
    from app.drive.models import File
    from app.posts.models import Post

    client.post(
        "/posts/new",
        data={
            "title": "영상",
            "quick_upload": (io.BytesIO(b"\x00\x00\x00\x18ftypmp42"), filename, "video/mp4"),
        },
        content_type="multipart/form-data",
        follow_redirects=True,
    )
    file = File.query.filter(File.storage_path.like(f"%{filename}")).one()
    assert file.is_video
    return Post.query.order_by(Post.id.desc()).first().id, file.id


# ---------- 영상 미리보기(포스터) ----------


def test_video_poster_is_missing_until_someone_uploads_one(app, client):
    """포스터가 아직 없으면 404 여야 한다. 화면 쪽 스크립트가 그걸 신호로 직접 만들어 올린다."""
    register(client, "alice")
    _, file_id = make_video_post(client)

    assert client.get(f"/posts/file/{file_id}/poster").status_code == 404


def test_owner_can_upload_a_poster_and_everyone_else_can_see_it(app, client):
    register(client, "alice")
    _, file_id = make_video_post(client)

    resp = client.post(
        f"/posts/file/{file_id}/poster",
        data={"poster": (io.BytesIO(png_bytes()), "poster.png", "image/png")},
        content_type="multipart/form-data",
        headers={"X-Requested-With": "fetch"},
    )
    assert resp.status_code == 200, resp.data
    assert resp.get_json()["ok"] is True

    # 다른 사람도 게시물을 볼 수 있으면 미리보기도 받을 수 있어야 한다.
    client.post("/auth/logout", follow_redirects=True)
    register(client, "bob")
    got = client.get(f"/posts/file/{file_id}/poster")
    assert got.status_code == 200
    assert got.mimetype == "image/webp"


def test_other_people_cannot_replace_someone_elses_poster(app, client):
    """미리보기는 그 영상을 대표하는 그림이다. 아무나 바꿔 끼울 수 있으면 안 된다."""
    register(client, "alice")
    _, file_id = make_video_post(client)
    client.post("/auth/logout", follow_redirects=True)

    register(client, "bob")
    resp = client.post(
        f"/posts/file/{file_id}/poster",
        data={"poster": (io.BytesIO(png_bytes((255, 0, 0))), "x.png", "image/png")},
        content_type="multipart/form-data",
        headers={"X-Requested-With": "fetch"},
    )
    assert resp.status_code == 403


def test_poster_rejects_things_that_are_not_images(app, client):
    register(client, "alice")
    _, file_id = make_video_post(client)

    resp = client.post(
        f"/posts/file/{file_id}/poster",
        data={"poster": (io.BytesIO(b"not an image at all"), "poster.png", "image/png")},
        content_type="multipart/form-data",
        headers={"X-Requested-With": "fetch"},
    )
    assert resp.status_code == 400
    assert client.get(f"/posts/file/{file_id}/poster").status_code == 404


def test_anonymous_share_page_still_renders_a_video(app, client):
    """공유 링크 화면은 로그인 없이 열린다.

    미리보기 배선이 current_user 를 그냥 참조하면 이 화면이 통째로 500 이 난다
    (로그인 정보 자체가 없는 컨텍스트라서). 로그인하지 않았으면 배선을 걸지 않아야 한다.
    """
    from app.drive.models import File, ShareLink

    register(client, "alice")
    _, file_id = make_video_post(client)

    client.post(
        "/drive/_share/create",
        data={"target_type": "file", "file_id": str(file_id), "permission": "viewer"},
        follow_redirects=True,
    )
    token = ShareLink.query.one().token

    client.post("/auth/logout", follow_redirects=True)
    resp = client.get(f"/s/{token}")
    assert resp.status_code == 200, resp.data[:500]
    page = resp.get_data(as_text=True)
    assert "<video" in page
    # 로그인 정보가 없는 화면에서는 포스터를 올릴 곳도, 받을 곳도 없다.
    assert "data-poster-upload" not in page
    assert File.query.get(file_id) is not None


def test_grids_render_a_poster_slot_for_video_posts(app, client):
    """프로필 그리드가 영상 게시물을 '아무것도 없는 검은 칸'이 아니라 미리보기 자리로 그린다."""
    register(client, "alice")
    make_video_post(client)

    page = client.get("/u/alice").get_data(as_text=True)
    assert "data-video-poster" in page
    assert "video-thumb" in page


# ---------- 본문의 영상 주소 ----------


def test_embedded_video_link_is_removed_from_the_body(app):
    from app.utils.markdown import render_markdown

    text = "이거 봐\nhttps://www.youtube.com/watch?v=dQw4w9WgXcQ&t=30s\n대박"
    plain = render_markdown(text)
    hidden = render_markdown(text, hide_embedded=True)

    assert "youtube.com/watch" in plain, "기본 동작(그냥 링크)은 그대로여야 한다"
    assert "youtube.com" not in hidden
    assert "이거 봐" in hidden and "대박" in hidden


def test_a_body_that_is_only_a_video_link_becomes_empty(app):
    """주소 한 줄만 적은 글은, 주소를 빼고 나면 빈 문단이 남으면 안 된다 (플레이어 위 빈 공간)."""
    from app.utils.markdown import render_markdown

    assert str(render_markdown("https://youtu.be/dQw4w9WgXcQ", hide_embedded=True)) == ""


def test_ordinary_links_and_labelled_links_survive(app):
    from app.utils.markdown import render_markdown

    kept = render_markdown("자료 https://example.com/doc 참고", hide_embedded=True)
    assert "example.com/doc" in kept

    # 사용자가 직접 글자를 달아둔 링크는 "주소가 튀어나온 것"이 아니므로 지우지 않는다.
    labelled = render_markdown("[영상 보기](https://youtu.be/dQw4w9WgXcQ)", hide_embedded=True)
    assert "영상 보기" in labelled and "youtu.be" in labelled


def test_the_same_video_written_two_ways_is_removed_both_times(app):
    from app.utils.markdown import render_markdown

    out = render_markdown(
        "https://youtu.be/dQw4w9WgXcQ 랑 https://www.youtube.com/watch?v=dQw4w9WgXcQ",
        hide_embedded=True,
    )
    assert "youtu.be" not in out and "youtube.com" not in out


# ---------- 배너 ----------


def test_profile_banner_accepts_an_uploaded_image(app, client):
    from app.users.models import ProfileCustomization, User

    register(client, "alice")
    resp = client.post(
        "/u/alice/edit",
        data={
            "display_name": "Alice",
            "bio": "",
            "banner_action": "upload",
            "banner_upload": (io.BytesIO(png_bytes()), "banner.png", "image/png"),
            "banner_ratio": "3.0",
            "banner_focus_y": "20",
        },
        content_type="multipart/form-data",
        follow_redirects=True,
    )
    assert resp.status_code == 200

    alice = User.query.filter_by(username="alice").one()
    custom = ProfileCustomization.query.filter_by(user_id=alice.id).one()
    assert custom.banner_file_id is not None
    assert custom.banner_ratio == pytest.approx(3.0)
    assert custom.banner_focus_y == 20

    served = client.get("/u/_banner/alice")
    assert served.status_code == 200

    # 프로필 화면이 그 사진을, 정해준 비율/위치로 그린다.
    page = client.get("/u/alice").get_data(as_text=True)
    assert "/u/_banner/alice" in page
    assert "aspect-ratio: 3.00" in page
    assert "object-position: 50% 20%" in page


def test_banner_shape_values_are_clamped(app, client):
    """비율/위치는 style= 안으로 그대로 들어간다. 범위를 벗어난 값이 들어오면 잘라내야 한다."""
    from app.users.models import ProfileCustomization, User

    register(client, "alice")
    client.post(
        "/u/alice/edit",
        data={"display_name": "Alice", "banner_ratio": "999", "banner_focus_y": "-40"},
        follow_redirects=True,
    )
    alice = User.query.filter_by(username="alice").one()
    custom = ProfileCustomization.query.filter_by(user_id=alice.id).one()
    assert custom.banner_ratio == pytest.approx(ProfileCustomization.RATIO_MAX)
    assert custom.banner_focus_y == 0


def test_banner_removal_falls_back_to_the_colour(app, client):
    from app.users.models import ProfileCustomization, User

    register(client, "alice")
    client.post(
        "/u/alice/edit",
        data={
            "banner_action": "upload",
            "banner_upload": (io.BytesIO(png_bytes()), "banner.png", "image/png"),
        },
        content_type="multipart/form-data",
        follow_redirects=True,
    )
    client.post("/u/alice/edit", data={"banner_remove": "1"}, follow_redirects=True)

    alice = User.query.filter_by(username="alice").one()
    custom = ProfileCustomization.query.filter_by(user_id=alice.id).one()
    assert custom.banner_file_id is None
    assert client.get("/u/_banner/alice").status_code == 404


def test_community_banner_can_be_uploaded_from_settings(app, client):
    from app.communities.models import Community

    register(client, "alice")
    client.post("/c/create", data={"name": "테스트", "slug": "test"}, follow_redirects=True)

    resp = client.post(
        "/c/test/settings",
        data={
            "action": "banner",
            "banner_action": "upload",
            "banner_upload": (io.BytesIO(png_bytes()), "cover.png", "image/png"),
            "banner_ratio": "2.5",
            "banner_focus_y": "80",
        },
        content_type="multipart/form-data",
        follow_redirects=True,
    )
    assert resp.status_code == 200

    community = Community.query.filter_by(slug="test").one()
    assert community.banner_file_id is not None
    assert community.banner_ratio == pytest.approx(2.5)
    assert community.banner_focus_y == 80
    assert client.get("/c/test/banner").status_code == 200


# ---------- 뱃지 / 모바일 내비게이션 ----------


def test_badges_endpoint_reports_unread_counts(app, client):
    """뒤로가기로 되살아난 화면은 서버를 다시 거치지 않는다. 개수만 따로 물어볼 길이 있어야 한다."""
    from app.social.models import Notification
    from app.users.models import User

    register(client, "alice")
    alice = User.query.filter_by(username="alice").one()
    db.session.add(Notification(user_id=alice.id, type="like"))
    db.session.commit()

    assert client.get("/social/_badges").get_json()["notifications"] == 1

    client.get("/social/notifications")  # 여는 순간 읽음 처리된다
    assert client.get("/social/_badges").get_json()["notifications"] == 0


def test_mobile_navigation_is_not_split_in_two(app, client):
    """상단 햄버거 + 하단 탭바로 메뉴가 두 벌이던 것을 하나로 합쳤는지 확인한다.

    - 전체 메뉴를 여는 버튼은 화면에 하나뿐이어야 한다
    - 커뮤니티는 하단 탭바에서 바로 보여야 한다 (예전엔 햄버거 안에만 있어서 못 찾았다)
    """
    register(client, "alice")
    page = client.get("/").get_data(as_text=True)

    assert page.count('@click="mobileMenu = true"') == 1
    assert "전체 메뉴 열기" in page

    tabbar = page[page.index("하단 탭바") :]
    assert "/c/" in tabbar or "communities" in tabbar
