"""물리적 파일/폴더 저장 헬퍼.

저장 경로 규칙 (실제 폴더 구조를 그대로 유지):
    storage/<username>/<사용자가 만든 폴더 구조>/<실제 파일명>

예) storage/kagdakj/test.png  ->  웹에서는 /drive/test.png 로 그대로 접근.

DB(File) 는 이 경로에 대한 "소유자 + 권한 + 최소 메타데이터"만 들고 있고,
폴더의 존재/이름/중첩 구조는 오직 파일시스템이 source of truth 다.
DB 를 통한 폴더 트리 처리(부모/자식 재귀 쿼리 등)는 하지 않는다 — os.scandir 로 직접 읽는다.
"""

import hashlib
import mimetypes
import os
import secrets
import shutil

from flask import current_app

# storage/ 바로 아래에서 사용자 이름과 겹치면 안 되는 예약된 이름.
RESERVED_USERNAMES = {"communities", "users", "static", "shared", "admin", "system", "tmp", "api"}


class InvalidPathError(ValueError):
    pass


def is_reserved_name(name: str) -> bool:
    """드라이브 안에서 사용자가 만들 수 없는 이름 (라우트 예약 경로와 충돌 방지)."""
    if not name or name in (".", ".."):
        return True
    if "/" in name or "\\" in name:
        return True
    return name.startswith("_")


def _safe_join(root: str, rel_path: str) -> str:
    """root 밖으로 못 나가게 막으면서 경로를 합친다."""
    rel_path = (rel_path or "").strip("/")
    candidate = os.path.normpath(os.path.join(root, rel_path)) if rel_path else os.path.normpath(root)
    root_norm = os.path.normpath(root)
    if candidate != root_norm and not candidate.startswith(root_norm + os.sep):
        raise InvalidPathError("경로를 벗어날 수 없습니다.")
    return candidate


def user_root_dir(username: str) -> str:
    path = os.path.join(current_app.config["STORAGE_ROOT"], username)
    os.makedirs(path, exist_ok=True)
    return path


def ensure_user_root(username: str) -> None:
    """가입 시점에 개인 폴더를 바로 만들어준다."""
    user_root_dir(username)


def user_abs_path(username: str, rel_path: str = "") -> str:
    root = os.path.join(current_app.config["STORAGE_ROOT"], username)
    return _safe_join(root, rel_path)


def relative_to_storage_root(abs_path: str) -> str:
    return os.path.relpath(abs_path, current_app.config["STORAGE_ROOT"]).replace(os.sep, "/")


def list_dir(username: str, rel_path: str = ""):
    """실제 디렉터리를 읽어 (subfolder_names, file_abs_paths) 를 반환한다. DB 는 건드리지 않는다."""
    abs_dir = user_abs_path(username, rel_path)
    if not os.path.isdir(abs_dir):
        raise InvalidPathError("존재하지 않는 폴더입니다.")

    subfolders, file_paths = [], []
    with os.scandir(abs_dir) as it:
        for entry in it:
            if entry.name.startswith("."):
                continue
            if entry.is_dir():
                subfolders.append(entry.name)
            elif entry.is_file():
                file_paths.append(entry.path)

    subfolders.sort()
    return subfolders, file_paths


def create_folder(username: str, parent_rel: str, name: str) -> str:
    name = (name or "").strip()
    if is_reserved_name(name):
        raise InvalidPathError("올바르지 않은 폴더 이름입니다.")
    parent_abs = user_abs_path(username, parent_rel)
    target = os.path.join(parent_abs, name)
    if os.path.exists(target):
        raise InvalidPathError(f"'{name}' 폴더가 이미 있습니다.")
    os.makedirs(target)
    return relative_to_storage_root(target)


def unique_filename(dir_abs: str, filename: str) -> str:
    """같은 이름이 있으면 'name (1).ext' 처럼 뒤에 번호를 붙인다 (덮어쓰기 방지)."""
    base, ext = os.path.splitext(filename)
    candidate = filename
    n = 1
    while os.path.exists(os.path.join(dir_abs, candidate)):
        candidate = f"{base} ({n}){ext}"
        n += 1
    return candidate


