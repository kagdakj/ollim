from flask import Blueprint, render_template
from flask_login import current_user, login_required

from app.posts.models import Post
from app.users.models import User

users_bp = Blueprint("users", __name__)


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

    return render_template(
        "users/profile.html",
        profile_user=profile_user,
        posts=posts,
        is_self=is_self,
    )
