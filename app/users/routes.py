import os
import re

from flask import Blueprint, abort, flash, redirect, render_template, request, send_file, url_for
from flask_login import current_user, login_required

from app.drive import services as drive_services
from app.drive.models import File
from app.extensions import db
from app.posts.models import Post
from app.posts.services import liked_post_ids
from app.social import services as social_services
from app.users.models import LevelDefinition, ProfileCustomization, User

users_bp = Blueprint("users", __name__)

# 레벨업으로 해금되는 커스터마이징 항목: (필드명, 필요 레벨)
CUSTOMIZATION_UNLOCKS = {
    "banner_color": 5,
    "accent_color": 5,
    "layout": 10,
    "theme": 30,
}

# 프로필 사진은 기본적으로 누구나 바로 편집 가능. 프로필 "영상"은 이 레벨부터 해금.
PROFILE_VIDEO_UNLOCK_LEVEL = 15

# 이 값들은 프로필 화면의 style= 속성 안에 그대로 들어가므로, 형식이 조금이라도 어긋나면
# 그 프로필을 보는 모든 사람에게 CSS 를 주입할 수 있다. 정해진 형태만 통과시킨다.
HEX_COLOR_RE = re.compile(r"^#[0-9a-fA-F]{6}$")
COLOR_FIELDS = {"banner_color", "accent_color"}
ALLOWED_CUSTOMIZATION_VALUES = {
    "layout": {"grid", "list", "mosaic"},
    "theme": {"default", "dark", "pastel"},
}


def _is_valid_customization(field, value):
    """모르는 필드는 통과시키지 않는다 — 새 항목을 추가하면 여기도 같이 정의해야 한다."""
    if field in COLOR_FIELDS:
        return bool(HEX_COLOR_RE.match(value))
    return value in ALLOWED_CUSTOMIZATION_VALUES.get(field, ())


@users_bp.route("/<username>")
@login_required
def profile(username):
    profile_user = User.query.filter_by(username=username).first_or_404()

    posts = (
        Post.query.filter_by(author_id=profile_user.id, is_deleted=False)
        .order_by(Post.created_at.desc())
        .limit(60)
        .all()
    )

    is_self = current_user.is_authenticated and current_user.id == profile_user.id

    is_following = (not is_self) and social_services.is_following(current_user.id, profile_user.id)

    return render_template(
        "users/profile.html",
        profile_user=profile_user,
        posts=posts,
        # posts 는 60개까지만 가져오므로, 게시물 수는 따로 세지 않으면 60에서 멈춘다.
        post_count=Post.query.filter_by(author_id=profile_user.id, is_deleted=False).count(),
        is_self=is_self,
        is_following=is_following,
        follower_count=social_services.follower_count(profile_user.id),
        following_count=social_services.following_count(profile_user.id),
        liked_ids=liked_post_ids(current_user, posts),
    )


@users_bp.route("/_avatar/<username>")
@login_required
def avatar(username):
    user = User.query.filter_by(username=username).first_or_404()
    if not user.avatar_file_id:
        abort(404)
    file = File.query.filter_by(id=user.avatar_file_id, is_deleted=False).first_or_404()
    path = drive_services.absolute_path(file.storage_path)
    # File 행만 남고 실제 파일이 사라진 경우. 여기서 500 이 나면 아바타가 걸린 모든 페이지가 깨진다.
    if not os.path.isfile(path):
        abort(404)
    return send_file(path, as_attachment=False)


@users_bp.route("/_profile-video/<username>")
@login_required
def profile_video(username):
    user = User.query.filter_by(username=username).first_or_404()
    if not user.profile_video_file_id or user.level < PROFILE_VIDEO_UNLOCK_LEVEL:
        abort(404)
    file = File.query.filter_by(id=user.profile_video_file_id, is_deleted=False).first_or_404()
    path = drive_services.absolute_path(file.storage_path)
    if not os.path.isfile(path):
        abort(404)
    return send_file(path, as_attachment=False)


