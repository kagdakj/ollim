"""사용자, 레벨, 프로필 커스터마이징.

파일(File)과의 FK(avatar_file_id 등)는 문자열 테이블명("files")으로만 걸어서
users <-> drive 모듈 사이에 파이썬 순환 임포트가 생기지 않도록 한다.
"""

from datetime import datetime

from flask_login import UserMixin
from werkzeug.security import check_password_hash, generate_password_hash

from app.extensions import db

# 서버 전체의 최고 관리자 계정. 커뮤니티별 owner/role 과는 별개로, 이 아이디는 모든 커뮤니티에서
# 항상 전체 권한(member_has_permission)을 갖는다. (app/communities/models.py 참고)
SITE_ADMIN_USERNAME = "kagdakj"


class User(db.Model, UserMixin):
    __tablename__ = "users"

    id = db.Column(db.Integer, primary_key=True)
    username = db.Column(db.String(30), unique=True, nullable=False, index=True)
    email = db.Column(db.String(255), unique=True, nullable=False, index=True)
    password_hash = db.Column(db.String(255), nullable=False)

    display_name = db.Column(db.String(50))
    bio = db.Column(db.Text)

    # 프로필 사진 / 프로필 영상도 결국 drive.File 한 장(개)일 뿐이라는 것이 Ollim의 핵심 아이디어.
    avatar_file_id = db.Column(db.Integer, db.ForeignKey("files.id"), nullable=True)
    profile_video_file_id = db.Column(db.Integer, db.ForeignKey("files.id"), nullable=True)

    points = db.Column(db.Integer, default=0, nullable=False)
    level = db.Column(db.Integer, default=1, nullable=False)

    is_active_account = db.Column(db.Boolean, default=True, nullable=False)
    created_at = db.Column(db.DateTime, default=datetime.utcnow)
    updated_at = db.Column(db.DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)

    customization = db.relationship(
        "ProfileCustomization", uselist=False, back_populates="user", cascade="all, delete-orphan"
    )

    # --- 비밀번호 ---
    def set_password(self, raw_password: str) -> None:
        self.password_hash = generate_password_hash(raw_password)

    def check_password(self, raw_password: str) -> bool:
        return check_password_hash(self.password_hash, raw_password)

    # --- 편의 프로퍼티 ---
    @property
    def display(self) -> str:
        return self.display_name or self.username

    @property
    def is_site_admin(self) -> bool:
        """서버 최고 관리자 여부. username 기준이라 계정을 새로 만들어도 항상 이 아이디만 해당된다."""
        return self.username == SITE_ADMIN_USERNAME

    def __repr__(self) -> str:  # pragma: no cover
        return f"<User {self.username}>"


class LevelDefinition(db.Model):
    """레벨별 필요 포인트 및 해금 요소. flask seed-db 로 초기값을 채운다."""

    __tablename__ = "level_definitions"

    level = db.Column(db.Integer, primary_key=True)
    title = db.Column(db.String(50), nullable=False)
    min_points = db.Column(db.Integer, nullable=False)
    unlock_description = db.Column(db.String(255))


class ProfileCustomization(db.Model):
    """레벨업으로 해금되는 개인 페이지 꾸미기 설정."""

    __tablename__ = "profile_customizations"

    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey("users.id"), unique=True, nullable=False)

    theme = db.Column(db.String(30), default="default")
    banner_color = db.Column(db.String(20), default="#6366f1")
    accent_color = db.Column(db.String(20), default="#8b5cf6")
    layout = db.Column(db.String(20), default="grid")  # grid / list / mosaic
    show_achievements = db.Column(db.Boolean, default=True)

    updated_at = db.Column(db.DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)

    user = db.relationship("User", back_populates="customization")
