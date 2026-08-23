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

_FENCE_RE = re.compile(r"^```")
_HEADING_RE = re.compile(r"^(#{1,6})\s+(.*)$")
_QUOTE_RE = re.compile(r"^&gt;\s?(.*)$")
_UL_RE = re.compile(r"^[-*]\s+(.*)$")
_OL_RE = re.compile(r"^\d+\.\s+(.*)$")

_INLINE_CODE_RE = re.compile(r"`([^`\n]+)`")
_BOLD_RE = re.compile(r"\*\*([^\*\n]+)\*\*")
_ITALIC_RE = re.compile(r"(?<!\*)\*([^\*\n]+)\*(?!\*)")
_LINK_RE = re.compile(r"\[([^\]\n]+)\]\((https?://[^\s)]+)\)")


def _inline(text: str) -> str:
    text = _INLINE_CODE_RE.sub(r"<code>\1</code>", text)
    text = _LINK_RE.sub(r'<a href="\2" target="_blank" rel="noopener noreferrer nofollow">\1</a>', text)
    text = _BOLD_RE.sub(r"<strong>\1</strong>", text)
    text = _ITALIC_RE.sub(r"<em>\1</em>", text)
    return text


def render_markdown(text):
    """post.content 같은 원본 마크다운 텍스트를 안전한 HTML(Markup)로 변환한다."""
    if not text:
        return Markup("")

    escaped = html.escape(text)
    lines = escaped.split("\n")
    n = len(lines)

    out = []
    para_buffer = []
    list_state = None  # (tag, [items])

    def flush_para():
        if para_buffer:
            out.append("<p>" + "<br>".join(_inline(l) for l in para_buffer) + "</p>")
            para_buffer.clear()

    def flush_list():
        nonlocal list_state
        if list_state:
            tag, items = list_state
            out.append(f"<{tag}>" + "".join(f"<li>{_inline(it)}</li>" for it in items) + f"</{tag}>")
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
            out.append(f"<h{level}>" + _inline(heading.group(2)) + f"</h{level}>")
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
            out.append("<blockquote>" + "<br>".join(_inline(l) for l in quote_lines) + "</blockquote>")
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