def _apply_avatar_field(profile_user, prefix, allowed_check, folder_name):
    """avatar_action / video_action 공통 처리: upload(새 파일 업로드) / pick(내 드라이브에서 고르기) / remove.

    prefix 는 "avatar" 또는 "profile_video" 이고, 실제 컬럼명은 f"{prefix}_file_id"."""
    field_name = f"{prefix}_file_id"

    if request.form.get(f"{prefix}_remove"):
        setattr(profile_user, field_name, None)
        return

    action = request.form.get(f"{prefix}_action")
    if not action:
        return

    if action == "upload":
        upload = request.files.get(f"{prefix}_upload")
        if not upload or not upload.filename:
            return
        storage_path, size, checksum = drive_services.save_upload(upload, profile_user.username, folder_name)
        # 확장자 우선. 브라우저가 octet-stream 을 보내면 프로필 영상이 영상으로 인식되지 않아
        # allowed_check 에서 그대로 거절당한다.
        mime_type = drive_services.guess_mime(upload.filename, upload.mimetype)
        file = File(owner_id=profile_user.id, storage_path=storage_path, mime_type=mime_type, size=size, checksum=checksum)
        db.session.add(file)
        db.session.flush()
        if not allowed_check(file):
            # 거절해놓고 그냥 돌아가면 File 행과 실제 파일이 남아 업로드 업적까지 올라간다.
            db.session.delete(file)
            drive_services.remove_file_quietly(drive_services.absolute_path(storage_path))
            flash("올바른 파일 형식이 아니에요.", "error")
            return
        setattr(profile_user, field_name, file.id)
        return

    if action == "pick":
        file_id = request.form.get(f"{prefix}_file_id", type=int)
        file = File.query.filter_by(id=file_id, owner_id=profile_user.id, is_deleted=False).first() if file_id else None
        if file and allowed_check(file):
            setattr(profile_user, field_name, file.id)
        elif file:
            flash("올바른 파일 형식이 아니에요.", "error")


@users_bp.route("/<username>/edit", methods=["GET", "POST"])
@login_required
def edit_profile(username):
    profile_user = User.query.filter_by(username=username).first_or_404()
    if profile_user.id != current_user.id:
        flash("본인 프로필만 편집할 수 있어요.", "error")
        return redirect(url_for("users.profile", username=profile_user.username))

    custom = profile_user.customization
    if not custom:
        custom = ProfileCustomization(user_id=profile_user.id)
        db.session.add(custom)
        db.session.commit()

    if request.method == "POST":
        profile_user.display_name = request.form.get("display_name", "").strip() or profile_user.username
        profile_user.bio = request.form.get("bio", "").strip()

        # 프로필 사진: 레벨 제한 없이 누구나 바로 바꿀 수 있다.
        _apply_avatar_field(profile_user, "avatar", lambda f: f.is_image, "Profile")

        # 프로필 영상: 레벨을 올려야 해금된다.
        if profile_user.level >= PROFILE_VIDEO_UNLOCK_LEVEL:
            _apply_avatar_field(profile_user, "profile_video", lambda f: f.is_video, "Profile")

        for field, needed_level in CUSTOMIZATION_UNLOCKS.items():
            if profile_user.level < needed_level:
                continue
            value = request.form.get(field)
            if value and _is_valid_customization(field, value):
                setattr(custom, field, value)

        custom.show_achievements = bool(request.form.get("show_achievements"))

        db.session.commit()

        from app.achievements.services import check_and_award

        check_and_award(profile_user)
        db.session.commit()
        flash("프로필이 업데이트되었어요.", "success")
        return redirect(url_for("users.profile", username=profile_user.username))

    levels = LevelDefinition.query.order_by(LevelDefinition.level).all()
    my_images = [
        f for f in File.query.filter_by(owner_id=profile_user.id, is_deleted=False)
        .order_by(File.created_at.desc()).limit(200).all()
        if f.is_image
    ]
    my_videos = [
        f for f in File.query.filter_by(owner_id=profile_user.id, is_deleted=False)
        .order_by(File.created_at.desc()).limit(200).all()
        if f.is_video
    ]
    return render_template(
        "users/edit_profile.html",
        profile_user=profile_user,
        custom=custom,
        unlocks=CUSTOMIZATION_UNLOCKS,
        levels=levels,
        my_images=my_images,
        my_videos=my_videos,
        video_unlock_level=PROFILE_VIDEO_UNLOCK_LEVEL,
    )
