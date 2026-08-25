"""커뮤니티: 등급(Role) / 멤버 / 세부 폴더.

CommunityFolder 는 "커뮤니티 내부 세부 폴더" 그 자체이며, 동시에 왼쪽 사이드바에
표시되는 항목이기도 하다. 즉 UI 상의 사이드바 메뉴 = DB 의 CommunityFolder 목록.
구조를 하나로 유지해서 "폴더 시스템"과 "보기 좋은 사이드바"를 별도로 관리하지 않는다.
"""

from datetime import datetime

from app.extensions import db


class Community(db.Model):
    __tablename__ = "communities"

    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(80), nullable=False)
    slug = db.Column(db.String(80), unique=True, nullable=False, index=True)
    description = db.Column(db.Text)

    icon_file_id = db.Column(db.Integer, db.ForeignKey("files.id"), nullable=True)
    banner_file_id = db.Column(db.Integer, db.ForeignKey("files.id"), nullable=True)
    # 배너 상자의 가로/세로 비율과, 사진에서 보여줄 높이 (프로필 배너와 같은 규칙).
    banner_ratio = db.Column(db.Float, default=4.0, nullable=False)
    banner_focus_y = db.Column(db.Integer, default=50, nullable=False)

    # "open": 누구나 가입 버튼으로 즉시 가입. "approval": 가입 요청을 보내고 관리자가 승인해야 멤버가 된다.
    join_policy = db.Column(db.String(20), default="open", nullable=False)

    owner_id = db.Column(db.Integer, db.ForeignKey("users.id"), nullable=False)
    created_at = db.Column(db.DateTime, default=datetime.utcnow)

    roles = db.relationship("CommunityRole", backref="community", cascade="all, delete-orphan")
    members = db.relationship("CommunityMember", backref="community", cascade="all, delete-orphan")
    folders = db.relationship(
        "CommunityFolder", backref="community", cascade="all, delete-orphan", lazy="dynamic"
    )
    badges = db.relationship(
        "CommunityBadge", backref="community", cascade="all, delete-orphan", lazy="dynamic"
    )
    icon_file = db.relationship("File", foreign_keys=[icon_file_id])
    banner_file = db.relationship("File", foreign_keys=[banner_file_id])

    # 배너 비율 허용 범위 (ProfileCustomization 과 같은 기준).
    RATIO_MIN = 1.5
    RATIO_MAX = 8.0

    @property
    def banner_style(self) -> str:
        ratio = min(max(float(self.banner_ratio or 4.0), self.RATIO_MIN), self.RATIO_MAX)
        return f"aspect-ratio: {ratio:.2f};"

    @property
    def banner_focus_style(self) -> str:
        y = min(max(int(self.banner_focus_y if self.banner_focus_y is not None else 50), 0), 100)
        return f"object-position: 50% {y}%;"

    @property
    def member_count(self) -> int:
        # 커뮤니티 목록/둘러보기는 이 값을 커뮤니티마다 부른다. len(self.members) 로 세면
        # 모든 유저가 속한 공식 커뮤니티 때문에 화면 한 번에 멤버 테이블 전체가 올라온다.
        return (
            db.session.query(db.func.count(CommunityMember.id))
            .filter(CommunityMember.community_id == self.id)
            .scalar()
            or 0
        )


class CommunityRole(db.Model):
    """커뮤니티별 등급. permissions 는 JSON 문자열 배열(예: ["post.create", "member.manage"])."""

    __tablename__ = "community_roles"

    id = db.Column(db.Integer, primary_key=True)
    community_id = db.Column(db.Integer, db.ForeignKey("communities.id"), nullable=False, index=True)
    name = db.Column(db.String(50), nullable=False)
    permissions = db.Column(db.Text, default="[]")
    color = db.Column(db.String(20), default="#94a3b8")
    position = db.Column(db.Integer, default=0)


