"""개인 드라이브 라우트.

핵심: 이 블루프린트의 URL 은 실제 저장 경로와 그대로 대응한다.
    storage/<username>/Photos/vacation.jpg  <->  /drive/Photos/vacation.jpg

폴더 생성/업로드/이름변경/삭제 같은 "동작"은 실제 파일/폴더 이름과 충돌하지 않도록
전부 "_"로 시작하는 예약 경로(/drive/_upload 등)를 쓴다. 그래서 사용자는 "_"로 시작하는
파일/폴더 이름을 만들 수 없다 (services.is_reserved_name).
"""

import os
import tempfile
from datetime import datetime, timedelta

from flask import (
    Blueprint,
    abort,
    after_this_request,
    flash,
    jsonify,
    redirect,
    render_template,
    request,
    send_file,
    url_for,
)
from flask_login import current_user, login_required
from sqlalchemy.exc import SQLAlchemyError

from app.chat import services as chat_services
from app.communities.models import Community, CommunityBadge
from app.drive import images, services, uploads
from app.drive.models import File, FilePermission, ShareLink
from app.extensions import db
from app.posts.models import PostFile
from app.social import services as social_services
from app.users.models import User

drive_bp = Blueprint("drive", __name__)
# 로그인 없이도 토큰만 있으면 열 수 있는 공유 링크 전용 블루프린트 (app/__init__.py 에서 "/s" 로 등록).
share_bp = Blueprint("share", __name__)


def _wants_json() -> bool:
    """fetch/XHR 로 들어온 요청인지. 업로더는 리다이렉트 대신 JSON 결과를 기대한다."""
    return bool(request.headers.get("X-Requested-With"))


def _like_prefix(prefix: str) -> str:
    """LIKE 패턴으로 쓸 수 있게 이스케이프한 접두사.

    LIKE 에서 "%" 와 "_" 는 와일드카드다. 폴더 이름에 "_" 는 아주 흔해서 그냥 넣으면
    'bob/my_docs/%' 가 'bob/myXdocs/a.txt' 까지 잡는다. 그 상태로 폴더를 지우면
    이름만 비슷한 다른 폴더의 File 행이 같이 지워지고(디스크에는 파일이 남는다),
    폴더를 옮기면 그 행들의 storage_path 가 존재하지도 않는 경로로 덮어써진다.
    """
    escaped = prefix.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
    return escaped + "%"


def _user_relative(storage_path: str) -> str:
    """storage 루트 기준 경로("<username>/a/b")를 사용자 루트 기준("a/b")으로 바꾼다."""
    parts = storage_path.split("/", 1)
    return parts[1] if len(parts) > 1 else ""


def _owner_folder_links(owner_id):
    """이 사용자의 폴더 공유 링크 전부. 개수가 적어서 파이썬에서 걸러도 충분하다."""
    return ShareLink.query.filter(
        ShareLink.owner_id == owner_id,
        ShareLink.folder_path.isnot(None),
    ).all()


def _rewrite_share_links(owner_id, old_rel, new_rel):
    """폴더가 옮겨졌을 때 그 폴더(및 하위)를 가리키던 공유 링크도 따라 옮긴다.

    이걸 안 하면 이미 나눠준 링크가 404 가 되고, 사용자가 나중에 같은 이름으로 폴더를
    다시 만들면 그 링크가 아무 예고 없이 새 폴더를 가리킨다. editor 링크였다면
    모르는 사람이 그 폴더에 파일을 올리거나 지울 수 있게 된다.
    """
    for link in _owner_folder_links(owner_id):
        path = link.folder_path or ""
        if path == old_rel:
            link.folder_path = new_rel
        elif old_rel and path.startswith(old_rel + "/"):
            link.folder_path = new_rel + path[len(old_rel):]


def _drop_share_links_under(owner_id, rel_path):
    """폴더가 삭제되면 그 폴더(및 하위)를 가리키던 공유 링크도 같이 없앤다."""
    for link in _owner_folder_links(owner_id):
        path = link.folder_path or ""
        if path == rel_path or path.startswith(rel_path + "/"):
            db.session.delete(link)


