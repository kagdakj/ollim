from flask import Blueprint, render_template
from flask_login import login_required

social_bp = Blueprint("social", __name__)


@social_bp.route("/")
@login_required
def index():
    # TODO(Phase3): 친구/팔로우 목록, 추천 친구 리스트 렌더링.
    return render_template("social/index.html")
