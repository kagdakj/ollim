"""이미지 파생 처리: 썸네일 생성, EXIF 회전 보정, 위치정보(GPS) 제거.

드라이브 목록은 사진 수십 장을 한 화면에 깔기 때문에 원본(장당 수 MB)을 그대로
<img> 로 내려받으면 화면 한 번 여는 데 수백 MB 가 든다. 그래서 업로드 시점에
긴 변 512px WebP 썸네일을 만들어 두고 목록에서는 그것만 쓴다.

썸네일은 사용자에게 보이면 안 되는 파생물이라 드라이브 트리 밖(storage/.thumbnails)에
따로 둔다. 언제든 지워도 되고, 없으면 요청 시점에 다시 만든다.

이 모듈의 공개 함수는 어떤 이유로도 예외를 밖으로 던지지 않는다.
썸네일을 못 만들거나 Pillow 가 없어도 "원본을 그대로 보여준다"로 자연스럽게 degrade 되어야 하고,
업로드 자체가 실패해서는 안 되기 때문이다.
"""

import io
import os

from flask import current_app

try:
    from PIL import Image, ImageOps
except ImportError:  # Pillow 가 없어도 드라이브의 나머지 기능은 그대로 동작해야 한다.
    Image = None
    ImageOps = None

# 긴 변 기준 썸네일 최대 크기. 그리드 한 칸이 최대 ~300px 이라 512면 고해상도 화면에서도 선명하다.
THUMB_MAX_PX = 512

# 드라이브 트리 밖에 두는 썸네일 캐시 루트 (storage/ 바로 아래).
# "." 로 시작해서 list_dir 의 숨김 필터에도 걸리고, 사용자명과 겹칠 일도 없다.
_THUMB_DIRNAME = ".thumbnails"

# Pillow 기본 빌드가 확실히 읽을 수 있는 형식만 썸네일 대상으로 삼는다.
# (HEIC/AVIF 는 별도 플러그인이 필요해서 제외 — 원본을 그대로 보여주게 된다.)
THUMBABLE_MIMES = {
    "image/jpeg",
    "image/png",
    "image/gif",
    "image/webp",
    "image/bmp",
    "image/tiff",
}

# 원본을 다시 써서 메타데이터를 지워도 되는 형식.
# 재인코딩 손실을 감수할 수 있는 "정지" 이미지만 넣는다 (애니메이션은 아래에서 한 번 더 거른다).
SANITIZABLE_MIMES = {"image/jpeg", "image/png", "image/webp"}


def _quiet_remove(path):
    try:
        os.remove(path)
    except OSError:
        pass


def _thumb_root() -> str:
    return os.path.join(current_app.config["STORAGE_ROOT"], _THUMB_DIRNAME)


def thumb_path(file_id: int) -> str:
    """썸네일 캐시 경로. 한 디렉터리에 파일이 무한정 쌓이지 않도록 100개 단위로 쪼갠다."""
    return os.path.join(_thumb_root(), str(file_id % 100), f"{file_id}.webp")


def is_thumbable(mime_type: str | None) -> bool:
    return bool(mime_type) and mime_type in THUMBABLE_MIMES


def _flatten_mode(im):
    """WebP 가 저장할 수 있는 모드(RGB/RGBA)로 맞춘다. 투명도가 있으면 살린다."""
    has_alpha = im.mode in ("RGBA", "LA", "PA") or (im.mode == "P" and "transparency" in im.info)
    target = "RGBA" if has_alpha else "RGB"
    return im if im.mode == target else im.convert(target)


def generate_thumbnail(file_id: int, src_abs: str, mime_type: str | None) -> str | None:
    """원본에서 썸네일을 만들어 캐시에 저장하고 그 경로를 반환한다. 못 만들면 None."""
    if Image is None or not is_thumbable(mime_type) or not os.path.isfile(src_abs):
        return None

    dest = thumb_path(file_id)
    try:
        os.makedirs(os.path.dirname(dest), exist_ok=True)
        with Image.open(src_abs) as im:
            # 폰 사진은 회전 정보가 EXIF 에만 들어있다. 썸네일에는 EXIF 가 남지 않으므로
            # 여기서 픽셀에 직접 적용하지 않으면 목록에서만 사진이 눕는다.
            im = ImageOps.exif_transpose(im) or im
            im.thumbnail((THUMB_MAX_PX, THUMB_MAX_PX), Image.LANCZOS)
            _flatten_mode(im).save(dest, "WEBP", quality=82, method=4)
        return dest
    except Exception:
        # 깨진 파일, 미지원 코덱, 디스크 오류 — 썸네일이 없으면 원본을 보여주면 된다.
        _quiet_remove(dest)
        return None


def ensure_thumbnail(file_id: int, src_abs: str, mime_type: str | None) -> str | None:
    """캐시에 있으면 그대로, 없으면 만들어서 경로를 반환한다."""
    dest = thumb_path(file_id)
    if os.path.isfile(dest):
        return dest
    return generate_thumbnail(file_id, src_abs, mime_type)


def delete_thumbnail(file_id: int) -> None:
    try:
        _quiet_remove(thumb_path(file_id))
    except Exception:
        pass


