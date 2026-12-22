"""Making incoming email safe to show in the web client.

Email HTML is written by strangers. Before it reaches the browser it's cleaned (nh3, the Rust
ammonia library): no scripts, forms, frames or event handlers, links open in a new tab without
telling the other site where they came from, and pictures from other servers are held back until
the person chooses to show them (they're how senders track opening). Pictures sent inside the
message (cid:) are shown through Inbox.

The client also shows the result in a sandboxed frame with no scripts allowed, so even something
this missed couldn't run.
"""

from __future__ import annotations

import html
import re
from collections.abc import Callable

import nh3

TAGS = {
    "a", "abbr", "b", "blockquote", "br", "caption", "center", "cite", "code", "col", "colgroup", "dd", "del",
    "div", "dl", "dt", "em", "font", "h1", "h2", "h3", "h4", "h5", "h6", "hr", "i", "img", "ins", "kbd", "li",
    "ol", "p", "pre", "q", "s", "small", "span", "strike", "strong", "sub", "sup", "table", "tbody", "td",
    "tfoot", "th", "thead", "tr", "u", "ul",
}  # fmt: skip

_COMMON = {
    "style",
    "class",
    "align",
    "valign",
    "width",
    "height",
    "bgcolor",
    "color",
    "dir",
    "title",
    "border",
}
ATTRIBUTES = {
    "*": _COMMON,
    "a": {"href", "name", "target"},
    "img": {"src", "alt", "data-remote-src"},
    "font": {"face", "size", "color"},
    "td": {"colspan", "rowspan", "nowrap"},
    "th": {"colspan", "rowspan", "nowrap"},
    "table": {"cellpadding", "cellspacing"},
    "col": {"span"},
    "ol": {"start", "type"},
}

_REMOTE = re.compile(r"^\s*(https?:)?//", re.I)
_STYLE_URL = re.compile(r"url\s*\(\s*['\"]?\s*(?:https?:)?//[^)]*\)", re.I)


def clean(
    body: str,
    *,
    show_remote: bool,
    inline: Callable[[str], str | None] | None = None,
    own: Callable[[str], str | None] | None = None,
) -> tuple[str, bool]:
    """(safe HTML, whether remote pictures were held back). `own(url)`: where to show a picture
    that's this install's own (its logo) from; those are never held back."""
    held = False

    def attribute(tag: str, name: str, value: str) -> str | None:
        nonlocal held
        if name == "style":
            if not show_remote and _STYLE_URL.search(value):
                held = True
                return _STYLE_URL.sub("none", value)
            return value
        if tag == "img" and name == "src":
            if value.lower().startswith("cid:"):
                return inline(value[4:].strip("<>")) if inline else None
            if _REMOTE.match(value):
                ours = own(value.strip()) if own else None
                if ours:
                    return ours
                if show_remote:
                    return value
                held = True
                return None
            if value.lower().startswith("data:image/"):
                return value
            return None
        if tag == "a" and name == "href":
            return value if re.match(r"^\s*(https?:|mailto:|tel:|#)", value, re.I) else None
        return value

    cleaned = nh3.clean(
        body,
        tags=TAGS,
        attributes=ATTRIBUTES,
        attribute_filter=attribute,
        link_rel="noopener noreferrer nofollow",
        set_tag_attribute_values={"a": {"target": "_blank"}},
        strip_comments=True,
        # Taken out with what's inside them: a whole page's <title> isn't part of the message.
        clean_content_tags={"script", "style", "title"},
        # Checked before attribute(), which then rewrites or drops each one.
        url_schemes={"http", "https", "mailto", "tel", "cid", "data"},
    )
    return cleaned, held


_IMG = re.compile(r'<img((?:\s+[\w:-]+="[^"]*")*)\s*/?>')


def name_missing(cleaned: str) -> str:
    """In cleaned HTML, each picture there's nothing to show for (held back, or not in the message)
    becomes its description: browsers draw a broken-link icon for it otherwise."""

    def swap(match: re.Match[str]) -> str:
        found = dict(re.findall(r'([\w:-]+)="([^"]*)"', match.group(1)))
        if found.get("src"):
            return match.group(0)
        alt = html.escape(html.unescape(found.get("alt", "")).strip())
        return f'<span class="ib-no-picture">{alt}</span>' if alt else ""

    return _IMG.sub(swap, cleaned)


def text_to_html(text: str) -> str:
    """Plain-text email shown as HTML: escaped, with links made clickable."""
    parts = re.split(r"(https?://[^\s<>\"']+)", text)
    link = '<a href="{0}" target="_blank" rel="noopener noreferrer nofollow">{0}</a>'
    linked = "".join(
        link.format(html.escape(part)) if i % 2 else html.escape(part) for i, part in enumerate(parts)
    )
    return f'<div style="white-space:pre-wrap;font-family:inherit">{linked}</div>'


def html_to_text(body: str) -> str:
    """For replies and the plain-text part of what we send."""
    text = re.sub(r"(?is)<(script|style)[^>]*>.*?</\1>", "", body)
    text = re.sub(r"(?i)<br\s*/?>", "\n", text)
    text = re.sub(r"(?i)</(p|div|tr|h[1-6]|li|blockquote)>", "\n", text)
    text = re.sub(r"<[^>]+>", "", text)
    return re.sub(r"\n{3,}", "\n\n", html.unescape(text)).strip()
