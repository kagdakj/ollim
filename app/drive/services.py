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
import zipfile

from flask import current_app

# storage/ 바로 아래에서 사용자 이름과 겹치면 안 되는 예약된 이름.
RESERVED_USERNAMES = {"communities", "users", "static", "shared", "admin", "system", "tmp", "api"}

# Windows 에서 파일/폴더로 만들 수 없는 예약 장치 이름. 확장자가 붙어도(CON.txt) 여전히 막힌다.
_WINDOWS_DEVICE_NAMES = {
    "CON", "PRN", "AUX", "NUL",
    *(f"COM{i}" for i in range(1, 10)),
    *(f"LPT{i}" for i in range(1, 10)),
}

# 파일명에 들어가면 안 되는 문자. "/" 와 "\" 는 경로 탈출로 이어지고 나머지는 Windows 가 거부한다.
_ILLEGAL_NAME_CHARS = '<>:"/\\|?*'

# 대부분의 파일시스템이 파일명 하나에 255바이트까지만 허용한다. 한글은 글자당 3바이트.
_MAX_NAME_BYTES = 200


class InvalidPathError(ValueError):
    pass


def is_reserved_name(name: str) -> bool:
    """드라이브 안에서 사용자가 만들 수 없는 이름.

    막는 이유는 세 가지다.
    - "_" 로 시작: /drive/_upload 같은 예약 라우트와 URL 이 충돌한다.
    - "." 로 시작: list_dir 의 숨김 필터에 걸려 만들어도 목록에 안 보인다.
    - 나머지: 경로 탈출(/ \\ ..), 제어문자, Windows 예약 장치명처럼 실제로 만들 수 없거나 위험한 이름.
    """
    if not name or name in (".", ".."):
        return True
    if any(ch in _ILLEGAL_NAME_CHARS for ch in name):
        return True
    if any(ch < " " or ch == "\x7f" for ch in name):
        return True
    if name.startswith("_") or name.startswith("."):
        return True
    # Windows 는 이름 끝의 점/공백을 조용히 잘라내서 DB 경로와 디스크 경로가 어긋난다.
    if name != name.rstrip(". "):
        return True
    if name.split(".", 1)[0].upper() in _WINDOWS_DEVICE_NAMES:
        return True
    return len(name.encode("utf-8")) > _MAX_NAME_BYTES


