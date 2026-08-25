from urllib.parse import urlsplit

from flask import Blueprint, jsonify, redirect, render_template, request, url_for
from flask_login import current_user, login_required

from app.extensions import db
from app.social import services
from app.social.models import Follow, Notification
from app.users.models import User

social_bp = Blueprint("social", __name__)

# 알림함 한 화면에 싣는 개수. 읽음 처리는 이 값과 무관하게 "안 읽은 전부"를 대상으로 한다.
PAGE_SIZE = 50


def _wants_json():
    return request.headers.get("X-Requested-With") == "fetch"


def _back_to(fallback):
    """Referer 는 요청을 보낸 쪽이 마음대로 채워넣을 수 있으니, 우리 호스트에서 온 것만 믿는다."""
    referrer = request.referrer
    if referrer and urlsplit(referrer).netloc == request.host:
        return referrer
    return fallback


@social_bp.route("/")
@login_required
def index():
    tab = request.args.get("tab", "recommend")

    following = [
        row.following for row in
        db.session.query(Follow).filter_by(follower_id=current_user.id).all()
    ]
    followers = [
        row.follower for row in
        db.session.query(Follow).filter_by(following_id=current_user.id).all()
    ]
    recommendations = services.recommend_users(current_user, limit=12)

    following_ids = {u.id for u in following}

    return render_template(
        "social/index.html",
        tab=tab,
        following=following,
        followers=followers,
        recommendations=recommendations,
        following_ids=following_ids,
    )


@social_bp.route("/u/<username>/followers")
@login_required
def followers_of(username):
    profile_user = User.query.filter_by(username=username).first_or_404()
    followers = [
        row.follower for row in Follow.query.filter_by(following_id=profile_user.id).all()
    ]
    my_following_ids = {
        row.following_id for row in Follow.query.filter_by(follower_id=current_user.id).all()
    }
    return render_template(
        "social/user_list.html",
        profile_user=profile_user,
        title="팔로워",
        users=followers,
        following_ids=my_following_ids,
    )


@social_bp.route("/u/<username>/following")
@login_required
def following_of(username):
    profile_user = User.query.filter_by(username=username).first_or_404()
    following = [
        row.following for row in Follow.query.filter_by(follower_id=profile_user.id).all()
    ]
    my_following_ids = {
        row.following_id for row in Follow.query.filter_by(follower_id=current_user.id).all()
    }
    return render_template(
        "social/user_list.html",
        profile_user=profile_user,
        title="팔로잉",
        users=following,
        following_ids=my_following_ids,
    )


@social_bp.route("/follow/<username>", methods=["POST"])
@login_required
def follow(username):
    target = User.query.filter_by(username=username).first_or_404()
    services.follow(current_user, target)
    if _wants_json():
        return jsonify(
            ok=True,
            following=True,
            follower_count=services.follower_count(target.id),
        )
    return redirect(_back_to(url_for("users.profile", username=username)))


@social_bp.route("/unfollow/<username>", methods=["POST"])
@login_required
def unfollow(username):
    target = User.query.filter_by(username=username).first_or_404()
    services.unfollow(current_user.id, target.id)
    if _wants_json():
        return jsonify(
            ok=True,
            following=False,
            follower_count=services.follower_count(target.id),
        )
    return redirect(_back_to(url_for("users.profile", username=username)))


@social_bp.route("/notifications")
@login_required
def notifications():
    items = (
        Notification.query.filter_by(user_id=current_user.id)
        .order_by(Notification.created_at.desc())
        .limit(PAGE_SIZE)
        .all()
    )

    # 어떤 게 "이번에 새로 본" 알림인지는 읽음 처리를 하기 전에 기억해둬야 한다.
    # (아래에서 전부 읽음으로 바꾸고 나면 구분할 방법이 없어진다)
    unread_ids = {n.id for n in items if not n.is_read}

    # 읽음 처리 대상은 "화면에 뜬 50개"가 아니라 "이 사용자의 안 읽은 알림 전부"다.
    # 예전에는 목록에 실린 50개만 읽음으로 바꿨는데, 안 읽은 알림이 50개를 넘으면
    # 51번째부터는 목록에 실리지도 않아서 영영 읽음 처리가 안 됐다.
    # 그 결과 알림함을 몇 번을 들어가도 사이드바의 빨간 숫자가 그대로 남아 있었다.
    marked = Notification.query.filter_by(user_id=current_user.id, is_read=False).update(
        {"is_read": True}, synchronize_session=False
    )
    if marked:
        db.session.commit()

    return render_template("social/notifications.html", notifications=items, unread_ids=unread_ids)


@social_bp.route("/notifications/unread-count")
@login_required
def notifications_unread_count():
    count = Notification.query.filter_by(user_id=current_user.id, is_read=False).count()
    return jsonify(count=count)


@social_bp.route("/_badges")
@login_required
def badges():
    """사이드바/탭바에 붙는 안 읽은 개수들.

    알림함을 보고 뒤로 가기를 누르면, 브라우저는 이전 화면을 **다시 그리지 않고**
    통째로 되살린다(bfcache). 그래서 서버에서는 이미 읽음 처리가 끝났는데도
    빨간 숫자가 그대로 남아 "새로고침해야 사라지는" 것처럼 보였다.
    화면이 되살아날 때(pageshow) 이 값을 다시 받아서 뱃지만 갈아 끼운다.
    """
    from app.chat import services as chat_services

    return jsonify(
        notifications=Notification.query.filter_by(user_id=current_user.id, is_read=False).count(),
        messages=chat_services.total_unread_count(current_user.id),
    )
