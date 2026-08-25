"""아주 가벼운 자체 Markdown -> HTML 렌더러.

외부 패키지(markdown/markdown2 등)를 새로 추가하지 않고, 게시물 본문에서 흔히 쓰는
문법(제목, 굵게/기울임, 인라인 코드, 코드블록, 링크, 인용, 목록, 줄바꿈)만 지원한다.

보안: 원본 텍스트를 맨 처음에 html.escape() 해서 사용자가 넣은 "<script>" 같은 원본 HTML은
전부 무력화한 다음, 그 위에서 마크다운 문법만 다시 태그로 바꿔치기 한다. 그래서 결과물은
항상 안전한 HTML 이라고 볼 수 있다 (Markup 으로 감싸서 반환 -> 템플릿에서 다시 escape 되지 않음).
"""

import html
import re

from markupsafe import Markup

from app.utils.embeds import embedded_urls, normalize_url

_FENCE_RE = re.compile(r"^```")
_HEADING_RE = re.compile(r"^(#{1,6})\s+(.*)$")
_QUOTE_RE = re.compile(r"^&gt;\s?(.*)$")
_UL_RE = re.compile(r"^[-*]\s+(.*)$")
_OL_RE = re.compile(r"^\d+\.\s+(.*)$")

_INLINE_CODE_RE = re.compile(r"`([^`\n]+)`")
_BOLD_RE = re.compile(r"\*\*([^\*\n]+)\*\*")
_ITALIC_RE = re.compile(r"(?<!\*)\*([^\*\n]+)\*(?!\*)")
_LINK_RE = re.compile(r"\[([^\]\n]+)\]\((https?://[^\s)]+)\)")
# 본문에 그냥 붙여넣은 맨 주소. 입력은 이미 html.escape() 를 거쳤으므로 <>"' 는 나올 수 없고,
# 문장 끝에 붙는 마침표/괄호는 주소에서 빼야 한다.
_BARE_URL_RE = re.compile(r"""https?://[^\s<>"'`]*[^\s<>"'`.,;:!?)\]]""")


def _shorten(url: str, limit: int = 60) -> str:
    """맨 주소를 그대로 보여주면 한 줄을 다 잡아먹는다. 화면에는 줄여서 보여준다."""
    display = url.removeprefix("https://").removeprefix("http://").removeprefix("www.")
    return display if len(display) <= limit else display[: limit - 1] + "…"


def _link_tag(href: str, label: str) -> str:
    return f'<a href="{href}" target="_blank" rel="noopener noreferrer nofollow">{label}</a>'


def _inline(text: str, hide_urls=frozenset()) -> str:
    """인라인 문법을 적용한다.

    코드와 링크는 먼저 자리표시자로 빼둔 다음 마지막에 되돌린다. 그래야
    (1) 코드 안의 ``**별표**`` 가 굵게 처리되지 않고,
    (2) ``[글](주소)`` 로 만든 <a href="..."> 안의 주소가 자동 링크에 또 걸리지 않는다.
    자리표시자에는 마크다운 특수문자가 없어서 뒤 단계의 정규식에 걸릴 일이 없다.

    hide_urls 에 든 맨 주소는 아예 지운다. 바로 아래에 그 영상 플레이어가 붙기 때문에,
    본문에까지 긴 주소를 남겨두면 화면만 지저분해진다. 반대로 ``[글](주소)`` 처럼
    사용자가 직접 글자를 달아둔 링크는 건드리지 않는다 — 그건 "주소가 튀어나온 것"이
    아니라 사용자가 문장으로 쓴 것이다.
    """
    slots: list[str] = []

    def stash(html_fragment: str) -> str:
        slots.append(html_fragment)
        return f"\x00{len(slots) - 1}\x00"

    def bare_url(match):
        url = match.group(0)
        if normalize_url(url) in hide_urls:
            return stash("")
        return stash(_link_tag(url, _shorten(url)))

    text = _INLINE_CODE_RE.sub(lambda m: stash(f"<code>{m.group(1)}</code>"), text)
    text = _LINK_RE.sub(lambda m: stash(_link_tag(m.group(2), m.group(1))), text)
    # 그냥 붙여넣은 맨 주소도 링크로 만든다 (예전에는 [글](주소) 형태만 링크가 됐다).
    text = _BARE_URL_RE.sub(bare_url, text)
    text = _BOLD_RE.sub(r"<strong>\1</strong>", text)
    text = _ITALIC_RE.sub(r"<em>\1</em>", text)

    return re.sub(r"\x00(\d+)\x00", lambda m: slots[int(m.group(1))], text)


