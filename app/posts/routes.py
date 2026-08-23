import os

from flask import Blueprint, abort, flash, jsonify, redirect, render_template, request, send_file, url_for
from flask_login import current_user, login_required

from app.communities.models import Community, CommunityFolder
from app.drive import services as drive_services
from app.drive.models import File
from app.drive.services import absolute_path
from app.extensions import db
from app.posts.models import Comment, Like, Post, PostFile, PostView

posts_bp = Blueprint("posts", __name__)


def _wants_json():
    """fetch()로 온 요청인지 확인 (일반 폼 제출과 구분해서 리다이렉트 대신 JSON을 준다)."""
    return request.headers.get("X-Requested-With") == "fetch"


@posts_bp.route("/new", methods=["GET", "POST"])
@login_required
def new():
    community_slug = request.args.get("community") or request.form.get("community_slug")
    community = Community.query.filter_by(slug=community_slug).first() if community_slug else None

    if request.method == "POST":
        title = request.form.get("title", "").strip()
        content = request.form.get("content", "").strip()
        file_ids = request.form.getlist("file_ids", type=int)
        folder_id = request.form.get("folder_id", type=int)

        if not file_ids:
            flash("게시물에 포함할 파일을 1개 이상 선택해주세요.", "error")
        else:
            files = File.query.filter(
                File.id.in_(file_ids),
                File.owner_id == current_user.id,
                File.is_deleted.is_(False),
            ).all()
            files_by_id = {f.id: f for f in files}

            post = Post(
                author_id=current_user.id,
                community_id=community.id if community else None,
                folder_id=folder_id if community else None,
                title=title or None,
                content=content or None,
                visibility="community" if community else "public",
            )
            db.session.add(post)
            db.session.flush()

            position = 0
            for file_id in file_ids:
                file = files_by_id.get(file_id)
                if file:
                    db.session.add(PostFile(post_id=post.id, file_id=file.id, position=position))
                    position += 1

            db.session.commit()
            flash("게시물을 올렸습니다. (+10 XP)", "success")

            if community:
                return redirect(url_for("communities.detail", slug=community.slug))
            return redirect(url_for("users.profile", username=current_user.username))

    my_files = (
        File.query.filter_by(owner_id=current_user.id, is_deleted=False)
        .order_by(File.created_at.desc())
        .limit(200)
        .all()
    )
    folders = (
        CommunityFolder.query.filter_by(community_id=community.id).order_by(CommunityFolder.position).all()
        if community
        else []
    )

    # 드라이브에서 파일이든 폴더든 체크해서 넘어온 경로들 -> 미리 선택된 파일 id 로 변환.
    # 폴더를 선택했으면 그 폴더 바로 아래 + 하위 전체에 있는 파일들을 전부 후보로 넣는다.
    preselected_paths = request.args.getlist("paths")
    preselected_ids = set()
    for rel_path in preselected_paths:
        try:
            abs_path = drive_services.user_abs_path(current_user.username, rel_path)
        except drive_services.InvalidPathError:
            continue

        if os.path.isfile(abs_path):
            storage_path = drive_services.relative_to_storage_root(abs_path)
            f = File.query.filter_by(
                owner_id=current_user.id, storage_path=storage_path, is_deleted=False
            ).first()
            if f:
                preselected_ids.add(f.id)
        elif os.path.isdir(abs_path):
            prefix = drive_services.relative_to_storage_root(abs_path)
            rows = File.query.filter(
                File.owner_id == current_user.id,
                File.storage_path.like(f"{prefix}/%"),
                File.is_deleted.is_(False),
            ).all()
            preselected_ids.update(f.id for f in rows)

    if preselected_ids:
        # 미리 선택된 파일들이 화면 맨 앞에 오도록 정렬해서, 캐러셀 순서도 고른 순서와 비슷하게 보이도록 한다.
        my_files.sort(key=lambda f: 0 if f.id in preselected_ids else 1)

    return render_template(
        "posts/new.html",
        community=community,
        my_files=my_files,
        folders=folders,
        preselected_ids=preselected_ids,
    )