def _file_reference_blockers(file_ids):
    """이 파일들을 아직 쓰고 있는 곳이 있으면 그 이름을 돌려준다.

    바이트를 실제로 지우는 폴더 삭제는, 게시물뿐 아니라 프로필 사진/영상, 커뮤니티
    아이콘·배너, 배지 아이콘, 공유 링크에서도 참조될 수 있다. SQLite 는 기본적으로
    외래키를 강제하지 않아서 그냥 지우면 조용히 끊긴 참조만 남고 아바타가 전부 깨진다.
    """
    if not file_ids:
        return []

    checks = [
        ("게시물", PostFile.query.filter(PostFile.file_id.in_(file_ids))),
        ("프로필 사진", User.query.filter(User.avatar_file_id.in_(file_ids))),
        ("프로필 영상", User.query.filter(User.profile_video_file_id.in_(file_ids))),
        ("커뮤니티 아이콘", Community.query.filter(Community.icon_file_id.in_(file_ids))),
        ("커뮤니티 배너", Community.query.filter(Community.banner_file_id.in_(file_ids))),
        ("배지 아이콘", CommunityBadge.query.filter(CommunityBadge.icon_file_id.in_(file_ids))),
        ("공유 링크", ShareLink.query.filter(ShareLink.file_id.in_(file_ids))),
    ]
    return [label for label, query in checks if db.session.query(query.exists()).scalar()]


def _serve_path(abs_path, download_name, as_attachment=False):
    """파일을 내보낸다. 바이트가 사라진 경우 send_file 은 500 을 내므로 404 로 바꾼다."""
    if not os.path.isfile(abs_path):
        abort(404)
    return send_file(abs_path, download_name=download_name, as_attachment=as_attachment)


def _send_zip(rel_paths, username, download_name):
    """선택한 파일/폴더를 임시 ZIP 으로 묶어 내보내고, 응답이 끝나면 임시 파일을 지운다."""
    fd, tmp_path = tempfile.mkstemp(prefix="ollim-zip-", suffix=".zip")
    os.close(fd)

    @after_this_request
    def _cleanup(response):
        services.remove_file_quietly(tmp_path)
        return response

    try:
        added = services.build_zip(tmp_path, username, rel_paths)
    except OSError as e:
        flash(f"압축에 실패했습니다: {e}", "error")
        return None

    if not added:
        flash("내려받을 파일이 없습니다.", "error")
        return None

    return send_file(tmp_path, mimetype="application/zip", as_attachment=True, download_name=download_name)


def _zip_name(rel_path, fallback):
    base = os.path.basename(rel_path.rstrip("/")) if rel_path else ""
    return f"{base or fallback}.zip"


def _breadcrumbs(rel_path):
    parts = [p for p in rel_path.split("/") if p] if rel_path else []
    crumbs, built = [], ""
    for p in parts:
        built = f"{built}/{p}" if built else p
        crumbs.append({"name": p, "path": built})
    return crumbs


@drive_bp.route("/", defaults={"rel_path": ""})
@drive_bp.route("/<path:rel_path>")
@login_required
def index(rel_path):
    try:
        abs_path = services.user_abs_path(current_user.username, rel_path)
    except services.InvalidPathError:
        abort(404)

    # 실제 파일이면: 폴더 목록이 아니라 바이트 자체를 서빙한다 (/drive/test.png 가 바로 그림이 되도록).
    if os.path.isfile(abs_path):
        storage_path = services.relative_to_storage_root(abs_path)
        file = File.query.filter_by(
            owner_id=current_user.id, storage_path=storage_path, is_deleted=False
        ).first_or_404()
        as_attachment = request.args.get("download") == "1"
        return _serve_path(abs_path, file.original_name, as_attachment)

    # 폴더면: 목록 화면.
    try:
        subfolder_names, file_abs_paths = services.list_dir(current_user.username, rel_path)
    except services.InvalidPathError:
        abort(404)

    rel_paths = [services.relative_to_storage_root(p) for p in file_abs_paths]
    files_by_path = {
        f.storage_path: f
        for f in File.query.filter(
            File.owner_id == current_user.id,
            File.storage_path.in_(rel_paths),
            File.is_deleted.is_(False),
        ).all()
    }
    files = [files_by_path[p] for p in rel_paths if p in files_by_path]
    files.sort(key=lambda f: f.created_at, reverse=True)

    return render_template(
        "drive/index.html",
        current_path=rel_path,
        breadcrumbs=_breadcrumbs(rel_path),
        subfolders=subfolder_names,
        files=files,
        all_folder_paths=services.list_all_folder_paths(current_user.username),
    )


