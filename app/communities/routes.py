import json
import re

from flask import Blueprint, flash, redirect, render_template, request, url_for
from flask_login import current_user, login_required

from app.communities.models import Community, CommunityFolder, CommunityMember, CommunityRole
from app.extensions import db
from app.posts.models import Post
from app.posts.services import liked_post_ids

communities_bp = Blueprint("communities", __name__)

# 커뮤니티를 만들면 기본으로 생기는 등급들. permissions 는 문자열 배열(JSON)로 저장한다.
DEFAULT_ROLES = [
    ("Owner", ["*"], "#f59e0b", 0),
    ("Moderator", ["post.delete", "comment.delete", "member.manage", "folder.manage"], "#22c55e", 1),
    ("Member", ["post.create", "comment.create"], "#64748b", 2),
]

SLUG_RE = re.compile(r"^[a-z0-9][a-z0-9-]{1,49}$")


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
    posts = query.order_by(Post.created_at.desc()).all()

    is_member = False
    if current_user.is_authenticated:
        is_member = (
            CommunityMember.query.filter_by(community_id=community.id, user_id=current_user.id).first()
            is not None
        )

    active_folder = next((f for f in folders if f.id == folder_id), None)

    return render_template(
        "communities/detail.html",
        community=community,
        folders=folders,
        posts=posts,
        active_folder=active_folder,
        is_member=is_member,
        liked_ids=liked_post_ids(current_user, posts),
    )


@communities_bp.route("/<slug>/join", methods=["POST"])
@login_required
def join(slug):
    community = Community.query.filter_by(slug=slug).first_or_404()
    existing = CommunityMember.query.filter_by(community_id=community.id, user_id=current_user.id).first()
    if not existing:
        member_role = CommunityRole.query.filter_by(community_id=community.id, name="Member").first()
        db.session.add(
            CommunityMember(
                community_id=community.id,
                user_id=current_user.id,
                role_id=member_role.id if member_role else None,
            )
        )
        db.session.commit()
        flash(f"{community.name} 커뮤니티에 가입했습니다.", "success")
    return redirect(url_for("communities.detail", slug=slug))


@communities_bp.route("/<slug>/folder/create", methods=["POST"])
@login_required
def create_folder(slug):
    community = Community.query.filter_by(slug=slug).first_or_404()
    name = request.form.get("name", "").strip()
    # TODO: 등급 권한(folder.manage) 체크. 지금은 로그인만 확인.
    if name:
        max_position = db.session.query(db.func.max(CommunityFolder.position)).filter_by(
            community_id=community.id
        ).scalar() or 0
        db.session.add(CommunityFolder(community_id=community.id, name=name, position=max_position + 1))
        db.session.commit()
        flash(f"'{name}' 폴더를 추가했습니다.", "success")
    return redirect(url_for("communities.detail", slug=slug))