@posts_bp.route("/<int:post_id>")
@login_required
def detail(post_id):
    post = Post.query.filter_by(id=post_id, is_deleted=False).first_or_404()

    already_counted = False
    if current_user.is_authenticated:
        already_counted = (
            PostView.query.filter_by(post_id=post.id, user_id=current_user.id).first() is not None
        )

    if not already_counted:
        db.session.add(
            PostView(post_id=post.id, user_id=current_user.id if current_user.is_authenticated else None)
        )
        post.view_count = (post.view_count or 0) + 1
        db.session.commit()

    comments = (
        Comment.query.filter_by(post_id=post.id, is_deleted=False).order_by(Comment.created_at.asc()).all()
    )
    liked = False
    if current_user.is_authenticated:
        liked = Like.query.filter_by(post_id=post.id, user_id=current_user.id).first() is not None

    return render_template("posts/detail.html", post=post, comments=comments, liked=liked)


@posts_bp.route("/<int:post_id>/like", methods=["POST"])
@login_required
def like(post_id):
    post = Post.query.filter_by(id=post_id, is_deleted=False).first_or_404()
    existing = Like.query.filter_by(post_id=post.id, user_id=current_user.id).first()
    # mode=force : 인스타처럼 더블탭했을 때는 항상 "좋아요"만 누르고, 이미 눌러져 있으면 그대로 둔다(토글 안 함).
    force = request.args.get("mode") == "force"

    if existing:
        if force:
            liked = True
        else:
            db.session.delete(existing)
            post.like_count = max(0, (post.like_count or 0) - 1)
            liked = False
    else:
        db.session.add(Like(post_id=post.id, user_id=current_user.id))
        post.like_count = (post.like_count or 0) + 1
        liked = True

    db.session.commit()

    if _wants_json():
        return jsonify(liked=liked, like_count=post.like_count)
    return redirect(request.referrer or url_for("posts.detail", post_id=post.id))


@posts_bp.route("/file/<int:file_id>/view")
@login_required
def serve_file(file_id):
    """게시물에 첨부된 파일 서빙 전용 엔드포인트.

    drive.view_file 은 "내 드라이브"용이라 파일 소유자만 볼 수 있다.
    게시물에 붙은 첨부파일은 그 게시물을 볼 수 있는 사람이면 누구나 봐야 하므로 분리한다.
    (지금은 public/community/unlisted 는 모두 허용, private 만 작성자 전용으로 제한하는 단순 규칙)
    """
    file = File.query.filter_by(id=file_id, is_deleted=False).first_or_404()
    attachment = PostFile.query.filter_by(file_id=file.id).first()
    if not attachment:
        abort(404)

    post = attachment.post
    if post.is_deleted:
        abort(404)
    if post.visibility == "private" and current_user.id != post.author_id:
        abort(403)

    return send_file(absolute_path(file.storage_path), download_name=file.original_name, as_attachment=False)


@posts_bp.route("/<int:post_id>/comment", methods=["POST"])
@login_required
def comment(post_id):
    post = Post.query.filter_by(id=post_id, is_deleted=False).first_or_404()
    content = request.form.get("content", "").strip()
    new_comment = None
    if content:
        new_comment = Comment(post_id=post.id, author_id=current_user.id, content=content)
        db.session.add(new_comment)
        post.comment_count = (post.comment_count or 0) + 1
        db.session.commit()

    if _wants_json():
        if new_comment is None:
            return jsonify(ok=False, error="댓글 내용을 입력해주세요."), 400
        return jsonify(
            ok=True,
            comment_count=post.comment_count,
            comment={
                "id": new_comment.id,
                "author_display": current_user.display,
                "author_initial": current_user.display[:1].upper(),
                "content": new_comment.content,
                "created_at": new_comment.created_at.strftime("%Y-%m-%d %H:%M"),
            },
        )
    return redirect(url_for("posts.detail", post_id=post.id))


@posts_bp.route("/<int:post_id>/comments")
@login_required
def comments_json(post_id):
    """댓글창(하단 시트)을 열 때 홈/커뮤니티 피드에서 새로고침 없이 댓글 목록을 불러오기 위한 엔드포인트."""
    post = Post.query.filter_by(id=post_id, is_deleted=False).first_or_404()
    comments = (
        Comment.query.filter_by(post_id=post.id, is_deleted=False).order_by(Comment.created_at.asc()).all()
    )
    liked = Like.query.filter_by(post_id=post.id, user_id=current_user.id).first() is not None
    return jsonify(
        post_id=post.id,
        title=post.title,
        like_count=post.like_count,
        liked=liked,
        comment_count=post.comment_count,
        comments=[
            {
                "id": c.id,
                "author_display": c.author.display,
                "author_initial": c.author.display[:1].upper(),
                "content": c.content,
                "created_at": c.created_at.strftime("%Y-%m-%d %H:%M"),
            }
            for c in comments
        ],
    )