def render_markdown(text, hide_embedded: bool = False):
    """post.content 같은 원본 마크다운 텍스트를 안전한 HTML(Markup)로 변환한다.

    hide_embedded=True 면, 이 본문에서 플레이어로 바뀌는 영상/음악 주소는 글에서 빼고
    그린다. 게시물 화면은 본문 바로 아래에 플레이어를 붙이므로, 같은 주소가 글에도
    남아 있으면 긴 주소 한 줄이 그대로 노출된다.
    """
    if not text:
        return Markup("")

    hide_urls = embedded_urls(text) if hide_embedded else frozenset()
    escaped = html.escape(text)
    lines = escaped.split("\n")
    n = len(lines)

    out = []
    para_buffer = []
    list_state = None  # (tag, [items])

    def flush_para():
        if para_buffer:
            # 주소만 한 줄로 적어둔 문단은 주소를 빼고 나면 아무것도 안 남는다. 그런 문단은
            # 통째로 버린다 (안 그러면 플레이어 위에 정체불명의 빈 줄이 생긴다).
            rendered = [line for line in (_inline(l, hide_urls) for l in para_buffer) if line.strip()]
            if rendered:
                out.append("<p>" + "<br>".join(rendered) + "</p>")
            para_buffer.clear()

    def flush_list():
        nonlocal list_state
        if list_state:
            tag, items = list_state
            out.append(
                f"<{tag}>" + "".join(f"<li>{_inline(it, hide_urls)}</li>" for it in items) + f"</{tag}>"
            )
            list_state = None

    i = 0
    while i < n:
        raw_line = lines[i]
        stripped = raw_line.strip()

        if _FENCE_RE.match(stripped):
            flush_para()
            flush_list()
            code_lines = []
            i += 1
            while i < n and not _FENCE_RE.match(lines[i].strip()):
                code_lines.append(lines[i])
                i += 1
            i += 1  # 닫는 ``` 건너뛰기
            out.append("<pre><code>" + "\n".join(code_lines) + "</code></pre>")
            continue

        if not stripped:
            flush_para()
            flush_list()
            i += 1
            continue

        heading = _HEADING_RE.match(stripped)
        if heading:
            flush_para()
            flush_list()
            level = len(heading.group(1))
            out.append(f"<h{level}>" + _inline(heading.group(2), hide_urls) + f"</h{level}>")
            i += 1
            continue

        if stripped.startswith("&gt;"):
            flush_para()
            flush_list()
            quote_lines = []
            while i < n and lines[i].strip().startswith("&gt;"):
                m = _QUOTE_RE.match(lines[i].strip())
                quote_lines.append(m.group(1) if m else "")
                i += 1
            out.append("<blockquote>" + "<br>".join(_inline(l, hide_urls) for l in quote_lines) + "</blockquote>")
            continue

        ul = _UL_RE.match(stripped)
        ol = _OL_RE.match(stripped) if not ul else None
        if ul or ol:
            flush_para()
            tag = "ul" if ul else "ol"
            item_text = (ul or ol).group(1)
            if list_state and list_state[0] == tag:
                list_state[1].append(item_text)
            else:
                flush_list()
                list_state = (tag, [item_text])
            i += 1
            continue

        flush_list()
        para_buffer.append(stripped)
        i += 1

    flush_para()
    flush_list()
    return Markup("".join(out))
