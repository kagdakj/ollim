"""게시물 본문에 적힌 영상/음악 링크를 사이트 안에서 바로 재생하는 플레이어로 바꾼다.

원칙
----
- 사용자는 그냥 유튜브/니코동 주소를 본문에 붙여넣기만 하면 된다. 별도 입력칸을 만들지 않는다
  (붙여넣기 한 번이 제일 짧은 길이고, 예전 게시물도 다시 손대지 않아도 자동으로 재생된다).
- 임베드 주소는 **우리가 화이트리스트로 조립한다.** 사용자가 준 주소를 그대로 iframe src 에
  넣으면 아무 사이트나 우리 페이지 안에 띄울 수 있는 통로가 된다. 그래서 각 제공자별로
  "영상 ID 만" 뽑아내고, 그 ID 를 정해진 임베드 주소 틀에 끼워 넣는다.
- ID 문자 집합도 좁게 제한한다 (영숫자/-/_). 따옴표나 꺾쇠가 섞여 들어가 속성을 탈출하는 일이 없도록.
"""

import html
import re
from dataclasses import dataclass
from urllib.parse import parse_qs, quote, urlsplit

# 영상 ID 로 인정할 문자. 여기서 벗어나면 그냥 임베드하지 않는다 (평범한 링크로 남는다).
_ID_RE = re.compile(r"^[A-Za-z0-9_-]{1,64}$")

# 본문에서 http(s) 주소를 통째로 집어낸다. 뒤에 붙는 문장부호는 주소에서 제외한다.
URL_RE = re.compile(r"""https?://[^\s<>"']+""")

# 오디오/비디오 파일을 직접 가리키는 링크
_VIDEO_EXT = (".mp4", ".webm", ".ogv", ".mov", ".m4v")
_AUDIO_EXT = (".mp3", ".ogg", ".oga", ".wav", ".m4a", ".flac", ".aac", ".opus")


@dataclass(frozen=True)
class Embed:
    """재생 가능한 링크 1개. kind 는 iframe / video / audio 중 하나."""

    kind: str
    provider: str          # 화면에 보여줄 제공자 이름 ("YouTube", "니코니코 동화", ...)
    url: str               # iframe src 또는 <video>/<audio> src
    source_url: str        # 원본 링크 (제공자에서 열기)
    aspect: str = "16 / 9"  # CSS aspect-ratio. 오디오 플레이어는 비율을 쓰지 않는다.


# 주소 끝에 붙어오는 문장부호. 마크다운 렌더러와 여기가 같은 기준으로 잘라내야
# "본문에서 지울 주소"와 "플레이어로 바꾼 주소"가 서로 어긋나지 않는다.
_TRAILING = ").,;:!?'\"]"


def _trim(url: str) -> str:
    """주소 끝에 붙어온 문장부호를 떼어낸다. "영상 https://youtu.be/x 봐" 같은 문장 대응."""
    return url.rstrip(_TRAILING)


def normalize_url(url: str) -> str:
    """같은 주소인지 비교하기 위한 기준형.

    마크다운 렌더러는 html.escape() 를 거친 텍스트 위에서 주소를 찾기 때문에 "&" 가
    "&amp;" 로 바뀌어 있다 (유튜브 주소는 &t=, &list= 가 흔하다). 비교 전에 되돌린다.
    """
    return _trim(html.unescape((url or "").strip()))


def _youtube_id(parts) -> str | None:
    host = parts.netloc.lower().removeprefix("www.").removeprefix("m.")
    path = parts.path

    if host in ("youtu.be",):
        return path.strip("/").split("/")[0] or None
    if host not in ("youtube.com", "youtube-nocookie.com", "music.youtube.com"):
        return None
    if path == "/watch":
        values = parse_qs(parts.query).get("v")
        return values[0] if values else None
    for prefix in ("/embed/", "/shorts/", "/live/", "/v/"):
        if path.startswith(prefix):
            return path[len(prefix) :].split("/")[0] or None
    return None


def _niconico_id(parts) -> str | None:
    """니코니코 동화. 영상 ID 는 sm9 / nm1234 / so1234 처럼 접두어 + 숫자다."""
    host = parts.netloc.lower().removeprefix("www.")
    if host not in ("nicovideo.jp", "embed.nicovideo.jp", "sp.nicovideo.jp", "nico.ms"):
        return None
    if host == "nico.ms":
        candidate = parts.path.strip("/").split("/")[0]
    elif parts.path.startswith("/watch/"):
        candidate = parts.path[len("/watch/") :].split("/")[0]
    else:
        return None
    return candidate if re.fullmatch(r"(?:sm|nm|so)\d+", candidate or "") else None


