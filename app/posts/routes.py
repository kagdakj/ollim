import os

from flask import Blueprint, abort, flash, jsonify, redirect, render_template, request, send_file, url_for
from flask_login import current_user, login_required
from sqlalchemy.orm import joinedload, selectinload

from app.communities.models import Community, CommunityFolder, CommunityMember, member_has_permission
from app.drive import images
from app.drive import services as drive_services
from app.drive.models import File
from app.drive.services import absolute_path
from app.extensions import db
from app.posts.models import Comment, Like, Post, PostFile, PostView

posts_bp = Blueprint("posts", __name__)


def _wants_json():
    """fetch()로 온 요청인지 확인 (일반 폼 제출과 구분해서 리다이렉트 대신 JSON을 준다)."""
    return request.headers.get("X-Requested-With") == "fetch"


def _comment_payload(comment):
    """Serialize a comment, including the author's selected profile media."""
    author = comment.author
    has_profile_video = bool(author.can_show_profile_video)
    return {
        "id": comment.id,
        "author_display": author.display,
        "author_initial": author.display[:1].upper(),
        "author_avatar_url": (
            url_for("users.avatar", username=author.username) if author.avatar_file_id else None
        ),
        "author_profile_video_url": (
            url_for("users.profile_video", username=author.username) if has_profile_video else None
        ),
        "content": comment.content,
        "created_at": comment.created_at.strftime("%Y-%m-%d %H:%M"),
    }


def _can_post_to(community):
    """이 커뮤니티에 글을 쓸 수 있는 사람인지. 멤버이거나 post.create 권한이 있으면 된다."""
    if member_has_permission(current_user.id, community.id, "post.create"):
        return True
    return (
        CommunityMember.query.filter_by(community_id=community.id, user_id=current_user.id).first()
        is not None
    )


