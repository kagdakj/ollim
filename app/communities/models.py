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

    owner_id = db.Column(db.Integer, db.ForeignKey("users.id"), nullable=False)
    created_at = db.Column(db.DateTime, default=datetime.utcnow)

    roles = db.relationship("CommunityRole", backref="community", cascade="all, delete-orphan")
    members = db.relationship("CommunityMember", backref="community", cascade="all, delete-orphan")
    folders = db.relationship(
        "CommunityFolder", backref="community", cascade="all, delete-orphan", lazy="dynamic"
    )

    @property
    def member_count(self) -> int:
        # members 는 lazy="dynamic" 이 아니라 항상 리스트로 로드된다 (list.count 는
        # 인자가 필요해서 hasattr(..., "count") 체크로는 AppenderQuery 와 구분이 안 됨).
        return len(self.members)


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