@drive_bp.route("/_new-folder", methods=["POST"])
@login_required
def create_folder():
    parent_path = request.form.get("path", "")
    name = request.form.get("name", "").strip()

    if not name:
        flash("폴더 이름을 입력해주세요.", "error")
    else:
        try:
            services.create_folder(current_user.username, parent_path, name)
            flash(f"'{name}' 폴더를 만들었습니다.", "success")
        except services.InvalidPathError as e:
            flash(str(e), "error")

    return redirect(url_for("drive.index", rel_path=parent_path) if parent_path else url_for("drive.index"))


@drive_bp.route("/_upload", methods=["POST"])
@login_required
def upload():
    """파일 업로드.

    화면에서는 파일 하나당 이 엔드포인트를 한 번씩 부른다(app/static/js/drive-upload.js).
    그래야 진행률을 장 단위로 셀 수 있고, MAX_CONTENT_LENGTH 가 "고른 파일 전체 합계"가
    아니라 "파일 한 개"에만 걸려서 장수 제한이 사라진다.

    다만 자바스크립트가 꺼져 있거나 예전 폼으로 들어오는 경우도 있어서 여러 개를 한 번에
    받는 것도 그대로 지원한다. XHR 이면 JSON, 아니면 기존처럼 flash + redirect.
    """
    # 폴더째 올릴 때는 파일마다 "지금 보고 있는 폴더 + 그 폴더 안에서의 상대 경로"가 온다.
    # 이 값은 사용자 컴퓨터의 폴더 이름에서 그대로 만들어지므로, 실제로 만들어도 되는
    # 이름인지 조각마다 교정한다. (경로 탈출은 그 뒤 user_abs_path 가 한 번 더 막는다)
    rel_dir = services.safe_folder_path(request.form.get("path", ""))
    strip_metadata = request.form.get("strip_metadata", "1") != "0"
    skip_duplicates = request.form.get("skip_duplicates", "1") != "0"

    # 경로가 사용자 루트를 벗어나면 저장 자체를 시도하지 않는다.
    # (예전에는 save_upload 안쪽에서 InvalidPathError 가 터져 500 이 나고, 그 전까지 쓴
    #  파일들은 행 없이 디스크에 남았다.)
    try:
        services.user_abs_path(current_user.username, rel_dir)
    except services.InvalidPathError:
        if _wants_json():
            return jsonify(ok=False, error="올바르지 않은 경로입니다."), 400
        flash("올바르지 않은 경로입니다.", "error")
        return redirect(url_for("drive.index"))

    results = [
        uploads.store_upload(
            f,
            current_user.id,
            current_user.username,
            rel_dir,
            strip_metadata=strip_metadata,
            skip_duplicates=skip_duplicates,
        )
        for f in request.files.getlist("files")
    ]
    summary = uploads.summarize(results)

    if summary["stored"]:
        from app.achievements.services import check_and_award

        check_and_award(current_user)
    db.session.commit()

    if _wants_json():
        return jsonify(ok=True, **summary)

    uploads.flash_summary(summary, flash)
    return redirect(url_for("drive.index", rel_path=rel_dir) if rel_dir else url_for("drive.index"))


@drive_bp.route("/_download-zip", methods=["POST"])
@login_required
def download_zip():
    """선택한 파일/폴더(또는 현재 폴더 전체)를 ZIP 하나로 묶어서 내려준다."""
    rel_paths = [p.strip() for p in request.form.getlist("paths") if p.strip()]
    current_path = request.form.get("path", "")

    # 아무것도 고르지 않았으면 지금 보고 있는 폴더를 통째로 받는 것으로 해석한다.
    if not rel_paths:
        rel_paths = [current_path]
        name = _zip_name(current_path, "내 드라이브")
    elif len(rel_paths) == 1:
        name = _zip_name(rel_paths[0], "드라이브")
    else:
        name = _zip_name(current_path, "드라이브")

    response = _send_zip(rel_paths, current_user.username, name)
    if response is None:
        return redirect(url_for("drive.index", rel_path=current_path) if current_path else url_for("drive.index"))
    return response


