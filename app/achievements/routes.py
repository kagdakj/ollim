from flask import Blueprint, render_template
from flask_login import current_user, login_required

from app.achievements.models import Achievement, UserAchievement
from app.achievements.services import progress_for
from app.users.models import LevelDefinition

achievements_bp = Blueprint("achievements", __name__)


@achievements_bp.route("/")
@login_required
def index():
    achievements = Achievement.query.order_by(Achievement.id).all()
    earned_ids = {
        ua.achievement_id
        for ua in UserAchievement.query.filter_by(user_id=current_user.id).all()
    }

    rows = []
    for a in achievements:
        earned = a.id in earned_ids
        current_value, target = progress_for(current_user, a)
        rows.append(
            {
                "achievement": a,
                "earned": earned,
                "current": min(current_value, target) if target else current_value,
                "target": target,
            }
        )

    levels = LevelDefinition.query.order_by(LevelDefinition.level).all()
    next_level = next((level for level in levels if level.min_points > current_user.points), None)
    current_floor = max(
        (level.min_points for level in levels if level.min_points <= current_user.points), default=0
    )
    level_progress = 100
    if next_level:
        span = next_level.min_points - current_floor
        level_progress = ((current_user.points - current_floor) / span * 100) if span else 0

    return render_template(
        "achievements/index.html",
        rows=rows,
        earned_count=len(earned_ids),
        total_count=len(achievements),
        next_level=next_level,
        level_progress=level_progress,
    )
