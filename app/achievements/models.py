"""업적 / 유저 업적 / 포인트 적립 로그.

condition_type + condition_value 는 지금은 단순 규칙 기반이다.
예) condition_type="post_count", condition_value=10  ->  게시물 10개 작성 시 달성.
나중에 평가 로직이 복잡해지면 condition_type 별 evaluator 함수를 매핑하는 방식으로 확장.
"""

from datetime import datetime

from app.extensions import db


class Achievement(db.Model):
    __tablename__ = "achievements"

    id = db.Column(db.Integer, primary_key=True)
    code = db.Column(db.String(50), unique=True, nullable=False)
    name = db.Column(db.String(100), nullable=False)
    description = db.Column(db.String(255))
    icon = db.Column(db.String(50), default="🏆")
    xp_reward = db.Column(db.Integer, default=0)

    condition_type = db.Column(db.String(50))
    condition_value = db.Column(db.Integer, default=0)


class UserAchievement(db.Model):
    __tablename__ = "user_achievements"

    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey("users.id"), nullable=False, index=True)
    achievement_id = db.Column(db.Integer, db.ForeignKey("achievements.id"), nullable=False, index=True)
    achieved_at = db.Column(db.DateTime, default=datetime.utcnow)

    __table_args__ = (db.UniqueConstraint("user_id", "achievement_id", name="uq_user_achievement"),)

    achievement = db.relationship("Achievement")


class PointLog(db.Model):
    """포인트 변동 이력 (감사/디버깅/어뷰징 추적용)."""

    __tablename__ = "point_logs"

    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey("users.id"), nullable=False, index=True)
    amount = db.Column(db.Integer, nullable=False)
    reason = db.Column(db.String(100))
    created_at = db.Column(db.DateTime, default=datetime.utcnow)