@drive_bp.route("/_move", methods=["POST"])
@login_required
def move():
    """선택한 파일/폴더 여러 개를 한 번에 다른 폴더로 옮긴다.

    실제 이동은 services.move_into 가 디스크에서만 처리하고, 옮겨진 폴더 안에
    파일이 있었다면 그 File.storage_path 들을 새 경로로 다시 써준다 (DB 는 경로 캐시일 뿐).
    """
    dest = request.form.get("dest", "").strip()
    rel_paths = [p.strip() for p in request.form.getlist("paths") if p.strip()]

    if not rel_paths:
        flash("옮길 파일/폴더를 선택해주세요.", "error")
        return redirect(url_for("drive.index"))

    try:
        dest_abs = services.user_abs_path(current_user.username, dest)
    except services.InvalidPathError:
        flash("대상 폴더가 올바르지 않습니다.", "error")
        return redirect(url_for("drive.index"))
    if not os.path.isdir(dest_abs):
        flash("대상 폴더가 존재하지 않습니다.", "error")
        return redirect(url_for("drive.index"))

    moved, failed = 0, 0
    for rel_path in rel_paths:
        try:
            src_abs = services.user_abs_path(current_user.username, rel_path)
        except services.InvalidPathError:
            failed += 1
            continue

        if os.path.isdir(src_abs):
            old_prefix = services.relative_to_storage_root(src_abs)
            try:
                new_prefix = services.move_into(current_user.username, rel_path, dest)
            except services.InvalidPathError:
                failed += 1
                continue
            affected = File.query.filter(
                File.owner_id == current_user.id,
                File.storage_path.like(_like_prefix(f"{old_prefix}/"), escape="\\"),
            ).all()
            for f in affected:
                f.storage_path = new_prefix + f.storage_path[len(old_prefix):]
            _rewrite_share_links(current_user.id, rel_path, _user_relative(new_prefix))
            moved += 1

        elif os.path.isfile(src_abs):
            old_storage_path = services.relative_to_storage_root(src_abs)
            try:
                new_storage_path = services.move_into(current_user.username, rel_path, dest)
            except services.InvalidPathError:
                failed += 1
                continue
            file_row = File.query.filter_by(owner_id=current_user.id, storage_path=old_storage_path).first()
            if file_row:
                file_row.storage_path = new_storage_path
            moved += 1
        else:
            failed += 1

    try:
        db.session.commit()
    except SQLAlchemyError:
        # 디스크 이동은 이미 끝났는데 경로 갱신만 실패한 상태다. 여기서 500 을 내면
        # 세션이 망가진 채로 다음 요청까지 연쇄로 깨진다. 되돌리고 사용자에게 알린다.
        db.session.rollback()
        flash("파일은 옮겼지만 목록 갱신에 실패했습니다. 새로고침 후 확인해주세요.", "error")
        return redirect(url_for("drive.index", rel_path=dest) if dest else url_for("drive.index"))

    if moved:
        flash(f"{moved}개 항목을 옮겼습니다.", "success")
    if failed:
        flash(f"{failed}개 항목은 옮길 수 없었습니다.", "error")

    return redirect(url_for("drive.index", rel_path=dest) if dest else url_for("drive.index"))


