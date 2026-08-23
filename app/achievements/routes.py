from flask import Blueprint, render_template
from flask_login import login_required

from app.achievements.models import Achievement

achievements_bp = Blueprint("achievements", __name__)


@achievements_bp.route("/")
@login_required
def index():
    achievements = Achievement.query.order_by(Achievement.id).all()
    return render_template("achievements/index.html", achievements=achievements)
