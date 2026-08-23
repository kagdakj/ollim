from flask import Blueprint, redirect, render_template, url_for
from flask_login import current_user, login_required

from app.posts.models import Post
from app.posts.services import liked_post_ids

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
    posts = (
        Post.query.filter(Post.is_deleted.is_(False), Post.visibility.in_(["public", "community"]))
        .order_by(Post.like_count.desc())
        .limit(60)
        .all()
    )
    return render_template("main/explore.html", posts=posts, liked_ids=liked_post_ids(current_user, posts))