def strip_metadata_in_place(abs_path: str, mime_type: str | None) -> bool:
    """EXIF 회전을 픽셀에 적용하고 GPS 를 포함한 모든 메타데이터를 지운 채 원본을 다시 쓴다.

    사진에는 촬영 위치가 그대로 들어있는 경우가 많아서, 공유 링크나 게시물로 원본이
    나가는 순간 집 주소가 같이 나간다. 회전 정보도 같이 없어지므로 EXIF 를 읽지 않는
    뷰어에서 사진이 눕지 않도록 회전을 먼저 픽셀에 적용한다.

    성공적으로 다시 썼으면 True. 지원하지 않는 형식이거나 실패하면 False (원본은 그대로).
    """
    if Image is None or mime_type not in SANITIZABLE_MIMES or not os.path.isfile(abs_path):
        return False

    # 임시 파일은 "." 로 시작시켜 둔다. 중간에 프로세스가 죽어 남더라도
    # list_dir 의 숨김 필터에 걸려 사용자 드라이브 목록에는 보이지 않는다.
    head, tail = os.path.split(abs_path)
    tmp_path = os.path.join(head, f".{tail}.stripping")
    try:
        with Image.open(abs_path) as im:
            # 애니메이션(움직이는 WebP 등)은 다시 쓰면 첫 프레임만 남는다. 건드리지 않는다.
            if getattr(im, "n_frames", 1) > 1:
                return False

            fmt = (im.format or "").upper()
            if fmt not in ("JPEG", "PNG", "WEBP"):
                return False

            rotated = ImageOps.exif_transpose(im) or im
            # copy() 는 info(EXIF/XMP/ICC)까지 따라오므로 비워서 확실히 끊는다.
            # 저장할 때 exif/icc_profile 을 명시적으로 비우는 것과 이중으로 막는다.
            stripped = rotated.copy()
            stripped.info = {}

            if fmt == "JPEG":
                # 재인코딩 손실을 눈에 띄지 않게 하려고 품질을 높게 잡는다.
                stripped.convert("RGB").save(
                    tmp_path, "JPEG", quality=92, optimize=True, progressive=True,
                    exif=b"", icc_profile=None,
                )
            elif fmt == "PNG":
                stripped.save(tmp_path, "PNG", optimize=True, exif=b"", icc_profile=None)
            else:
                stripped.save(tmp_path, "WEBP", quality=92, exif=b"", icc_profile=None)

        # with 블록을 벗어나 원본 핸들이 닫힌 뒤에 교체한다 (Windows 는 열린 파일을 못 지운다).
        os.replace(tmp_path, abs_path)
        return True
    except Exception:
        _quiet_remove(tmp_path)
        return False


# ---------------------------------------------------------------- #
# 영상 포스터(썸네일)
# ---------------------------------------------------------------- #
#
# 영상은 Pillow 로 첫 프레임을 뽑을 수 없고(코덱), 서버에 ffmpeg 을 깔자니 배포 환경마다
# 있고 없고가 달라 "어떤 서버에서는 썸네일이 없다"가 된다. 그래서 프레임 추출은
# **브라우저**가 한다 (static/js/video-poster.js: <video> -> <canvas> -> WebP).
#
# 그렇게 만들어진 그림을 여기(파생물 캐시)에 올려두면, 그 다음부터는 누가 보든
# 영상을 내려받지 않고 작은 이미지 한 장만 받으면 된다. 캐시가 지워져도 다음에 본
# 사람이 다시 만들어 올리므로 스스로 복구된다.
#
# 아무나 남의 영상 썸네일을 바꿔 끼우면 곤란하므로, 업로드는 **파일 소유자만** 허용한다
# (라우트에서 검사). 여기서는 받은 바이트가 진짜 이미지인지까지만 책임진다.

# 캔버스에서 뽑은 WebP 한 장은 보통 20~60KB 다. 넉넉하게 잡되 무한정 받지는 않는다.
POSTER_MAX_BYTES = 3 * 1024 * 1024

# 브라우저 canvas.toBlob 이 낼 수 있는 형식만 받는다.
_POSTER_FORMATS = {"WEBP", "JPEG", "PNG"}


def poster_path(file_id: int) -> str:
    """영상 포스터 캐시 경로. 썸네일과 같은 캐시 트리를 쓰되 파일명으로 구분한다."""
    return os.path.join(_thumb_root(), str(file_id % 100), f"{file_id}.poster.webp")


def has_poster(file_id: int) -> bool:
    try:
        return os.path.isfile(poster_path(file_id))
    except Exception:
        return False


def save_poster(file_id: int, data: bytes) -> bool:
    """브라우저가 뽑아 보낸 프레임을 포스터 캐시에 저장한다. 이상하면 조용히 False."""
    if Image is None or not data or len(data) > POSTER_MAX_BYTES:
        return False

    dest = poster_path(file_id)
    try:
        os.makedirs(os.path.dirname(dest), exist_ok=True)
        with Image.open(io.BytesIO(data)) as im:
            # 받은 바이트를 그대로 저장하면 "이미지인 척하는 아무 파일"이 캐시에 앉는다.
            # 반드시 우리가 다시 인코딩해서 내보낸다.
            if (im.format or "").upper() not in _POSTER_FORMATS:
                return False
            im.load()
            im.thumbnail((THUMB_MAX_PX, THUMB_MAX_PX), Image.LANCZOS)
            _flatten_mode(im).save(dest, "WEBP", quality=80, method=4)
        return True
    except Exception:
        _quiet_remove(dest)
        return False


def delete_poster(file_id: int) -> None:
    try:
        _quiet_remove(poster_path(file_id))
    except Exception:
        pass
