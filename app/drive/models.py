"""개인 드라이브: 파일 / 파일 권한 / 공유 링크.

핵심 원칙:
- "폴더"는 DB 테이블이 아니라 storage/ 안의 실제 디렉터리 그 자체다.
  즉 사용자가 만든 폴더 구조 = 디스크에 실제로 존재하는 경로 (storage/<username>/...).
  폴더의 존재/이름/중첩 구조는 오직 파일시스템이 source of truth 이고,
  DB(File) 는 "이 경로의 바이트를 누가 소유하고 누구에게 어떤 권한을 줬는가"만 관리한다.
  => 폴더 탐색은 DB 쿼리가 아니라 os.scandir 로 처리한다 (app/drive/services.py).
- Post(게시물)는 File 을 소유하지 않고 참조(post_files)만 한다.
  => 같은 파일이 내 드라이브 + 여러 커뮤니티 게시물에서 동시에 쓰일 수 있다.
- 개별 파일 삭제는 소프트 삭제(is_deleted)로 시작한다. 참조가 남아있는 파일을 실제로 지우면
  게시물이 깨지기 때문에, 실제 바이너리는 그대로 두고 Drive 화면에서만 숨긴다.
  (폴더 자체를 삭제할 때는 게시물에서 쓰는 파일이 있으면 막는다 — services.py)
"""

import os
from datetime import datetime

from app.extensions import db


class File(db.Model):
    __tablename__ = "files"

    id = db.Column(db.Integer, primary_key=True)
    owner_id = db.Column(db.Integer, db.ForeignKey("users.id"), nullable=False, index=True)

    # STORAGE_ROOT 기준 상대 경로 = 실제 디스크 경로 그 자체 (숨기거나 뒤섞지 않음).
    # 예: "kagdakj/Photos/vacation.jpg" -> storage/kagdakj/Photos/vacation.jpg
    #     -> 웹에서는 /drive/Photos/vacation.jpg 로 그대로 접근 가능.
    storage_path = db.Column(db.String(500), nullable=False, unique=True, index=True)

    mime_type = db.Column(db.String(120))
    size = db.Column(db.Integer, default=0)
    checksum = db.Column(db.String(64))  # sha256

    created_at = db.Column(db.DateTime, default=datetime.utcnow, index=True)
    updated_at = db.Column(db.DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)

    is_deleted = db.Column(db.Boolean, default=False, index=True)
    deleted_at = db.Column(db.DateTime, nullable=True)

    @property
    def original_name(self) -> str:
        """실제 디스크상의 파일명 = 표시명. 별도 컬럼으로 중복 저장하지 않는다."""
        return os.path.basename(self.storage_path)

    @property
    def folder_path(self) -> str:
        """이 파일이 들어있는 폴더의, 사용자 루트 기준 상대 경로. 루트면 빈 문자열."""
        rel_dir = os.path.dirname(self.storage_path)  # "<username>" 또는 "<username>/Photos"
        parts = rel_dir.split("/", 1)
        return parts[1] if len(parts) > 1 else ""

    @property
    def is_image(self) -> bool:
        return bool(self.mime_type) and self.mime_type.startswith("image/")

    @property
    def is_video(self) -> bool:
        return bool(self.mime_type) and self.mime_type.startswith("video/")

    @property
    def is_audio(self) -> bool:
        return bool(self.mime_type) and self.mime_type.startswith("audio/")

    @property
    def is_pdf(self) -> bool:
        return self.mime_type == "application/pdf"

    @property
    def is_text(self) -> bool:
        return bool(self.mime_type) and (
            self.mime_type.startswith("text/") or self.mime_type in ("application/json",)
        )

    @property
    def human_size(self) -> str:
        size = self.size or 0
        for unit in ("B", "KB", "MB", "GB"):
            if size < 1024:
                return f"{size:.0f}{unit}" if unit == "B" else f"{size:.1f}{unit}"
            size /= 1024
        return f"{size:.1f}TB"


class FilePermission(db.Model):
    """파일 단위 공유 권한 (Drive 내부 공유용. Post 공개 범위와는 별개)."""

    __tablename__ = "file_permissions"

    id = db.Column(db.Integer, primary_key=True)
    file_id = db.Column(db.Integer, db.ForeignKey("files.id"), nullable=False, index=True)
    user_id = db.Column(db.Integer, db.ForeignKey("users.id"), nullable=False, index=True)
    permission = db.Column(db.String(20), nullable=False, default="viewer")  # viewer/commenter/editor/owner
    created_at = db.Column(db.DateTime, default=datetime.utcnow)

    __table_args__ = (db.UniqueConstraint("file_id", "user_id", name="uq_file_user_permission"),)


class ShareLink(db.Model):
    """링크 공유 (토큰만 있으면 열람 가능한 방식).

    file_id 가 있으면 파일 하나만 공유하는 링크, folder_path 가 있으면 폴더 전체를 공유하는
    링크다(둘 중 하나만 채워진다). permission == "editor" 인 폴더 링크는 로그인 없이도
    누구나 파일을 올리거나 지울 수 있는 "공동 업로드/편집" 링크가 된다.
    """

    __tablename__ = "share_links"

    id = db.Column(db.Integer, primary_key=True)
    owner_id = db.Column(db.Integer, db.ForeignKey("users.id"), nullable=False, index=True)
    file_id = db.Column(db.Integer, db.ForeignKey("files.id"), nullable=True, index=True)
    folder_path = db.Column(db.String(500), nullable=True)  # 소유자 루트 기준 상대경로, 루트면 ""
    token = db.Column(db.String(64), unique=True, nullable=False, index=True)
    permission = db.Column(db.String(20), default="viewer")  # viewer / editor
    expires_at = db.Column(db.DateTime, nullable=True)
    password_hash = db.Column(db.String(255), nullable=True)
    created_at = db.Column(db.DateTime, default=datetime.utcnow)

    file = db.relationship("File")
    owner = db.relationship("User")

    @property
    def is_expired(self) -> bool:
        return bool(self.expires_at) and self.expires_at < datetime.utcnow()

    @property
    def is_folder_link(self) -> bool:
        return self.file_id is None