@drive_bp.route("/_delete-folder", methods=["POST"])
@login_required
def delete_folder():
    rel_path = request.form.get("path", "").strip()
    if not rel_path:
        flash("루트 폴더는 삭제할 수 없습니다.", "error")
        return redirect(url_for("drive.index"))

    parent = os.path.dirname(rel_path)
    back = url_for("drive.index", rel_path=parent) if parent else url_for("drive.index")

    # 경로 검증을 먼저 한다. 예전에는 delete_folder_dir 안쪽에서 InvalidPathError 가 터졌는데
    # 아래 except 는 OSError 만 잡아서 path=".." 같은 요청이 그대로 500 이 됐다.
    try:
        services.user_abs_path(current_user.username, rel_path)
    except services.InvalidPathError:
        flash("올바르지 않은 경로입니다.", "error")
        return redirect(url_for("drive.index"))

    prefix = f"{current_user.username}/{rel_path}/"
    file_ids_in_folder = [
        f.id
        for f in File.query.filter(
            File.owner_id == current_user.id,
            File.storage_path.like(_like_prefix(prefix), escape="\\"),
        ).all()
    ]

    # 폴더 삭제는 바이트를 실제로 지우기 때문에, 어딘가에서 아직 쓰고 있으면 막아야 한다.
    # 게시물만 확인하던 예전 코드로는 프로필 사진이 든 폴더를 지우면 사이트 전체의 아바타가 깨졌다.
    blockers = _file_reference_blockers(file_ids_in_folder)
    if blockers:
        flash(f"이 폴더 안에 {', '.join(blockers)}에서 사용 중인 파일이 있어 삭제할 수 없습니다.", "error")
        return redirect(back)

    try:
        services.delete_folder_dir(current_user.username, rel_path)
    except OSError as e:
        flash(f"폴더 삭제에 실패했습니다: {e}", "error")
        return redirect(back)

    if file_ids_in_folder:
        FilePermission.query.filter(FilePermission.file_id.in_(file_ids_in_folder)).delete(
            synchronize_session=False
        )
        File.query.filter(File.id.in_(file_ids_in_folder)).delete(synchronize_session=False)
        for file_id in file_ids_in_folder:
            images.delete_thumbnail(file_id)
            images.delete_poster(file_id)

    _drop_share_links_under(current_user.id, rel_path)
    db.session.commit()
    flash("폴더를 삭제했습니다.", "success")
    return redirect(back)


# --- 파일 단위 동작 (id 기반 — 내부적으로 사용, 예: 게시물 작성 화면의 파일 선택 미리보기) ---


@drive_bp.route("/_file/<int:file_id>/download")
@login_required
def download(file_id):
    file = File.query.filter_by(id=file_id, owner_id=current_user.id, is_deleted=False).first_or_404()
    return _serve_path(services.absolute_path(file.storage_path), file.original_name, as_attachment=True)


@drive_bp.route("/_file/<int:file_id>/view")
@login_required
def view_file(file_id):
    # Drive 화면 전용 미리보기라 소유자만 접근 가능.
    # 게시물에 첨부된 파일은 posts.serve_file 이 별도로 서빙한다 (다른 사용자도 볼 수 있어야 해서).
    file = File.query.filter_by(id=file_id, owner_id=current_user.id, is_deleted=False).first_or_404()
    return _serve_path(services.absolute_path(file.storage_path), file.original_name)


@drive_bp.route("/_file/<int:file_id>/thumb")
@login_required
def thumb(file_id):
    """목록에 까는 축소 이미지.

    사진이 든 폴더를 열면 원본이 한꺼번에 다 내려온다. 장당 5MB 짜리 40장이면 200MB 라
    모바일에서는 사실상 열리지 않는다. 그래서 목록은 이 축소본만 쓴다.

    업로드할 때 미리 만들어 두지만, 캐시가 지워졌거나 예전에 올린 파일이면 여기서 만든다.
    만들 수 없는 형식(HEIC 등)이면 원본으로 넘긴다 — 느릴 뿐 화면은 깨지지 않는다.
    """
    file = File.query.filter_by(id=file_id, owner_id=current_user.id, is_deleted=False).first_or_404()
    src = services.absolute_path(file.storage_path)
    cached = images.ensure_thumbnail(file.id, src, file.mime_type)
    if not cached:
        return _serve_path(src, file.original_name)
    # 드라이브에는 파일 내용을 고치는 기능이 없어서 썸네일은 사실상 불변이다. 길게 캐시해도 안전하다.
    return send_file(cached, mimetype="image/webp", max_age=604800)


