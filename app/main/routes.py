from flask import Blueprint, redirect, render_template, request, url_for
from flask_login import current_user, login_required
from sqlalchemy import or_ as db_or

from app.communities.models import Community
from app.posts.models import Post
from app.posts.services import liked_post_ids
from app.users.models import User

main_bp = Blueprint("main", __name__)


@main_bp.route("/")
def home():
    if not current_user.is_authenticated:
        return redirect(url_for("auth.login"))

    posts = (
        Post.query.filter(Post.is_deleted.is_(False), Post.visibility.in_(["public", "community"]))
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
        like = f"%{q}%"
        posts = (
            Post.query.filter(
                Post.is_deleted.is_(False),
                Post.visibility.in_(["public", "community"]),
                db_or(Post.title.ilike(like), Post.content.ilike(like)),
            )
            .order_by(Post.created_at.desc())
            .limit(60)
            .all()
        )
        communities = (
            Community.query.filter(
                db_or(
                    Community.name.ilike(like),
                    Community.slug.ilike(like),
                    Community.description.ilike(like),
                )
            )
            .order_by(Community.name.asc())
            .limit(30)
            .all()
        )
        users = (
            User.query.filter(
                db_or(User.username.ilike(like), User.display_name.ilike(like))
            )
            .order_by(User.username.asc())
            .limit(30)
            .all()
        )
    else:
        posts = (
            Post.query.filter(Post.is_deleted.is_(False), Post.visibility.in_(["public", "community"]))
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