def save_upload(file_storage, username: str, rel_dir: str = ""):
    """실제 폴더 구조 위에, 원본 파일명을 그대로(충돌 시 번호를 붙여) 저장한다."""
    dir_abs = user_abs_path(username, rel_dir)
    os.makedirs(dir_abs, exist_ok=True)

    original_name = os.path.basename(file_storage.filename or "file") or "file"
    if is_reserved_name(original_name):
        original_name = f"file_{original_name.lstrip('_')}" or "file"

    stored_name = unique_filename(dir_abs, original_name)
    full_path = os.path.join(dir_abs, stored_name)

    hasher = hashlib.sha256()
    with open(full_path, "wb") as out:
        while True:
            chunk = file_storage.stream.read(1024 * 1024)
            if not chunk:
                break
            hasher.update(chunk)
            out.write(chunk)

    size = os.path.getsize(full_path)
    relative_path = relative_to_storage_root(full_path)
    return relative_path, size, hasher.hexdigest()


def rename_path(old_rel: str, new_name: str) -> str:
    """파일의 실제 이름을 바꾸고 새 상대 경로를 반환한다."""
    new_name = (new_name or "").strip()
    if is_reserved_name(new_name):
        raise InvalidPathError("올바르지 않은 이름입니다.")
    root = current_app.config["STORAGE_ROOT"]
    old_abs = os.path.normpath(os.path.join(root, old_rel))
    new_abs = os.path.join(os.path.dirname(old_abs), new_name)
    if os.path.exists(new_abs):
        raise InvalidPathError(f"'{new_name}' 이름이 이미 사용 중입니다.")
    os.rename(old_abs, new_abs)
    return relative_to_storage_root(new_abs)


def delete_folder_dir(username: str, rel_path: str) -> None:
    """폴더를 실제로(하위 전체 포함) 삭제한다. 호출 전에 게시물 참조 여부를 확인해야 한다."""
    abs_dir = user_abs_path(username, rel_path)
    shutil.rmtree(abs_dir)


def list_all_folder_paths(username: str) -> list[str]:
    """이 사용자 드라이브 안의 모든 폴더의 상대 경로 목록 (이동 대상 선택 드롭다운용)."""
    root = user_root_dir(username)
    paths = []
    for dirpath, dirnames, _ in os.walk(root):
        dirnames[:] = sorted(d for d in dirnames if not d.startswith("."))
        rel = os.path.relpath(dirpath, root)
        if rel != ".":
            paths.append(rel.replace(os.sep, "/"))
    paths.sort()
    return paths


def move_into(username: str, rel_path: str, dest_rel_dir: str) -> str:
    """파일/폴더 하나를 다른 폴더 아래로 옮긴다. 이동 후 storage_root 기준 상대경로를 반환한다.

    DB 갱신(File.storage_path 재작성)은 호출부(routes.py)에서 처리한다 —
    여기는 오직 실제 디스크 위의 이동만 담당한다.
    """
    src_abs = user_abs_path(username, rel_path)
    dest_dir_abs = user_abs_path(username, dest_rel_dir)

    if not os.path.isdir(dest_dir_abs):
        raise InvalidPathError("대상 폴더가 존재하지 않습니다.")
    if not os.path.exists(src_abs):
        raise InvalidPathError("옮길 대상이 존재하지 않습니다.")
    if src_abs == dest_dir_abs or (dest_dir_abs + os.sep).startswith(src_abs + os.sep):
        raise InvalidPathError("폴더를 자기 자신이나 그 하위로 옮길 수 없습니다.")
    if os.path.dirname(src_abs) == dest_dir_abs:
        raise InvalidPathError("이미 그 폴더 안에 있습니다.")

    name = os.path.basename(src_abs)
    target = os.path.join(dest_dir_abs, name)
    if os.path.exists(target):
        if os.path.isdir(src_abs):
            raise InvalidPathError(f"'{name}' 폴더가 대상 위치에 이미 있습니다.")
        target = os.path.join(dest_dir_abs, unique_filename(dest_dir_abs, name))

    shutil.move(src_abs, target)
    return relative_to_storage_root(target)


def guess_mime(filename: str, provided: str | None = None) -> str | None:
    return provided or mimetypes.guess_type(filename)[0]


def absolute_path(relative_path: str) -> str:
    return os.path.join(current_app.config["STORAGE_ROOT"], relative_path)


def generate_share_token() -> str:
    return secrets.token_urlsafe(24)