class CommunityMember(db.Model):
    __tablename__ = "community_members"

    id = db.Column(db.Integer, primary_key=True)
    community_id = db.Column(db.Integer, db.ForeignKey("communities.id"), nullable=False, index=True)
    user_id = db.Column(db.Integer, db.ForeignKey("users.id"), nullable=False, index=True)
    role_id = db.Column(db.Integer, db.ForeignKey("community_roles.id"), nullable=True)
    joined_at = db.Column(db.DateTime, default=datetime.utcnow)

    __table_args__ = (db.UniqueConstraint("community_id", "user_id", name="uq_community_user"),)

    user = db.relationship("User")
    role = db.relationship("CommunityRole")
    earned_badges = db.relationship(
        "CommunityBadge", secondary="community_member_badges", backref="holders", lazy="dynamic"
    )


class CommunityJoinRequest(db.Model):
    """join_policy == "approval" 인 커뮤니티에 보낸 가입 요청."""

    __tablename__ = "community_join_requests"

    id = db.Column(db.Integer, primary_key=True)
    community_id = db.Column(db.Integer, db.ForeignKey("communities.id"), nullable=False, index=True)
    user_id = db.Column(db.Integer, db.ForeignKey("users.id"), nullable=False, index=True)
    status = db.Column(db.String(20), default="pending", nullable=False)  # pending / approved / rejected
    message = db.Column(db.String(200))
    created_at = db.Column(db.DateTime, default=datetime.utcnow)

    __table_args__ = (db.UniqueConstraint("community_id", "user_id", name="uq_community_join_request"),)

    user = db.relationship("User")


community_member_badges = db.Table(
    "community_member_badges",
    db.Column("member_id", db.Integer, db.ForeignKey("community_members.id"), primary_key=True),
    db.Column("badge_id", db.Integer, db.ForeignKey("community_badges.id"), primary_key=True),
    db.Column("awarded_at", db.DateTime, default=datetime.utcnow),
)


class CommunityBadge(db.Model):
    """커뮤니티 전용 뱃지(굿즈). emoji 또는 커뮤니티 내 파일(icon_file_id)로 표현한다."""

    __tablename__ = "community_badges"

    id = db.Column(db.Integer, primary_key=True)
    community_id = db.Column(db.Integer, db.ForeignKey("communities.id"), nullable=False, index=True)
    name = db.Column(db.String(50), nullable=False)
    emoji = db.Column(db.String(10), default="🏅")
    icon_file_id = db.Column(db.Integer, db.ForeignKey("files.id"), nullable=True)
    color = db.Column(db.String(20), default="#f59e0b")
    description = db.Column(db.String(200))
    created_at = db.Column(db.DateTime, default=datetime.utcnow)

    icon_file = db.relationship("File", foreign_keys=[icon_file_id])


class CommunityFolder(db.Model):
    """커뮤니티 내부 세부 폴더 = 사이드바 카테고리."""

    __tablename__ = "community_folders"

    id = db.Column(db.Integer, primary_key=True)
    community_id = db.Column(db.Integer, db.ForeignKey("communities.id"), nullable=False, index=True)
    parent_id = db.Column(db.Integer, db.ForeignKey("community_folders.id"), nullable=True)
    name = db.Column(db.String(100), nullable=False)
    position = db.Column(db.Integer, default=0)
    created_at = db.Column(db.DateTime, default=datetime.utcnow)

    children = db.relationship("CommunityFolder", backref=db.backref("parent", remote_side=[id]))


def member_has_permission(user_id, community_id, permission: str) -> bool:
    """user_id 가 community_id 에서 permission(예: "post.delete")을 가지고 있는지.

    role.permissions 는 JSON 문자열 배열이고, "*" 는 모든 권한(Owner 기본 등급)을 의미한다.
    커뮤니티 소유자(owner_id)는 등급이 어떻든 항상 전체 권한을 갖는다.
    """
    import json

    from app.users.models import User

    user = User.query.get(user_id)
    if user and user.is_site_admin:
        return True

    community = Community.query.get(community_id)
    if community and community.owner_id == user_id:
        return True

    member = CommunityMember.query.filter_by(community_id=community_id, user_id=user_id).first()
    if not member or not member.role:
        return False
    try:
        perms = json.loads(member.role.permissions or "[]")
    except (TypeError, ValueError):
        perms = []
    return "*" in perms or permission in perms