@posts_bp.route("/new", methods=["GET", "POST"])
@login_required
def new():
    community_slug = request.args.get("community") or request.form.get("community_slug")
    community = Community.query.filter_by(slug=community_slug).first() if community_slug else None

    # slug 는 쿼리스트링/폼에서 그대로 넘어오므로, 여기서 막지 않으면 가입한 적도 없는
    # (특히 승인제) 커뮤니티에 아무나 글을 밀어넣을 수 있다. GET(작성 화면)과 POST(게시) 양쪽 모두 차단.
    if community and not _can_post_to(community):
        abort(403)

    if request.method == "POST":
        title = request.form.get("title", "").strip()
        content = request.form.get("content", "").strip()

        # 캐러셀 순서는 사용자가 고른 순서여야 하는데, 체크박스는 언제나 DOM 순서로 제출돼서
        # 그 순서를 보존하지 못한다. 그래서 화면이 관리하는 선택 순서(file_ids_ordered)를 우선 쓰고,
        # 스크립트가 안 도는 환경에서는 예전처럼 체크박스 목록으로 되돌아간다.
        ordered_raw = request.form.get("file_ids_ordered", "")
        file_ids = (
            list(dict.fromkeys(int(v) for v in ordered_raw.split(",") if v.isdigit()))
            if ordered_raw
            else request.form.getlist("file_ids", type=int)
        )

        folder_id = request.form.get("folder_id", type=int)
        # folder_id 도 폼 값이라, 이 커뮤니티의 폴더가 맞는지 확인하지 않으면
        # 남의 커뮤니티 사이드바 폴더에 게시물을 꽂아 넣을 수 있다.
        folder = (
            CommunityFolder.query.filter_by(id=folder_id, community_id=community.id).first()
            if community and folder_id
            else None
        )

        # 빠른 업로드 바이트는 커밋 전에 이미 디스크에 쓰이기 때문에, 중간에 실패하면
        # 행과 파일이 따로 놀며 고아가 된다. 실패 시 둘 다 되돌린다.
        written_paths = []
        try:
            # "빠른 업로드": 드라이브에 미리 올려두지 않은 파일도, 게시물 작성 화면에서 바로 올려서
            # 같은 게시물에 붙일 수 있게 한다. 실제로는 내 드라이브 최상위에 그대로 저장되는 File이라서
            # 게시 후 드라이브에서도 똑같이 보이고 관리할 수 있다 (Drive-first 원칙 유지).
            quick_files = [f for f in request.files.getlist("quick_upload") if f and f.filename]
            quick_file_rows = []
            for f in quick_files:
                storage_path, size, checksum = drive_services.save_upload(f, current_user.username, "")
                written_paths.append(storage_path)
                # 확장자를 우선한다. 브라우저는 .m4a/.flac 같은 걸 octet-stream 으로 보내는데,
                # 그대로 저장하면 음악을 올려도 게시물에서 플레이어가 안 뜬다.
                mime_type = drive_services.guess_mime(f.filename, f.mimetype)
                new_file = File(
                    owner_id=current_user.id,
                    storage_path=storage_path,
                    mime_type=mime_type,
                    size=size,
                    checksum=checksum,
                )
                db.session.add(new_file)
                quick_file_rows.append(new_file)
            if quick_file_rows:
                db.session.flush()

            # 파일 첨부는 이제 선택사항. 대신 파일도 없고 글도 하나도 없으면 빈 게시물이라 막는다.
            if not file_ids and not quick_file_rows and not title and not content:
                flash("파일을 첨부하거나, 글을 작성해주세요.", "error")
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
                    folder_id=folder.id if folder else None,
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
                for file in quick_file_rows:
                    db.session.add(PostFile(post_id=post.id, file_id=file.id, position=position))
                    position += 1

                db.session.commit()
                # 여기까지 오면 파일과 참조가 함께 확정된다. 뒤(업적 처리)에서 터지더라도
                # 이미 게시된 글이 참조하는 바이트를 지우면 안 되므로 되돌림 대상에서 뺀다.
                written_paths.clear()

                from app.achievements.services import award_points, check_and_award

                award_points(current_user, 10, reason="post_create")
                check_and_award(current_user)
                db.session.commit()

                flash("게시물을 올렸습니다. (+10 XP)", "success")

                if community:
                    return redirect(url_for("communities.detail", slug=community.slug))
                return redirect(url_for("users.profile", username=current_user.username))
        except Exception:
            db.session.rollback()
            for storage_path in written_paths:
                drive_services.remove_file_quietly(drive_services.absolute_path(storage_path))
            raise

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
            # 폴더 이름에 흔히 들어가는 "_" 는 LIKE 에서 아무 글자나 매칭하는 와일드카드라,
            # 그대로 두면 "my_pics" 패턴이 "myXpics" 같은 다른 폴더까지 끌어온다.
            escaped_prefix = prefix.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
            rows = File.query.filter(
                File.owner_id == current_user.id,
                File.storage_path.like(f"{escaped_prefix}/%", escape="\\"),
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

    # 템플릿이 캐러셀에서 att.file 을 장마다 꺼내 써서, 그냥 두면 첨부 수만큼 쿼리가 더 나간다.
    # 위 조회수 커밋이 세션을 만료시키므로 반드시 커밋 뒤에 붙여야 렌더링까지 살아남는다.
    post = (
        Post.query.options(selectinload(Post.attachments).joinedload(PostFile.file))
        .filter_by(id=post_id, is_deleted=False)
        .first_or_404()
    )

    # 댓글마다 author 를 꺼내 쓰므로(템플릿의 아바타/이름), 미리 붙여서 댓글 수만큼의 추가 쿼리를 막는다.
    comments = (
        Comment.query.options(joinedload(Comment.author))
        .filter_by(post_id=post.id, is_deleted=False)
        .order_by(Comment.created_at.asc())
        .all()
    )
    liked = False
    if current_user.is_authenticated:
        liked = Like.query.filter_by(post_id=post.id, user_id=current_user.id).first() is not None

    return render_template("posts/detail.html", post=post, comments=comments, liked=liked)


@posts_bp.route("/<int:post_id>/delete", methods=["POST"])
@login_required
def delete(post_id):
    """게시물 삭제. 작성자 본인이거나, 그 커뮤니티에서 post.delete 권한(모더레이터 이상)이 있으면 가능.
    File 자체는 지우지 않는다 (드라이브에는 그대로 남아있어야 함) — PostFile 참조만 끊어지는 셈."""
    post = Post.query.filter_by(id=post_id, is_deleted=False).first_or_404()

    is_author = post.author_id == current_user.id
    can_moderate = bool(
        post.community_id and member_has_permission(current_user.id, post.community_id, "post.delete")
    )
    if not (is_author or can_moderate):
        abort(403)

    post.is_deleted = True
    db.session.commit()

    if _wants_json():
        return jsonify(ok=True)

    flash("게시물을 삭제했습니다.", "success")
    if post.community_id and post.community:
        return redirect(url_for("communities.detail", slug=post.community.slug))
    return redirect(url_for("users.profile", username=current_user.username))


@posts_bp.route("/<int:post_id>/like", methods=["POST"])
@login_required
def like(post_id):
    post = Post.query.filter_by(id=post_id, is_deleted=False).first_or_404()
    existing = Like.query.filter_by(post_id=post.id, user_id=current_user.id).first()
    # mode=force : 인스타처럼 더블탭했을 때는 항상 "좋아요"만 누르고, 이미 눌러져 있으면 그대로 둔다(토글 안 함).
    force = request.args.get("mode") == "force"

    newly_liked = False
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
        newly_liked = True

    if newly_liked and post.author_id != current_user.id:
        from app.social.services import notify

        notify(post.author_id, "like", actor_id=current_user.id, post_id=post.id)

    db.session.commit()

    if newly_liked:
        from app.achievements.services import check_and_award

        check_and_award(post.author)
        db.session.commit()

    if _wants_json():
        return jsonify(liked=liked, like_count=post.like_count)
    return redirect(request.referrer or url_for("posts.detail", post_id=post.id))


def _require_visible_file(file_id):
    """게시물 첨부로 공개된 파일인지 확인하고 File 을 돌려준다. 아니면 404/403 으로 끝낸다.

    같은 File 이 여러 게시물에 동시에 붙을 수 있어서(모델 주석 참고), 참조 중 아무거나 하나를
    골라 판단하면 공개 게시물의 이미지가 막히거나 비공개 게시물의 파일이 새어나간다.
    살아있는 참조 전부를 보고, 하나라도 private 이 아니면 공개된 파일로 취급한다.
    """
    file = File.query.filter_by(id=file_id, is_deleted=False).first_or_404()

    refs = (
        db.session.query(Post.visibility, Post.author_id)
        .join(PostFile, PostFile.post_id == Post.id)
        .filter(PostFile.file_id == file.id, Post.is_deleted.is_(False))
        .all()
    )
    if not refs:
        abort(404)
    if all(visibility == "private" for visibility, _ in refs):
        author_ids = {author_id for _, author_id in refs}
        if current_user.id != file.owner_id and current_user.id not in author_ids:
            abort(403)
    return file


@posts_bp.route("/file/<int:file_id>/view")
@login_required
def serve_file(file_id):
    """게시물에 첨부된 파일 서빙 전용 엔드포인트.

    drive.view_file 은 "내 드라이브"용이라 파일 소유자만 볼 수 있다.
    게시물에 붙은 첨부파일은 그 게시물을 볼 수 있는 사람이면 누구나 봐야 하므로 분리한다.
    (지금은 public/community/unlisted 는 모두 허용, private 만 작성자 전용으로 제한하는 단순 규칙)
    """
    file = _require_visible_file(file_id)

    path = absolute_path(file.storage_path)
    # 드라이브의 파일 삭제는 소프트 삭제라서 File 행이 실제 바이트보다 오래 사는 일이 흔하다.
    # 그대로 send_file 에 넘기면 FileNotFoundError 로 500 이 난다.
    if not os.path.isfile(path):
        abort(404)

    as_attachment = request.args.get("download") == "1"
    return send_file(path, download_name=file.original_name, as_attachment=as_attachment)


@posts_bp.route("/file/<int:file_id>/poster", methods=["GET", "POST"])
@login_required
def file_poster(file_id):
    """영상 첨부의 미리보기 한 장(포스터).

    GET  : 캐시된 포스터를 준다. 아직 없으면 404 — 화면 쪽에서 그때 만들어 올린다.
    POST : 브라우저가 <canvas> 로 뽑은 프레임을 캐시에 넣는다. 남의 영상 썸네일을
           엉뚱한 그림으로 바꿔치기하지 못하도록 **파일 소유자만** 올릴 수 있다.
    """
    file = _require_visible_file(file_id)
    if not file.is_video:
        abort(404)

    if request.method == "POST":
        if file.owner_id != current_user.id:
            abort(403)
        upload = request.files.get("poster")
        if not upload:
            return jsonify(ok=False, error="이미지가 없습니다."), 400
        if images.save_poster(file.id, upload.read()):
            return jsonify(ok=True)
        return jsonify(ok=False, error="미리보기를 저장하지 못했습니다."), 400

    cached = images.poster_path(file.id)
    if not os.path.isfile(cached):
        abort(404)
    # 영상 내용은 바뀌지 않으므로 포스터도 사실상 불변이다. 길게 캐시해도 안전하다.
    return send_file(cached, mimetype="image/webp", max_age=604800)


@posts_bp.route("/<int:post_id>/repost", methods=["POST"])
@login_required
def repost(post_id):
    """인스타 리포스트처럼, 게시물을 "보내기" 버튼으로 내 프로필 또는 내가 속한 다른 커뮤니티에
    작은 미리보기로 다시 올린다. 원본 파일/게시물은 복사하지 않고 repost_of_id 로만 참조한다."""
    original = Post.query.filter_by(id=post_id, is_deleted=False).first_or_404()
    if original.visibility == "private" and original.author_id != current_user.id:
        abort(403)

    target_community_id = request.form.get("target_community_id", type=int)
    caption = request.form.get("caption", "").strip()

    target_community = None
    if target_community_id:
        target_community = Community.query.get(target_community_id)
        is_member = target_community and CommunityMember.query.filter_by(
            community_id=target_community.id, user_id=current_user.id
        ).first()
        if not is_member:
            abort(403)

    # 리포스트를 또 리포스트해도 항상 최초 원본을 가리키게 해서 미리보기 체인이 길어지지 않게 한다.
    root = original.repost_of or original

    new_post = Post(
        author_id=current_user.id,
        community_id=target_community.id if target_community else None,
        title=None,
        content=caption or None,
        visibility="community" if target_community else "public",
        repost_of_id=root.id,
    )
    db.session.add(new_post)
    db.session.commit()

    from app.achievements.services import award_points, check_and_award

    award_points(current_user, 5, reason="post_repost")
    check_and_award(current_user)
    db.session.commit()

    redirect_url = (
        url_for("communities.detail", slug=target_community.slug)
        if target_community
        else url_for("users.profile", username=current_user.username)
    )

    if _wants_json():
        return jsonify(ok=True, post_id=new_post.id, redirect_url=redirect_url)

    flash("게시물을 보냈습니다.", "success")
    return redirect(redirect_url)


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

        if post.author_id != current_user.id:
            from app.social.services import notify

            db.session.flush()
            notify(post.author_id, "comment", actor_id=current_user.id, post_id=post.id, comment_id=new_comment.id)

        db.session.commit()

        from app.achievements.services import check_and_award

        # 댓글 작성자와 게시물 작성자는 각각 "댓글 작성" 및 "댓글 받음" 업적을 진행한다.
        check_and_award(current_user)
        if post.author_id != current_user.id:
            check_and_award(post.author)
        db.session.commit()

    if _wants_json():
        if new_comment is None:
            return jsonify(ok=False, error="댓글 내용을 입력해주세요."), 400
        return jsonify(ok=True, comment_count=post.comment_count, comment=_comment_payload(new_comment))
    return redirect(url_for("posts.detail", post_id=post.id))


@posts_bp.route("/<int:post_id>/comments")
@login_required
def comments_json(post_id):
    """댓글창(하단 시트)을 열 때 홈/커뮤니티 피드에서 새로고침 없이 댓글 목록을 불러오기 위한 엔드포인트."""
    post = Post.query.filter_by(id=post_id, is_deleted=False).first_or_404()
    # _comment_payload 가 댓글마다 author 를 건드리므로, 미리 붙여서 N+1 을 막는다.
    comments = (
        Comment.query.options(joinedload(Comment.author))
        .filter_by(post_id=post.id, is_deleted=False)
        .order_by(Comment.created_at.asc())
        .all()
    )
    liked = Like.query.filter_by(post_id=post.id, user_id=current_user.id).first() is not None
    return jsonify(
        post_id=post.id,
        title=post.title,
        like_count=post.like_count,
        liked=liked,
        comment_count=post.comment_count,
        comments=[_comment_payload(c) for c in comments],
    )
