import json
import os
import re
from datetime import datetime

from flask import (
    Blueprint,
    abort,
    current_app,
    flash,
    redirect,
    render_template,
    request,
    send_file,
    url_for,
)
from flask_login import current_user, login_required
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import joinedload, selectinload

from app.communities.models import (
    Community,
    CommunityBadge,
    CommunityFolder,
    CommunityJoinRequest,
    CommunityMember,
    CommunityRole,
    member_has_permission,
)
from app.drive import services as drive_services
from app.drive.models import File
from app.extensions import db
from app.posts.models import Post, PostFile
from app.posts.services import liked_post_ids

communities_bp = Blueprint("communities", __name__)

# 커뮤니티를 만들면 기본으로 생기는 등급들. permissions 는 문자열 배열(JSON)로 저장한다.
DEFAULT_ROLES = [
    ("Owner", ["*"], "#f59e0b", 0),
    ("Moderator", ["post.delete", "comment.delete", "member.manage", "folder.manage"], "#22c55e", 1),
    ("Member", ["post.create", "comment.create"], "#64748b", 2),
]

SLUG_RE = re.compile(r"^[a-z0-9][a-z0-9-]{1,49}$")

# 뱃지 색은 템플릿에서 style="background:{{ badge.color }}22" 로 그대로 들어간다.
# 검증하지 않으면 멤버 목록을 보는 모든 사람에게 CSS 가 주입된다.
BADGE_COLOR_RE = re.compile(r"^#[0-9a-fA-F]{6}$")
DEFAULT_BADGE_COLOR = "#f59e0b"


@communities_bp.route("/")
@login_required
def index():
    communities = Community.query.order_by(Community.created_at.desc()).all()
    return render_template("communities/index.html", communities=communities)


@communities_bp.route("/create", methods=["GET", "POST"])
@login_required
def create():
    if request.method == "POST":
        name = request.form.get("name", "").strip()
        slug = request.form.get("slug", "").strip().lower()
        description = request.form.get("description", "").strip()

        error = None
        if not name or not slug:
            error = "이름과 URL을 입력해주세요."
        elif not SLUG_RE.match(slug):
            error = "URL은 영문 소문자/숫자/하이픈만, 2~50자로 입력해주세요."
        elif Community.query.filter_by(slug=slug).first():
            error = "이미 사용 중인 URL 입니다."

        if error:
            flash(error, "error")
            return render_template("communities/create.html", name=name, slug=slug, description=description)

        community = Community(name=name, slug=slug, description=description, owner_id=current_user.id)
        db.session.add(community)
        db.session.flush()

        owner_role = None
        for role_name, perms, color, position in DEFAULT_ROLES:
            role = CommunityRole(
                community_id=community.id,
                name=role_name,
                permissions=json.dumps(perms),
                color=color,
                position=position,
            )
            db.session.add(role)
            if role_name == "Owner":
                owner_role = role
        db.session.flush()

        db.session.add(CommunityMember(community_id=community.id, user_id=current_user.id, role_id=owner_role.id))
        db.session.add(CommunityFolder(community_id=community.id, name="General", position=0))
        db.session.commit()

        from app.achievements.services import check_and_award

        check_and_award(current_user)
        db.session.commit()

        flash(f"'{community.name}' 커뮤니티를 만들었습니다.", "success")
        return redirect(url_for("communities.detail", slug=community.slug))

    return render_template("communities/create.html")


@communities_bp.route("/<slug>")
@login_required
def detail(slug):
    community = Community.query.filter_by(slug=slug).first_or_404()
    folder_id = request.args.get("folder", type=int)

    folders = (
        CommunityFolder.query.filter_by(community_id=community.id, parent_id=None)
        .order_by(CommunityFolder.position)
        .all()
    )

    query = Post.query.filter_by(community_id=community.id, is_deleted=False)
    if folder_id:
        query = query.filter_by(folder_id=folder_id)
    posts = (
        query.options(
            joinedload(Post.author),
            joinedload(Post.community),
            selectinload(Post.attachments).joinedload(PostFile.file),
        )
        .order_by(Post.created_at.desc())
        .limit(current_app.config["POSTS_PER_PAGE"])
        .all()
    )

    is_member = False
    can_manage = False
    can_manage_members = False
    can_manage_folders = False
    pending_join_request = None
    if current_user.is_authenticated:
        is_member = (
            CommunityMember.query.filter_by(community_id=community.id, user_id=current_user.id).first()
            is not None
        )
        can_manage = member_has_permission(current_user.id, community.id, "community.manage")
        can_manage_members = member_has_permission(current_user.id, community.id, "member.manage")
        can_manage_folders = member_has_permission(current_user.id, community.id, "folder.manage")
        if not is_member:
            pending_join_request = CommunityJoinRequest.query.filter_by(
                community_id=community.id, user_id=current_user.id, status="pending"
            ).first()

    active_folder = next((f for f in folders if f.id == folder_id), None)

    pending_join_count = 0
    if can_manage_members:
        pending_join_count = CommunityJoinRequest.query.filter_by(
            community_id=community.id, status="pending"
        ).count()

    return render_template(
        "communities/detail.html",
        community=community,
        folders=folders,
        posts=posts,
        active_folder=active_folder,
        is_member=is_member,
        can_manage=can_manage,
        can_manage_members=can_manage_members,
        can_manage_folders=can_manage_folders,
        pending_join_request=pending_join_request,
        pending_join_count=pending_join_count,
        liked_ids=liked_post_ids(current_user, posts),
    )


