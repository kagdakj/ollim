"""업로드 1건을 끝까지 처리하는 파이프라인.

내 드라이브 업로드(/drive/_upload)와 공유 링크 공동 업로드(/s/<token>/upload)가
"저장 -> 메타데이터 정리 -> 중복 검사 -> File 행 생성 -> 썸네일" 이라는 똑같은 일을 한다.
라우트는 "누구의 어느 폴더에 넣을지"만 정하고 나머지는 전부 여기서 처리한다.

파일 하나의 실패가 나머지 업로드를 끌고 넘어지면 안 되기 때문에, 이 모듈은 예외를 던지는
대신 실패 사유를 담은 UploadResult 를 돌려준다. 커밋은 호출부가 한다.
"""

import os
from dataclasses import dataclass

from sqlalchemy.exc import SQLAlchemyError

from app.drive import images, services
from app.drive.models import File
from app.extensions import db


@dataclass
class UploadResult:
    """업로드 1건의 결과. status 는 stored / duplicate / skipped / error 중 하나."""

    status: str
    name: str
    file: File | None = None
    message: str | None = None

    @property
    def stored(self) -> bool:
        return self.status == "stored"


def _find_duplicate(owner_id: int, checksum: str, storage_path: str) -> File | None:
    """같은 폴더 안에 내용이 완전히 같은 파일이 이미 있는지 찾는다.

    폴더를 넘나드는 중복까지 막으면 "정리하려고 일부러 복사해 둔 사진"까지 사라져서
    당황스럽다. 사진을 통째로 다시 올렸을 때만 걸리도록 같은 폴더로 범위를 좁힌다.
    """
    if not checksum:
        return None

    folder = os.path.dirname(storage_path)
    candidates = File.query.filter(
        File.owner_id == owner_id,
        File.checksum == checksum,
        File.is_deleted.is_(False),
        File.storage_path != storage_path,
    ).all()
    for candidate in candidates:
        if os.path.dirname(candidate.storage_path) == folder:
            return candidate
    return None


def store_upload(
    file_storage,
    owner_id: int,
    username: str,
    rel_dir: str,
    *,
    strip_metadata: bool = True,
    skip_duplicates: bool = True,
) -> UploadResult:
    """업로드된 파일 하나를 저장하고 File 행을 만든다 (커밋은 하지 않는다)."""
    name = os.path.basename(file_storage.filename or "") if file_storage else ""
    if not file_storage or not file_storage.filename:
        return UploadResult("skipped", name or "(이름 없음)", message="빈 파일")

    try:
        storage_path, size, checksum = services.save_upload(file_storage, username, rel_dir)
    except services.InvalidPathError as e:
        return UploadResult("error", name, message=str(e))
    except OSError as e:
        return UploadResult("error", name, message=f"저장 실패: {e}")

    abs_path = services.absolute_path(storage_path)
    stored_name = os.path.basename(storage_path)
    mime_type = services.guess_mime(stored_name, file_storage.mimetype)

    # 사진에 박혀 있는 촬영 위치를 지운다. 픽셀이 바뀌므로 크기/체크섬을 다시 잰다.
    if strip_metadata and images.strip_metadata_in_place(abs_path, mime_type):
        size, checksum = services.checksum_and_size(abs_path)

    if skip_duplicates:
        existing = _find_duplicate(owner_id, checksum, storage_path)
        if existing:
            services.remove_file_quietly(abs_path)
            return UploadResult("duplicate", stored_name, file=existing)

    file = File(
        owner_id=owner_id,
        storage_path=storage_path,
        mime_type=mime_type,
        size=size,
        checksum=checksum,
    )
    db.session.add(file)
    try:
        # 썸네일 경로에 File.id 가 필요해서 여기서 한 번 flush 한다.
        db.session.flush()
    except SQLAlchemyError:
        # 같은 storage_path 를 가진 행이 이미 있는 경우 등. 방금 쓴 파일을 되돌리고 이 건만 실패 처리한다.
        db.session.rollback()
        services.remove_file_quietly(abs_path)
        return UploadResult("error", stored_name, message="이미 등록된 경로입니다.")

    images.generate_thumbnail(file.id, abs_path, mime_type)
    return UploadResult("stored", stored_name, file=file)


def summarize(results: list[UploadResult]) -> dict:
    """여러 건의 결과를 화면에 뿌리기 좋은 형태로 접는다."""
    stored = [r for r in results if r.status == "stored"]
    duplicates = [r for r in results if r.status == "duplicate"]
    failed = [r for r in results if r.status in ("error", "skipped")]
    return {
        "stored": len(stored),
        "duplicates": len(duplicates),
        "failed": [{"name": r.name, "message": r.message or "업로드 실패"} for r in failed],
    }


def flash_summary(summary: dict, flash) -> None:
    """summarize() 결과를 사용자에게 보여줄 flash 메시지로 바꾼다."""
    parts = []
    if summary["stored"]:
        parts.append(f"{summary['stored']}개의 파일을 업로드했습니다.")
    if summary["duplicates"]:
        parts.append(f"같은 파일 {summary['duplicates']}개는 이미 있어서 건너뛰었어요.")
    if parts:
        flash(" ".join(parts), "success")
    if summary["failed"]:
        names = ", ".join(f["name"] for f in summary["failed"][:3])
        more = f" 외 {len(summary['failed']) - 3}개" if len(summary["failed"]) > 3 else ""
        flash(f"{names}{more} 업로드에 실패했습니다.", "error")
    if not parts and not summary["failed"]:
        flash("업로드할 파일을 선택해주세요.", "error")
