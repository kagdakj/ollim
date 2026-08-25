from urllib.parse import urlsplit

from flask import Blueprint, jsonify, redirect, render_template, request, url_for
from flask_login import current_user, login_required

from app.extensions import db
from app.social import services
from app.social.models import Follow, Notification
from app.users.models import User

social_bp = Blueprint("social", __name__)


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
        .limit(50)
        .all()
    )
    unread_ids = [n.id for n in items if not n.is_read]
    if unread_ids:
        Notification.query.filter(Notification.id.in_(unread_ids)).update(
            {"is_read": True}, synchronize_session=False
        )
        db.session.commit()
    return render_template("social/notifications.html", notifications=items)


@social_bp.route("/notifications/unread-count")
@login_required
def notifications_unread_count():
    count = Notification.query.filter_by(user_id=current_user.id, is_read=False).count()
    return jsonify(count=count)