@drive_bp.route("/_file/<int:file_id>/poster", methods=["GET", "POST"])
@login_required
def poster(file_id):
    """드라이브 목록에 까는 영상 미리보기 한 장.

    영상은 서버에서 프레임을 뽑을 수 없어서(ffmpeg 의존을 만들지 않는다) 브라우저가
    <canvas> 로 뽑아 여기에 올려둔다. 자세한 배경은 app/drive/images.py 아래쪽 참고.
    드라이브 화면은 본래 소유자 전용이라 GET/POST 모두 소유자만 접근한다.
    """
    file = File.query.filter_by(id=file_id, owner_id=current_user.id, is_deleted=False).first_or_404()
    if not file.is_video:
        abort(404)

    if request.method == "POST":
        upload = request.files.get("poster")
        if not upload:
            return jsonify(ok=False, error="이미지가 없습니다."), 400
        if images.save_poster(file.id, upload.read()):
            return jsonify(ok=True)
        return jsonify(ok=False, error="미리보기를 저장하지 못했습니다."), 400

    cached = images.poster_path(file.id)
    if not os.path.isfile(cached):
        abort(404)
    return send_file(cached, mimetype="image/webp", max_age=604800)


@drive_bp.route("/_file/<int:file_id>/rename", methods=["POST"])
@login_required
def rename_file(file_id):
    # is_deleted 를 안 걸면, 목록에서 사라졌지만 게시물에는 아직 붙어 있는 파일의 이름을
    # 직접 요청으로 바꿔서 그 게시물의 이미지를 깨뜨릴 수 있다.
    file = File.query.filter_by(id=file_id, owner_id=current_user.id, is_deleted=False).first_or_404()
    new_name = request.form.get("name", "").strip()
    folder_path = file.folder_path
    if new_name:
        try:
            file.storage_path = services.rename_path(file.storage_path, new_name)
            db.session.commit()
            flash("이름을 변경했습니다.", "success")
        except services.InvalidPathError as e:
            flash(str(e), "error")
    return redirect(url_for("drive.index", rel_path=folder_path) if folder_path else url_for("drive.index"))


@drive_bp.route("/_file/<int:file_id>/delete", methods=["POST"])
@login_required
def delete_file(file_id):
    file = File.query.filter_by(id=file_id, owner_id=current_user.id, is_deleted=False).first_or_404()
    folder_path = file.folder_path

    blockers = _file_reference_blockers([file.id])
    if blockers:
        # 게시물이나 프로필에서 아직 쓰고 있으면 바이트를 지울 수 없다. 드라이브에서만 감춘다.
        file.is_deleted = True
        file.deleted_at = datetime.utcnow()
        message = f"드라이브에서 숨겼습니다. ({', '.join(blockers)}에서 사용 중이라 파일 자체는 남습니다)"
    else:
        # 아무도 안 쓰는 파일까지 숨기기만 하면 바이트는 영영 남고, 같은 이름으로 다시 올릴 때
        # "name (1).ext" 가 되며, 다른 파일을 그 이름으로 바꾸는 것도 "이미 사용 중"으로 막힌다.
        # 화면에서 사라진 파일이 이름만 계속 붙잡고 있는 셈이라 실제로 지운다.
        services.remove_file_quietly(services.absolute_path(file.storage_path))
        images.delete_thumbnail(file.id)
        images.delete_poster(file.id)
        FilePermission.query.filter_by(file_id=file.id).delete(synchronize_session=False)
        db.session.delete(file)
        message = "파일을 삭제했습니다."

    db.session.commit()

    if _wants_json():
        return jsonify(ok=True, message=message)

    flash(message, "success")
    return redirect(url_for("drive.index", rel_path=folder_path) if folder_path else url_for("drive.index"))


# --- 공유 링크 관리 (공동 업로드/편집 링크 포함) ---


