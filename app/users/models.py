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
    #
    # files.owner_id 가 users 를 가리키고 여기서 다시 files 를 가리켜 순환 참조가 된다.
    # use_alter 로 "알고 있는 순환"이라고 표시해 두지 않으면 SQLAlchemy 가 테이블 생성/삭제
    # 순서를 정하지 못해 경고를 내고, ALTER 를 요구하는 백엔드에서는 아예 DDL 이 깨진다.
    avatar_file_id = db.Column(
        db.Integer, db.ForeignKey("files.id", use_alter=True, name="fk_users_avatar_file"), nullable=True
    )
    profile_video_file_id = db.Column(
        db.Integer, db.ForeignKey("files.id", use_alter=True, name="fk_users_profile_video_file"), nullable=True
    )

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

    @property
    def is_active(self) -> bool:
        """UserMixin.is_active 는 무조건 True 라서, 덮어쓰지 않으면 정지된 계정도 그대로 로그인된다."""
        return bool(self.is_active_account)

    @property
    def can_show_profile_video(self) -> bool:
        """템플릿이 해금 레벨 숫자를 따로 들고 있으면 상수가 바뀌었을 때 서로 어긋난다. 판정은 여기 한 곳에서만."""
        from app.users.routes import PROFILE_VIDEO_UNLOCK_LEVEL

        return bool(self.profile_video_file_id) and (self.level or 0) >= PROFILE_VIDEO_UNLOCK_LEVEL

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

    # 배너 사진. 색 하나만 깔던 것을 사진으로 바꿀 수 있게 한다 (사진이 없으면 banner_color 사용).
    # avatar_file_id 와 같은 이유로 use_alter 로 순환 참조를 표시해 둔다.
    banner_file_id = db.Column(
        db.Integer,
        db.ForeignKey("files.id", use_alter=True, name="fk_profile_customizations_banner_file"),
        nullable=True,
    )
    # 배너 상자의 가로/세로 비율. 사진마다 어울리는 높이가 달라서 사이트 안에서 직접 조절한다.
    # (4.0 = 4:1. 값이 클수록 납작해진다)
    banner_ratio = db.Column(db.Float, default=4.0, nullable=False)
    # 사진에서 어느 높이를 보여줄지 (0=위쪽 100=아래쪽). object-position 의 Y 값.
    # 잘라내기 대신 이 값만 옮기면 원본을 건드리지 않고 "보이는 부분"을 고를 수 있다.
    banner_focus_y = db.Column(db.Integer, default=50, nullable=False)

    banner_file = db.relationship("File", foreign_keys=[banner_file_id])

    # 화면에서 허용할 범위. 라우트와 템플릿이 같은 기준을 쓰도록 여기 한 곳에만 적는다.
    RATIO_MIN = 1.5
    RATIO_MAX = 8.0

    @property
    def banner_style(self) -> str:
        """프로필 배너 상자에 그대로 넣을 CSS. 값은 아래 clamp 로 범위를 강제한다."""
        ratio = min(max(float(self.banner_ratio or 4.0), self.RATIO_MIN), self.RATIO_MAX)
        return f"aspect-ratio: {ratio:.2f};"

    @property
    def banner_focus_style(self) -> str:
        y = min(max(int(self.banner_focus_y if self.banner_focus_y is not None else 50), 0), 100)
        return f"object-position: 50% {y}%;"

    updated_at = db.Column(db.DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)

    user = db.relationship("User", back_populates="customization")