def _vimeo_id(parts) -> str | None:
    if parts.netloc.lower().removeprefix("www.") not in ("vimeo.com", "player.vimeo.com"):
        return None
    segments = [s for s in parts.path.split("/") if s]
    if segments and segments[0] == "video":
        segments = segments[1:]
    return segments[0] if segments and segments[0].isdigit() else None


def _bilibili_id(parts) -> str | None:
    if parts.netloc.lower().removeprefix("www.") not in ("bilibili.com", "m.bilibili.com"):
        return None
    if not parts.path.startswith("/video/"):
        return None
    candidate = parts.path[len("/video/") :].split("/")[0]
    return candidate if re.fullmatch(r"[Bb][Vv][A-Za-z0-9]+", candidate or "") else None


def embed_for(raw_url: str) -> Embed | None:
    """링크 하나를 재생 가능한 Embed 로 바꾼다. 재생할 수 없는 링크면 None."""
    url = _trim((raw_url or "").strip())
    try:
        parts = urlsplit(url)
    except ValueError:
        return None
    if parts.scheme not in ("http", "https") or not parts.netloc:
        return None

    video_id = _youtube_id(parts)
    if video_id and _ID_RE.match(video_id):
        # nocookie 도메인은 재생 전까지 추적 쿠키를 심지 않는다.
        return Embed("iframe", "YouTube", f"https://www.youtube-nocookie.com/embed/{video_id}", url)

    video_id = _niconico_id(parts)
    if video_id:
        return Embed("iframe", "니코니코 동화", f"https://embed.nicovideo.jp/watch/{video_id}", url)

    video_id = _vimeo_id(parts)
    if video_id:
        return Embed("iframe", "Vimeo", f"https://player.vimeo.com/video/{video_id}", url)

    video_id = _bilibili_id(parts)
    if video_id:
        return Embed("iframe", "bilibili", f"https://player.bilibili.com/player.html?bvid={video_id}", url)

    host = parts.netloc.lower().removeprefix("www.")
    if host in ("soundcloud.com", "m.soundcloud.com") and parts.path.strip("/"):
        # 사운드클라우드만 원본 주소를 넘겨야 하는 구조라, 주소를 통째로 인코딩해서 파라미터로 넣는다.
        # (iframe src 는 여전히 w.soundcloud.com 고정이라 아무 사이트나 띄울 수는 없다)
        player = "https://w.soundcloud.com/player/?url=" + quote(url, safe="")
        return Embed("iframe", "SoundCloud", player, url, aspect="")

    # 파일을 직접 가리키는 링크는 브라우저 기본 플레이어로 재생한다.
    lower_path = parts.path.lower()
    if lower_path.endswith(_VIDEO_EXT):
        return Embed("video", "동영상", url, url)
    if lower_path.endswith(_AUDIO_EXT):
        return Embed("audio", "오디오", url, url, aspect="")

    return None


def extract_embeds(text: str, limit: int = 4) -> list[Embed]:
    """본문에서 재생 가능한 링크를 순서대로 찾는다 (같은 영상이 여러 번 나오면 한 번만)."""
    if not text:
        return []

    found: list[Embed] = []
    seen: set[str] = set()
    for match in URL_RE.finditer(text):
        embed = embed_for(match.group(0))
        if not embed or embed.url in seen:
            continue
        seen.add(embed.url)
        found.append(embed)
        if len(found) >= limit:
            break
    return found


def embedded_urls(text: str, limit: int = 4) -> set[str]:
    """이 본문에서 플레이어로 바뀌는 주소들의 기준형 집합.

    플레이어를 바로 아래에 띄워놓고 본문에도 같은 주소를 남겨두면 긴 주소가 그대로
    보여서 지저분하다. 마크다운 렌더러가 "이건 안 그려도 된다"를 판단할 때 쓴다.
    """
    kept = {e.url for e in extract_embeds(text, limit=limit)}
    if not kept:
        return set()
    # 같은 영상을 youtu.be / youtube.com 두 형태로 두 번 적어놓는 경우가 있다.
    # extract_embeds 는 플레이어를 한 번만 만들지만, 본문에서는 두 주소 다 지워야 한다.
    found = set()
    for match in URL_RE.finditer(text or ""):
        embed = embed_for(match.group(0))
        if embed and embed.url in kept:
            found.add(normalize_url(match.group(0)))
    return found