@drive_bp.route("/_shares")
@login_required
def shares():
    links = ShareLink.query.filter_by(owner_id=current_user.id).order_by(ShareLink.created_at.desc()).all()

    # 드라이브 목록에서 폴더/파일 하나를 선택하고 "공유" 를 눌렀을 때 그 항목을 그대로 미리 채워준다.
    # 체크박스로 여러 개를 선택한 경우가 있으면 그걸 우선한다 (예: 특정 폴더 안에서 파일 하나만
    # 체크하고 "공유 링크"를 눌렀을 때, 지금 보고 있는 폴더 자체가 아니라 체크한 파일이 대상이어야 함).
    selected_paths = request.args.getlist("paths")
    prefill_path = (selected_paths[0] if selected_paths else "") or request.args.get("path", "")
    prefill_type = "folder"
    prefill_file = None
    if prefill_path:
        try:
            abs_target = services.user_abs_path(current_user.username, prefill_path)
        except services.InvalidPathError:
            abs_target = None
        if abs_target and os.path.isfile(abs_target):
            prefill_type = "file"
            storage_path = services.relative_to_storage_root(abs_target)
            prefill_file = File.query.filter_by(
                owner_id=current_user.id, storage_path=storage_path, is_deleted=False
            ).first()
        elif not (abs_target and os.path.isdir(abs_target)):
            prefill_path = ""

    return render_template(
        "drive/shares.html",
        links=links,
        all_folder_paths=[""] + services.list_all_folder_paths(current_user.username),
        prefill_path=prefill_path if prefill_type == "folder" else "",
        prefill_type=prefill_type,
        prefill_file=prefill_file,
        following=social_services.following_users(current_user.id),
    )


@drive_bp.route("/_share/create", methods=["POST"])
@login_required
def create_share():
    target_type = request.form.get("target_type", "folder")  # folder / file
    permission = request.form.get("permission", "viewer")
    if permission not in ("viewer", "editor"):
        permission = "viewer"

    expires_days = request.form.get("expires_days", type=int)
    expires_at = datetime.utcnow() + timedelta(days=expires_days) if expires_days else None

    link = ShareLink(owner_id=current_user.id, token=services.generate_share_token(), permission=permission, expires_at=expires_at)

    if target_type == "file":
        file_id = request.form.get("file_id", type=int)
        file = File.query.filter_by(id=file_id, owner_id=current_user.id, is_deleted=False).first()
        if not file:
            flash("공유할 파일을 찾을 수 없어요.", "error")
            return redirect(url_for("drive.shares"))
        link.file_id = file.id
    else:
        # 양끝 슬래시를 안 다듬으면 "Photos/" 가 그대로 저장된다. _safe_join 이 슬래시를 떼기 때문에
        # 목록 화면은 멀쩡히 뜨는데, serve_shared_file 의 접두사 비교("Photos/" vs "Photos")가
        # 전부 어긋나서 정작 링크 안의 파일은 하나도 못 받는 상태가 된다.
        folder_path = request.form.get("folder_path", "").strip().strip("/")
        try:
            abs_dir = services.user_abs_path(current_user.username, folder_path)
        except services.InvalidPathError:
            flash("올바르지 않은 폴더입니다.", "error")
            return redirect(url_for("drive.shares"))
        if not os.path.isdir(abs_dir):
            flash("존재하지 않는 폴더입니다.", "error")
            return redirect(url_for("drive.shares"))
        link.folder_path = folder_path

    db.session.add(link)
    db.session.commit()

    # 팔로우 중인 사람들에게는 만든 링크를 바로 DM 으로 보낼 수 있다 (선택 사항).
    notify_usernames = request.form.getlist("notify_usernames")
    sent = 0
    if notify_usernames:
        share_url = url_for("share.view", token=link.token, _external=True)
        label = (
            (link.file.original_name if link.file else "파일")
            if not link.is_folder_link
            else (link.folder_path or "내 드라이브")
        )
        for uname in notify_usernames:
            target = User.query.filter_by(username=uname).first()
            if not target or not social_services.is_following(current_user.id, target.id):
                continue
            conv = chat_services.get_or_create_dm(current_user, target)
            if conv:
                chat_services.send_message(conv, current_user, f"공유 링크를 보냈어요: {label}\n{share_url}")
                sent += 1

    if sent:
        flash(f"공유 링크를 만들고 {sent}명에게 보냈어요.", "success")
    else:
        flash("공유 링크를 만들었습니다.", "success")
    return redirect(url_for("drive.shares"))


