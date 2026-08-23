"""개인 드라이브 라우트.

핵심: 이 블루프린트의 URL 은 실제 저장 경로와 그대로 대응한다.
    storage/<username>/Photos/vacation.jpg  <->  /drive/Photos/vacation.jpg

폴더 생성/업로드/이름변경/삭제 같은 "동작"은 실제 파일/폴더 이름과 충돌하지 않도록
전부 "_"로 시작하는 예약 경로(/drive/_upload 등)를 쓴다. 그래서 사용자는 "_"로 시작하는
파일/폴더 이름을 만들 수 없다 (services.is_reserved_name).
"""

import os
from datetime import datetime

from flask import Blueprint, abort, flash, redirect, render_template, request, send_file, url_for
from flask_login import current_user, login_required

from app.drive import services
from app.drive.models import File
from app.extensions import db
from app.posts.models import PostFile

drive_bp = Blueprint("drive", __name__)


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
        return send_file(abs_path, download_name=file.original_name, as_attachment=as_attachment)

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
    rel_dir = request.form.get("path", "")
    uploaded_files = request.files.getlist("files")

    count = 0
    for f in uploaded_files:
        if not f or not f.filename:
            continue
        storage_path, size, checksum = services.save_upload(f, current_user.username, rel_dir)
        mime_type = f.mimetype or services.guess_mime(f.filename)
        db.session.add(
            File(
                owner_id=current_user.id,
                storage_path=storage_path,
                mime_type=mime_type,
                size=size,
                checksum=checksum,
            )
        )
        count += 1

    db.session.commit()
    if count:
        flash(f"{count}개의 파일을 업로드했습니다.", "success")
    else:
        flash("업로드할 파일을 선택해주세요.", "error")

    return redirect(url_for("drive.index", rel_path=rel_dir) if rel_dir else url_for("drive.index"))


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
                File.storage_path.like(f"{old_prefix}/%"),
            ).all()
            for f in affected:
                f.storage_path = new_prefix + f.storage_path[len(old_prefix):]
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

    db.session.commit()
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

    prefix = f"{current_user.username}/{rel_path}/"
    file_ids_in_folder = [
        f.id
        for f in File.query.filter(
            File.owner_id == current_user.id,
            File.storage_path.like(f"{prefix}%"),
        ).all()
    ]

    if file_ids_in_folder:
        used_in_post = db.session.query(PostFile.id).filter(PostFile.file_id.in_(file_ids_in_folder)).first()
        if used_in_post:
            flash("이 폴더 안에 게시물에서 사용 중인 파일이 있어 삭제할 수 없습니다. 게시물을 먼저 정리해주세요.", "error")
            parent = os.path.dirname(rel_path)
            return redirect(url_for("drive.index", rel_path=parent) if parent else url_for("drive.index"))

    try:
        services.delete_folder_dir(current_user.username, rel_path)
        if file_ids_in_folder:
            File.query.filter(File.id.in_(file_ids_in_folder)).delete(synchronize_session=False)
        db.session.commit()
        flash("폴더를 삭제했습니다.", "success")
    except OSError as e:
        flash(f"폴더 삭제에 실패했습니다: {e}", "error")

    parent = os.path.dirname(rel_path)
    return redirect(url_for("drive.index", rel_path=parent) if parent else url_for("drive.index"))


# --- 파일 단위 동작 (id 기반 — 내부적으로 사용, 예: 게시물 작성 화면의 파일 선택 미리보기) ---


@drive_bp.route("/_file/<int:file_id>/download")
@login_required
def download(file_id):
    file = File.query.filter_by(id=file_id, owner_id=current_user.id, is_deleted=False).first_or_404()
    return send_file(services.absolute_path(file.storage_path), download_name=file.original_name, as_attachment=True)


@drive_bp.route("/_file/<int:file_id>/view")
@login_required
def view_file(file_id):
    # Drive 화면 전용 미리보기라 소유자만 접근 가능.
    # 게시물에 첨부된 파일은 posts.serve_file 이 별도로 서빙한다 (다른 사용자도 볼 수 있어야 해서).
    file = File.query.filter_by(id=file_id, owner_id=current_user.id, is_deleted=False).first_or_404()
    return send_file(services.absolute_path(file.storage_path), download_name=file.original_name, as_attachment=False)


@drive_bp.route("/_file/<int:file_id>/rename", methods=["POST"])
@login_required
def rename_file(file_id):
    file = File.query.filter_by(id=file_id, owner_id=current_user.id).first_or_404()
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
    file = File.query.filter_by(id=file_id, owner_id=current_user.id).first_or_404()
    file.is_deleted = True
    file.deleted_at = datetime.utcnow()
    folder_path = file.folder_path
    db.session.commit()
    flash("파일을 삭제했습니다. (게시물에 사용 중이라면 게시물에는 계속 표시됩니다)", "success")
    return redirect(url_for("drive.index", rel_path=folder_path) if folder_path else url_for("drive.index"))
