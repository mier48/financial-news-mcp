"""Sanitization of untrusted external content (spec 3.6).

- ``strip_html``: stdlib ``html.parser`` text extraction — removes all tags,
  scripts, styles and event attributes; entities unescaped; whitespace
  collapsed; control / zero-width / bidi characters removed.
- ``canonicalize_url``: only http(s); tracking params stripped; host
  lowercased; fragment dropped. ``javascript:``/``data:`` rejected (article
  dropped with warning upstream).
- Content is returned as inert data fields only — it never becomes tool
  descriptions, instructions or log messages.
"""

from __future__ import annotations

import html
import re
import unicodedata
from html.parser import HTMLParser
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

TRACKING_PARAMS = {
    "utm_source",
    "utm_medium",
    "utm_campaign",
    "utm_term",
    "utm_content",
    "fbclid",
    "gclid",
    "mc_cid",
    "mc_eid",
    "ref",
    "cmpid",
    "cmp",
    "igshid",
    "msclkid",
    "oly_anon_id",
    "oly_enc_id",
    "spm",
}

_CONTROL_CHARS = re.compile(
    "["
    + "".join(
        f"{c}"
        for c in (
            "\u200b",
            "\u200c",
            "\u200d",
            "\ufeff",
            "\u202a",
            "\u202b",
            "\u202c",
            "\u202d",
            "\u202e",
            "\u2060",
            "\u2061",
            "\u2062",
            "\u2063",
            "\u2064",
            "\u2066",
            "\u2067",
            "\u2068",
            "\u2069",
        )
    )
    + "]"
)
_WHITESPACE = re.compile(r"\s+")


class _TextExtractor(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.parts: list[str] = []
        self._skip = 0

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag in (
            "script",
            "style",
            "noscript",
            "template",
            "iframe",
            "object",
            "embed",
            "svg",
            "math",
        ):
            self._skip += 1

    def handle_endtag(self, tag: str) -> None:
        if (
            tag
            in (
                "script",
                "style",
                "noscript",
                "template",
                "iframe",
                "object",
                "embed",
                "svg",
                "math",
            )
            and self._skip
        ):
            self._skip -= 1

    def handle_data(self, data: str) -> None:
        if not self._skip:
            self.parts.append(data)


def _clean(text: str) -> str:
    # drop control characters (keep \n\t out entirely: collapse to spaces)
    text = "".join(
        " " if unicodedata.category(ch) == "Cc" else ch
        for ch in text
        if not unicodedata.category(ch).startswith("C") or unicodedata.category(ch) == "Cc"
    )
    text = _CONTROL_CHARS.sub("", text)
    return _WHITESPACE.sub(" ", text).strip()


def strip_html(raw: str | None) -> str:
    """Extract plain text from an HTML fragment; removes all active content."""
    if not raw:
        return ""
    parser = _TextExtractor()
    try:
        parser.feed(raw)
        parser.close()
        text = " ".join(parser.parts)
    except Exception:
        text = raw
    return _clean(html.unescape(text))


def sanitize_title(raw: str | None, max_chars: int) -> str:
    return strip_html(raw)[:max_chars].strip()


def sanitize_excerpt(raw: str | None, max_chars: int) -> str | None:
    """Provider-supplied summary only, capped. Returns None when empty."""
    text = strip_html(raw)[:max_chars].strip()
    return text or None


def canonicalize_url(raw: str | None) -> str | None:
    """Canonical http(s) URL; returns None for non-web or dangerous schemes."""
    if not raw:
        return None
    raw = raw.strip()
    try:
        parts = urlsplit(raw)
    except ValueError:
        return None
    scheme = parts.scheme.lower()
    if scheme not in ("http", "https") or not parts.netloc:
        return None
    query = [
        (k, v)
        for k, v in parse_qsl(parts.query, keep_blank_values=True)
        if k.lower() not in TRACKING_PARAMS
    ]
    return urlunsplit((scheme, parts.netloc.lower(), parts.path or "/", urlencode(query), ""))


def normalized_title_key(title: str) -> str:
    """Dedup key: lowercase, strip punctuation and publisher suffix."""
    text = title.lower()
    # strip anything after the last " - " / " | " publisher suffix
    for sep in (" - ", " | ", " — ", " – "):  # noqa: RUF001
        if sep in text:
            text = text.rsplit(sep, 1)[0]
    text = re.sub(r"[^\w\s]", "", text, flags=re.UNICODE)
    return _WHITESPACE.sub(" ", text).strip()


_SYNDICATION_PATTERNS = re.compile(
    r"^\s*\(?\b(reuters|associated press|ap|afp|bloomberg|dpa|efe|ansa|"
    r"press association|pa)\b\s*\)?\s*[-\u2013\u2014:]?",
    re.IGNORECASE,
)
_TRAILING_SYNDICATION = re.compile(
    r"[\u002d\u2013\u2014:]\s*\(?\b(reuters|associated press|ap|afp|"
    r"bloomberg|dpa|efe|ansa)\b\)?\s*$",
    re.IGNORECASE,
)


def detect_syndication(excerpt: str | None, title: str) -> str | None:
    """Return the agency name when the text carries a wire attribution."""
    for text in (excerpt, title):
        if not text:
            continue
        m = _SYNDICATION_PATTERNS.search(text) or _TRAILING_SYNDICATION.search(text)
        if m:
            return m.group(1).lower()
    return None
