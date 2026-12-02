"""Article normalization: raw provider payloads -> NewsArticle.

All text passes through ``sanitize``; URLs are canonicalized (tracking params
stripped, javascript:/data: rejected -> the article is dropped with a warning
upstream). ``article_id`` = ``{provider}:{provider id or sha256(url)[:16]}``.
"""

from __future__ import annotations

import hashlib
from datetime import UTC, datetime
from typing import Any

from financial_news.models.domain import NewsArticle, NewsEntity, SourceType
from financial_news.providers.rss import RssItem
from financial_news.services.sanitize import (
    canonicalize_url,
    sanitize_excerpt,
    sanitize_title,
)

# small static publisher -> source_type map (default "other")
PUBLISHER_TYPES: dict[str, SourceType] = {
    "reuters": "news_agency",
    "associated press": "news_agency",
    "ap": "news_agency",
    "afp": "news_agency",
    "bloomberg": "news_agency",
    "dpa": "news_agency",
    "efe": "news_agency",
    "ansa": "news_agency",
    "sec": "official",
    "sec edgar": "official",
    "ecb": "official",
    "european central bank": "official",
    "federal reserve": "official",
    "federal reserve board": "official",
    "fred": "official",
}


# GDELT returns full language names; keep articles comparable to the
# ISO-639-1 `languages` filter by mapping the common ones back.
_GDELT_LANG_TO_ISO: dict[str, str] = {
    "english": "en",
    "spanish": "es",
    "french": "fr",
    "german": "de",
    "italian": "it",
    "portuguese": "pt",
    "dutch": "nl",
    "russian": "ru",
    "chinese": "zh",
    "japanese": "ja",
    "korean": "ko",
    "arabic": "ar",
}


def publisher_type(publisher: str | None) -> SourceType:
    if not publisher:
        return "other"
    return PUBLISHER_TYPES.get(publisher.strip().lower(), "other")


def _article_id(provider: str, provider_id: str | None, url: str) -> str:
    if provider_id:
        return f"{provider}:{provider_id}"
    return f"{provider}:{hashlib.sha256(url.encode()).hexdigest()[:16]}"


def from_finnhub(
    item: dict[str, Any],
    *,
    title_max: int,
    excerpt_max: int,
    entity: NewsEntity | None = None,
) -> NewsArticle | None:
    url = canonicalize_url(item.get("url"))
    if url is None:
        return None
    ts = item.get("datetime")
    published = datetime.fromtimestamp(int(ts), UTC) if ts else None
    publisher = item.get("source")
    return NewsArticle(
        article_id=_article_id("finnhub", str(item["id"]) if item.get("id") else None, url),
        canonical_url=url,
        title=sanitize_title(item.get("headline"), title_max),
        excerpt=sanitize_excerpt(item.get("summary"), excerpt_max),
        publisher=publisher,
        provider="finnhub",
        published_at=published,
        source_type=publisher_type(publisher),
        entities=[entity] if entity else [],
        topics=[item["category"]] if item.get("category") else [],
        countries=[],
    )


def from_gdelt(item: dict[str, Any], *, title_max: int, excerpt_max: int) -> NewsArticle | None:
    url = canonicalize_url(item.get("url"))
    if url is None:
        return None
    seen = item.get("seendate")  # "20261125T120000Z" — GDELT indexing time
    first_seen = None
    if seen:
        try:
            first_seen = datetime.strptime(seen, "%Y%m%dT%H%M%SZ").replace(tzinfo=UTC)
        except ValueError:
            first_seen = None
    domain = item.get("domain")
    raw_lang = (item.get("language") or "").lower()
    lang = _GDELT_LANG_TO_ISO.get(raw_lang, raw_lang or None)
    return NewsArticle(
        article_id=_article_id("gdelt", None, url),
        canonical_url=url,
        title=sanitize_title(item.get("title"), title_max),
        excerpt=None,  # GDELT artlist provides no summary; never fetch pages
        publisher=domain,
        provider="gdelt",
        language=lang,
        published_at=None,  # seendate is indexing time, not publication
        first_seen_at=first_seen,
        source_type=publisher_type(domain),
        topics=[item["theme"]] if item.get("theme") else [],
        countries=[item["sourcecountry"].upper()] if item.get("sourcecountry") else [],
    )


def from_rss(item: RssItem, *, title_max: int, excerpt_max: int) -> NewsArticle | None:
    url = canonicalize_url(item.link)
    if url is None:
        return None
    publisher = "European Central Bank" if item.institution == "ecb" else "Federal Reserve"
    return NewsArticle(
        article_id=_article_id(item.institution, item.guid or None, url),
        canonical_url=url,
        title=sanitize_title(item.title, title_max),
        excerpt=sanitize_excerpt(item.description, excerpt_max),
        publisher=publisher,
        provider=item.institution,
        published_at=item.published_at,
        source_type="official",
        topics=[item.item_type, item.feed],
    )