@communities_bp.route("/<slug>/banner")
@login_required
def banner(slug):
    community = Community.query.filter_by(slug=slug).first_or_404()
    if not community.banner_file_id:
        abort(404)
    file = File.query.filter_by(id=community.banner_file_id, is_deleted=False).first_or_404()
    path = drive_services.absolute_path(file.storage_path)
    # 드라이브에서 실제 파일만 사라지고 File 행은 남는 경우가 있다. 그대로 두면 FileNotFoundError -> 500.
    if not os.path.isfile(path):
        abort(404)
    return send_file(path, download_name=file.original_name, as_attachment=False)


@communities_bp.route("/<slug>/icon")
@login_required
def icon(slug):
    community = Community.query.filter_by(slug=slug).first_or_404()
    if not community.icon_file_id:
        abort(404)
    file = File.query.filter_by(id=community.icon_file_id, is_deleted=False).first_or_404()
    path = drive_services.absolute_path(file.storage_path)
    if not os.path.isfile(path):
        abort(404)
    return send_file(path, download_name=file.original_name, as_attachment=False)


@communities_bp.route("/<slug>/join", methods=["POST"])
@login_required
def join(slug):
    community = Community.query.filter_by(slug=slug).first_or_404()
    existing = CommunityMember.query.filter_by(community_id=community.id, user_id=current_user.id).first()
    if existing:
        return redirect(url_for("communities.detail", slug=slug))

    if community.join_policy == "approval" and community.owner_id != current_user.id:
        join_request = CommunityJoinRequest.query.filter_by(
            community_id=community.id, user_id=current_user.id
        ).first()
        if join_request and join_request.status == "pending":
            flash("이미 가입 요청을 보냈어요. 관리자의 승인을 기다려주세요.", "info")
        elif join_request:
            join_request.status = "pending"
            join_request.created_at = datetime.utcnow()
            db.session.commit()
            flash("가입 요청을 다시 보냈어요.", "success")
        else:
            db.session.add(CommunityJoinRequest(community_id=community.id, user_id=current_user.id))
            try:
                db.session.commit()
            except IntegrityError:
                # 가입 버튼 더블클릭이면 uq_community_join_request 에 걸린다.
                # 먼저 들어간 요청이 이미 있는 것이므로 그걸 그대로 쓴다.
                db.session.rollback()
                flash("이미 가입 요청을 보냈어요. 관리자의 승인을 기다려주세요.", "info")
            else:
                flash("가입 요청을 보냈어요. 관리자가 승인하면 멤버가 돼요.", "success")
        return redirect(url_for("communities.detail", slug=slug))

    member_role = CommunityRole.query.filter_by(community_id=community.id, name="Member").first()
    db.session.add(
        CommunityMember(
            community_id=community.id,
            user_id=current_user.id,
            role_id=member_role.id if member_role else None,
        )
    )
    try:
        db.session.commit()
    except IntegrityError:
        # 더블클릭이면 uq_community_user 에 걸린다. 이미 멤버인 것과 같으니 조용히 넘어간다.
        db.session.rollback()
        return redirect(url_for("communities.detail", slug=slug))
    flash(f"{community.name} 커뮤니티에 가입했습니다.", "success")

    from app.achievements.services import check_and_award

    check_and_award(current_user)
    db.session.commit()
    return redirect(url_for("communities.detail", slug=slug))


@communities_bp.route("/<slug>/join-requests")
@login_required
def join_requests(slug):
    community = Community.query.filter_by(slug=slug).first_or_404()
    if not member_has_permission(current_user.id, community.id, "member.manage"):
        flash("가입 요청을 관리할 권한이 없어요.", "error")
        return redirect(url_for("communities.detail", slug=slug))

    pending = (
        CommunityJoinRequest.query.filter_by(community_id=community.id, status="pending")
        .order_by(CommunityJoinRequest.created_at)
        .all()
    )
    return render_template("communities/join_requests.html", community=community, requests=pending)