def _truncate_name(name: str, max_bytes: int = _MAX_NAME_BYTES) -> str:
    """확장자를 살리면서 파일명을 바이트 단위로 자른다."""
    if len(name.encode("utf-8")) <= max_bytes:
        return name
    stem, ext = os.path.splitext(name)
    ext = ext.encode("utf-8")[: max_bytes // 2].decode("utf-8", "ignore")
    budget = max_bytes - len(ext.encode("utf-8"))
    stem = stem.encode("utf-8")[:budget].decode("utf-8", "ignore")
    return (stem or "file") + ext


def safe_upload_name(raw: str) -> str:
    """업로드된 파일명을 실제로 만들어도 안전한 이름으로 다듬는다.

    사용자가 직접 입력한 이름과 달리 업로드 파일명은 거절할 수 없으니(사진 200장 중
    하나가 이상하다고 전부 실패시킬 순 없다) 거절 대신 교정한다.

    한글·공백·이모지는 그대로 살린다. werkzeug 의 secure_filename 은 비ASCII 를 통째로
    지워버려서 한글 파일명이 전부 사라지기 때문에 쓰지 않는다.
    """
    name = (raw or "").strip()
    # 일부 브라우저/OS 는 전체 경로를 보낸다. 두 구분자를 모두 기준으로 마지막 조각만 취한다.
    name = name.replace("\\", "/").rsplit("/", 1)[-1]
    name = "".join(ch for ch in name if ch >= " " and ch != "\x7f")
    name = "".join("_" if ch in _ILLEGAL_NAME_CHARS else ch for ch in name)
    name = name.rstrip(". ").strip()

    if not name or name in (".", ".."):
        return "file"
    if name.startswith("_") or name.startswith("."):
        stripped = name.lstrip("._")
        name = f"file_{stripped}" if stripped else "file"
    if name.split(".", 1)[0].upper() in _WINDOWS_DEVICE_NAMES:
        name = f"file_{name}"
    return _truncate_name(name)


def safe_folder_path(raw: str) -> str:
    """폴더 경로 문자열(예: "여행/2024/제주")을 실제로 만들어도 안전한 경로로 다듬는다.

    폴더째로 업로드할 때 각 조각의 이름은 사용자 컴퓨터에서 그대로 넘어온다. 그중에는
    ".git", "_thumbs", "CON", "이름 끝에 점." 처럼 우리가 만들면 안 되거나 만들어도 목록에
    보이지 않는 이름이 섞여 있다. 파일명과 같은 규칙(safe_upload_name)으로 조각마다 교정한다.
    거절하지 않고 교정하는 이유도 같다 — 폴더 하나가 이상하다고 업로드 전체를 실패시킬 순 없다.
    """
    segments = []
    for segment in (raw or "").replace("\\", "/").split("/"):
        segment = segment.strip()
        if not segment or segment in (".", ".."):
            continue
        segments.append(safe_upload_name(segment))
    return "/".join(segments)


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

    stored_name = unique_filename(dir_abs, safe_upload_name(file_storage.filename))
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


def checksum_and_size(abs_path: str):
    """디스크에 있는 파일의 (크기, sha256) 을 다시 잰다.

    메타데이터를 지우느라 파일을 다시 쓰면 업로드 때 계산한 값이 더 이상 맞지 않는다.
    """
    hasher = hashlib.sha256()
    with open(abs_path, "rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            hasher.update(chunk)
    return os.path.getsize(abs_path), hasher.hexdigest()


def remove_file_quietly(abs_path: str) -> None:
    """실패를 되돌릴 때 쓰는 삭제. 이미 없어도 조용히 넘어간다."""
    try:
        os.remove(abs_path)
    except OSError:
        pass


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


# 브라우저/OS 가 타입을 모를 때 보내는 값들. 이게 오면 확장자로 다시 판단한다.
_GENERIC_MIME_TYPES = {
    "",
    "application/octet-stream",
    "binary/octet-stream",
    "application/x-download",
    "application/unknown",
    "content/unknown",
}

# mimetypes 는 리눅스에서는 /etc/mime.types, 윈도우에서는 레지스트리를 읽는다. 즉 같은 코드가
# 서버마다 다른 답을 낸다. 재생 여부(is_audio/is_video)가 여기에 걸려 있어서, 미디어 확장자만은
# OS 에 맡기지 않고 직접 못박아 둔다.
_MEDIA_MIME_TYPES = {
    ".mp3": "audio/mpeg", ".m4a": "audio/mp4", ".aac": "audio/aac", ".flac": "audio/flac",
    ".wav": "audio/wav", ".ogg": "audio/ogg", ".oga": "audio/ogg", ".opus": "audio/ogg",
    ".weba": "audio/webm", ".wma": "audio/x-ms-wma",
    ".mp4": "video/mp4", ".m4v": "video/mp4", ".webm": "video/webm", ".ogv": "video/ogg",
    ".mov": "video/quicktime", ".mkv": "video/x-matroska", ".avi": "video/x-msvideo",
    ".3gp": "video/3gpp", ".wmv": "video/x-ms-asf", ".flv": "video/x-flv",
    ".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".png": "image/png", ".gif": "image/gif",
    ".webp": "image/webp", ".avif": "image/avif", ".heic": "image/heic", ".heif": "image/heif",
    ".bmp": "image/bmp", ".svg": "image/svg+xml",
}


def guess_mime(filename: str, provided: str | None = None) -> str | None:
    """파일의 MIME 타입을 정한다. 확장자를 브라우저가 준 값보다 우선한다.

    예전에는 브라우저가 준 값을 무조건 먼저 썼는데, 브라우저는 자기가 모르는 형식(.flac, .m4a,
    .mkv, 윈도우에서는 종종 .mp3 까지)에 대해 application/octet-stream 을 보낸다.
    그러면 File.is_audio / is_video 가 False 가 되어, 음악·동영상을 올려도 플레이어 대신
    "다운로드" 카드만 나왔다. 우리가 아는 확장자면 확장자를 믿는 게 언제나 더 정확하다.
    """
    extension = os.path.splitext(filename or "")[1].lower()

    known = _MEDIA_MIME_TYPES.get(extension)
    if known:
        return known

    if provided and provided.strip().lower() not in _GENERIC_MIME_TYPES:
        return provided

    return mimetypes.guess_type(filename or "")[0] or (provided or None)


def absolute_path(relative_path: str) -> str:
    return os.path.join(current_app.config["STORAGE_ROOT"], relative_path)


def generate_share_token() -> str:
    return secrets.token_urlsafe(24)


# --- ZIP 묶음 다운로드 ---


def _unique_arcname(used: set, name: str) -> str:
    """ZIP 안에서 이름이 겹치지 않게 한다 (서로 다른 폴더의 같은 이름을 함께 담는 경우)."""
    if name not in used:
        used.add(name)
        return name
    stem, ext = os.path.splitext(name)
    n = 1
    while f"{stem} ({n}){ext}" in used:
        n += 1
    candidate = f"{stem} ({n}){ext}"
    used.add(candidate)
    return candidate


def _add_tree(zf, dir_abs: str, arc_root: str) -> int:
    """폴더 하나를 하위 구조 그대로 ZIP 에 담는다. 담은 파일 개수를 반환한다."""
    added = 0
    for dirpath, dirnames, filenames in os.walk(dir_abs):
        dirnames[:] = sorted(d for d in dirnames if not d.startswith("."))
        rel_dir = os.path.relpath(dirpath, dir_abs)
        arc_dir = arc_root if rel_dir == "." else f"{arc_root}/{rel_dir.replace(os.sep, '/')}"

        visible = sorted(f for f in filenames if not f.startswith("."))
        if not visible and not dirnames:
            zf.writestr(arc_dir + "/", b"")  # 빈 폴더도 구조는 남긴다
        for filename in visible:
            zf.write(os.path.join(dirpath, filename), f"{arc_dir}/{filename}")
            added += 1
    return added


def build_zip(out_path: str, username: str, rel_paths: list[str]) -> int:
    """선택한 파일/폴더들을 out_path 에 ZIP 으로 묶고 담은 파일 개수를 반환한다.

    사진·동영상은 이미 압축된 형식이라 세게 압축해봐야 CPU 만 쓰고 크기는 거의 안 준다.
    그래서 압축률을 가장 낮게(1) 두어 큰 폴더도 빠르게 내려받게 한다.
    """
    added = 0
    used_arcnames: set = set()

    with zipfile.ZipFile(out_path, "w", zipfile.ZIP_DEFLATED, compresslevel=1, allowZip64=True) as zf:
        for rel in rel_paths:
            try:
                abs_path = user_abs_path(username, rel)
            except InvalidPathError:
                continue

            if os.path.isfile(abs_path):
                zf.write(abs_path, _unique_arcname(used_arcnames, os.path.basename(abs_path)))
                added += 1
            elif os.path.isdir(abs_path):
                root_name = os.path.basename(abs_path) or username
                added += _add_tree(zf, abs_path, _unique_arcname(used_arcnames, root_name))

    return added
