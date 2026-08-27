from flask import Blueprint, redirect, render_template, request, url_for
from flask_login import current_user, login_required
from sqlalchemy import and_ as db_and, or_ as db_or
from sqlalchemy.orm import joinedload, selectinload

from app.communities.models import Community, CommunityMember
from app.posts.models import Post, PostFile
from app.posts.services import liked_post_ids
from app.users.models import User

main_bp = Blueprint("main", __name__)


def _visible_posts():
    """로그인한 사용자가 전역 피드/둘러보기에서 볼 수 있는 게시물 쿼리.

    posts.new 는 커뮤니티 게시물에 visibility="community" 를 붙이는데, 이 값만으로는
    승인제 커뮤니티인지 아닌지 구분되지 않는다. 그래서 visibility 만 보고 거르면
    승인이 필요한 커뮤니티의 글이 비멤버 피드까지 그대로 새어나간다.
    멤버십을 직접 조인해서, community_id 가 있는 글은 그 커뮤니티 멤버에게만 보여준다.
    """
    return Post.query.outerjoin(
        CommunityMember,
        db_and(
            CommunityMember.community_id == Post.community_id,
            CommunityMember.user_id == current_user.id,
        ),
    ).filter(
        Post.is_deleted.is_(False),
        Post.visibility.in_(["public", "community"]),
        db_or(Post.community_id.is_(None), CommunityMember.id.isnot(None)),
    )


def _feed_loads(query):
    """피드 카드가 쓰는 연관 객체를 미리 붙인다 (게시물 30개에 쿼리 100개 넘게 나가던 자리)."""
    return query.options(
        joinedload(Post.author),
        joinedload(Post.community),
        selectinload(Post.attachments).joinedload(PostFile.file),
    )


@main_bp.route("/")
def home():
    if not current_user.is_authenticated:
        return redirect(url_for("auth.login"))

    posts = (
        _feed_loads(_visible_posts())
        .order_by(Post.created_at.desc())
        .limit(30)
        .all()
    )
    return render_template("main/home.html", posts=posts, liked_ids=liked_post_ids(current_user, posts))


@main_bp.route("/explore")
@login_required
def explore():
    q = request.args.get("q", "").strip()

    if q:
        # LIKE 와일드카드를 그대로 넘기면 "%" 한 글자만으로 전체 목록이 나온다.
        escaped = q.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
        like = f"%{escaped}%"
        posts = (
            _feed_loads(_visible_posts())
            .filter(
                db_or(
                    Post.title.ilike(like, escape="\\"),
                    Post.content.ilike(like, escape="\\"),
                )
            )
            .order_by(Post.created_at.desc())
            .limit(60)
            .all()
        )
        communities = (
            Community.query.filter(
                db_or(
                    Community.name.ilike(like, escape="\\"),
                    Community.slug.ilike(like, escape="\\"),
                    Community.description.ilike(like, escape="\\"),
                )
            )
            .order_by(Community.name.asc())
            .limit(30)
            .all()
        )
        users = (
            User.query.filter(
                db_or(
                    User.username.ilike(like, escape="\\"),
                    User.display_name.ilike(like, escape="\\"),
                )
            )
            .order_by(User.username.asc())
            .limit(30)
            .all()
        )
    else:
        posts = (
            _feed_loads(_visible_posts())
            .order_by(Post.like_count.desc())
            .limit(60)
            .all()
        )
        communities = []
        users = []

    return render_template(
        "main/explore.html",
        q=q,
        posts=posts,
        communities=communities,
        users=users,
        liked_ids=liked_post_ids(current_user, posts),
    )