@communities_bp.route("/<slug>/join-requests/<int:request_id>/approve", methods=["POST"])
@login_required
def approve_join_request(slug, request_id):
    community = Community.query.filter_by(slug=slug).first_or_404()
    if not member_has_permission(current_user.id, community.id, "member.manage"):
        flash("권한이 없어요.", "error")
        return redirect(url_for("communities.detail", slug=slug))

    join_request = CommunityJoinRequest.query.filter_by(id=request_id, community_id=community.id).first_or_404()
    if join_request.status != "pending":
        # 열어둔 탭이나 더블클릭으로 이미 거절/승인된 요청을 다시 뒤집는 걸 막는다.
        abort(409)
    join_request.status = "approved"
    if not CommunityMember.query.filter_by(community_id=community.id, user_id=join_request.user_id).first():
        member_role = CommunityRole.query.filter_by(community_id=community.id, name="Member").first()
        db.session.add(
            CommunityMember(
                community_id=community.id,
                user_id=join_request.user_id,
                role_id=member_role.id if member_role else None,
            )
        )
    db.session.commit()

    from app.achievements.services import check_and_award
    from app.users.models import User

    approved_user = User.query.get(join_request.user_id)
    if approved_user:
        check_and_award(approved_user)
        db.session.commit()
    flash("가입을 승인했습니다.", "success")
    return redirect(url_for("communities.join_requests", slug=slug))


@communities_bp.route("/<slug>/join-requests/<int:request_id>/reject", methods=["POST"])
@login_required
def reject_join_request(slug, request_id):
    community = Community.query.filter_by(slug=slug).first_or_404()
    if not member_has_permission(current_user.id, community.id, "member.manage"):
        flash("권한이 없어요.", "error")
        return redirect(url_for("communities.detail", slug=slug))

    join_request = CommunityJoinRequest.query.filter_by(id=request_id, community_id=community.id).first_or_404()
    if join_request.status != "pending":
        abort(409)
    join_request.status = "rejected"
    db.session.commit()
    flash("가입 요청을 거절했습니다.", "success")
    return redirect(url_for("communities.join_requests", slug=slug))


@communities_bp.route("/<slug>/settings", methods=["GET", "POST"])
@login_required
def settings(slug):
    community = Community.query.filter_by(slug=slug).first_or_404()
    if not member_has_permission(current_user.id, community.id, "community.manage"):
        flash("커뮤니티 설정을 관리할 권한이 없어요.", "error")
        return redirect(url_for("communities.detail", slug=slug))

    if request.method == "POST":
        action = request.form.get("action")

        if action == "banner":
            file_id = request.form.get("banner_file_id", type=int)
            file = File.query.filter_by(id=file_id, owner_id=current_user.id, is_deleted=False).first() if file_id else None
            # 고른 파일을 못 찾았는데 "제거"로 처리해 버리면, 실패한 건지 일부러 지운 건지
            # 구분이 안 된 채로 멀쩡하던 배너까지 같이 날아간다. 빈 값일 때만 제거로 본다.
            if file_id and not file:
                flash("고른 이미지를 찾을 수 없어요. 배너는 그대로 뒀어요.", "error")
            else:
                community.banner_file_id = file.id if file else None
                db.session.commit()
                flash("배너를 변경했어요." if file else "배너를 제거했어요.", "success")

        elif action == "icon":
            file_id = request.form.get("icon_file_id", type=int)
            file = File.query.filter_by(id=file_id, owner_id=current_user.id, is_deleted=False).first() if file_id else None
            if file_id and not file:
                flash("고른 이미지를 찾을 수 없어요. 아이콘은 그대로 뒀어요.", "error")
            else:
                community.icon_file_id = file.id if file else None
                db.session.commit()
                flash("아이콘을 변경했어요." if file else "아이콘을 제거했어요.", "success")

        elif action == "join_policy":
            policy = request.form.get("join_policy")
            if policy in ("open", "approval"):
                community.join_policy = policy
                db.session.commit()
                flash("가입 방식을 변경했어요.", "success")

        elif action == "description":
            community.description = request.form.get("description", "").strip()
            db.session.commit()
            flash("소개글을 수정했어요.", "success")

        return redirect(url_for("communities.settings", slug=slug))

    my_images = [
        f
        for f in File.query.filter_by(owner_id=current_user.id, is_deleted=False)
        .order_by(File.created_at.desc())
        .limit(200)
        .all()
        if f.is_image
    ]
    badges = community.badges.order_by(CommunityBadge.created_at.desc()).all()
    pending_count = CommunityJoinRequest.query.filter_by(community_id=community.id, status="pending").count()

    return render_template(
        "communities/settings.html",
        community=community,
        my_images=my_images,
        badges=badges,
        pending_count=pending_count,
    )