@drive_bp.route("/_share/<int:link_id>/delete", methods=["POST"])
@login_required
def delete_share(link_id):
    link = ShareLink.query.filter_by(id=link_id, owner_id=current_user.id).first_or_404()
    db.session.delete(link)
    db.session.commit()
    flash("공유 링크를 삭제했습니다.", "success")
    return redirect(url_for("drive.shares"))


# --- 공유 링크로 들어온 방문자용 (로그인 불필요) ---


def _load_active_link(token):
    link = ShareLink.query.filter_by(token=token).first()
    if not link or link.is_expired:
        abort(404)
    return link


@share_bp.route("/<token>")
def view(token):
    link = _load_active_link(token)

    if not link.is_folder_link:
        file = File.query.filter_by(id=link.file_id, is_deleted=False).first_or_404()
        return render_template("drive/share_file.html", link=link, file=file)

    try:
        subfolder_names, file_abs_paths = services.list_dir(link.owner.username, link.folder_path or "")
    except services.InvalidPathError:
        abort(404)

    rel_paths = [services.relative_to_storage_root(p) for p in file_abs_paths]
    files_by_path = {
        f.storage_path: f
        for f in File.query.filter(
            File.owner_id == link.owner_id,
            File.storage_path.in_(rel_paths),
            File.is_deleted.is_(False),
        ).all()
    }
    files = [files_by_path[p] for p in rel_paths if p in files_by_path]

    return render_template(
        "drive/share_folder.html",
        link=link,
        subfolders=subfolder_names,
        files=files,
    )


@share_bp.route("/<token>/file/<int:file_id>")
def serve_shared_file(token, file_id):
    link = _load_active_link(token)
    if link.is_folder_link:
        file = File.query.filter_by(id=file_id, owner_id=link.owner_id, is_deleted=False).first_or_404()
        if file.folder_path != (link.folder_path or "") and not file.folder_path.startswith(
            (link.folder_path or "") + "/"
        ):
            abort(404)
    else:
        file = File.query.filter_by(id=link.file_id, is_deleted=False).first_or_404()
    as_attachment = request.args.get("download") == "1"
    return _serve_path(services.absolute_path(file.storage_path), file.original_name, as_attachment)


@share_bp.route("/<token>/download-zip", methods=["POST"])
def download_shared_zip(token):
    """폴더 공유 링크를 받은 사람이 그 폴더를 통째로 내려받는다."""
    link = _load_active_link(token)
    if not link.is_folder_link:
        abort(404)

    folder = link.folder_path or ""
    response = _send_zip([folder], link.owner.username, _zip_name(folder, "공유폴더"))
    if response is None:
        return redirect(url_for("share.view", token=token))
    return response


@share_bp.route("/<token>/upload", methods=["POST"])
def upload_shared(token):
    link = _load_active_link(token)
    if not link.is_folder_link or link.permission != "editor":
        abort(403)

    # 공유 링크로도 폴더를 통째로 올릴 수 있다. 다만 목적지는 언제나 링크가 가리키는 폴더 아래여야
    # 하므로, 요청이 준 하위 경로는 교정한 뒤 링크 폴더에 이어 붙인다.
    subdir = services.safe_folder_path(request.form.get("path", ""))
    base = link.folder_path or ""
    rel_dir = f"{base}/{subdir}" if base and subdir else (subdir or base)

    results = [
        uploads.store_upload(f, link.owner_id, link.owner.username, rel_dir)
        for f in request.files.getlist("files")
    ]
    summary = uploads.summarize(results)
    db.session.commit()

    if _wants_json():
        return jsonify(ok=True, **summary)

    uploads.flash_summary(summary, flash)
    return redirect(url_for("share.view", token=token))


@share_bp.route("/<token>/delete/<int:file_id>", methods=["POST"])
def delete_shared_file(token, file_id):
    link = _load_active_link(token)
    if not link.is_folder_link or link.permission != "editor":
        abort(403)

    file = File.query.filter_by(id=file_id, owner_id=link.owner_id, is_deleted=False).first_or_404()
    file.is_deleted = True
    file.deleted_at = datetime.utcnow()
    db.session.commit()
    flash("파일을 삭제했습니다.", "success")
    return redirect(url_for("share.view", token=token))