@communities_bp.route("/<slug>/badges/create", methods=["POST"])
@login_required
def create_badge(slug):
    community = Community.query.filter_by(slug=slug).first_or_404()
    if not member_has_permission(current_user.id, community.id, "community.manage"):
        flash("뱃지를 관리할 권한이 없어요.", "error")
        return redirect(url_for("communities.detail", slug=slug))

    name = request.form.get("name", "").strip()
    if not name:
        flash("뱃지 이름을 입력해주세요.", "error")
        return redirect(url_for("communities.settings", slug=slug))

    color = request.form.get("color", "").strip()
    if not BADGE_COLOR_RE.match(color):
        color = DEFAULT_BADGE_COLOR

    db.session.add(
        CommunityBadge(
            community_id=community.id,
            name=name,
            emoji=request.form.get("emoji", "🏅").strip() or "🏅",
            color=color,
            description=request.form.get("description", "").strip(),
        )
    )
    db.session.commit()
    flash(f"'{name}' 뱃지를 만들었습니다.", "success")
    return redirect(url_for("communities.settings", slug=slug))


@communities_bp.route("/<slug>/badges/<int:badge_id>/delete", methods=["POST"])
@login_required
def delete_badge(slug, badge_id):
    community = Community.query.filter_by(slug=slug).first_or_404()
    if not member_has_permission(current_user.id, community.id, "community.manage"):
        flash("권한이 없어요.", "error")
        return redirect(url_for("communities.detail", slug=slug))

    badge = CommunityBadge.query.filter_by(id=badge_id, community_id=community.id).first_or_404()
    db.session.delete(badge)
    db.session.commit()
    flash("뱃지를 삭제했습니다.", "success")
    return redirect(url_for("communities.settings", slug=slug))


@communities_bp.route("/<slug>/members")
@login_required
def members(slug):
    community = Community.query.filter_by(slug=slug).first_or_404()
    can_manage = member_has_permission(current_user.id, community.id, "community.manage")
    member_rows = (
        CommunityMember.query.filter_by(community_id=community.id).order_by(CommunityMember.joined_at).all()
    )
    badges = community.badges.order_by(CommunityBadge.created_at.desc()).all()
    return render_template(
        "communities/members.html",
        community=community,
        members=member_rows,
        badges=badges,
        can_manage=can_manage,
    )


@communities_bp.route("/<slug>/members/<int:member_id>/award", methods=["POST"])
@login_required
def award_badge(slug, member_id):
    community = Community.query.filter_by(slug=slug).first_or_404()
    if not member_has_permission(current_user.id, community.id, "community.manage"):
        flash("권한이 없어요.", "error")
        return redirect(url_for("communities.members", slug=slug))

    member = CommunityMember.query.filter_by(id=member_id, community_id=community.id).first_or_404()
    badge = CommunityBadge.query.filter_by(
        id=request.form.get("badge_id", type=int), community_id=community.id
    ).first()
    if badge and not member.earned_badges.filter_by(id=badge.id).first():
        member.earned_badges.append(badge)
        db.session.commit()
        flash(f"{member.user.display} 님에게 '{badge.name}' 뱃지를 부여했어요.", "success")
    return redirect(url_for("communities.members", slug=slug))


@communities_bp.route("/<slug>/members/<int:member_id>/revoke/<int:badge_id>", methods=["POST"])
@login_required
def revoke_badge(slug, member_id, badge_id):
    community = Community.query.filter_by(slug=slug).first_or_404()
    if not member_has_permission(current_user.id, community.id, "community.manage"):
        flash("권한이 없어요.", "error")
        return redirect(url_for("communities.members", slug=slug))

    member = CommunityMember.query.filter_by(id=member_id, community_id=community.id).first_or_404()
    badge = member.earned_badges.filter_by(id=badge_id).first()
    if badge:
        member.earned_badges.remove(badge)
        db.session.commit()
        flash("뱃지를 회수했어요.", "success")
    return redirect(url_for("communities.members", slug=slug))


@communities_bp.route("/<slug>/folder/create", methods=["POST"])
@login_required
def create_folder(slug):
    community = Community.query.filter_by(slug=slug).first_or_404()
    if not member_has_permission(current_user.id, community.id, "folder.manage"):
        flash("폴더를 만들 권한이 없어요.", "error")
        return redirect(url_for("communities.detail", slug=slug))

    name = request.form.get("name", "").strip()
    if name:
        max_position = db.session.query(db.func.max(CommunityFolder.position)).filter_by(
            community_id=community.id
        ).scalar() or 0
        db.session.add(CommunityFolder(community_id=community.id, name=name, position=max_position + 1))
        db.session.commit()
        flash(f"'{name}' 폴더를 추가했습니다.", "success")
    return redirect(url_for("communities.detail", slug=slug))
