"""GDELT DOC 2.0 adapter (docs: https://blog.gdeltproject.org/gdelt-doc-2-0-api-debuts/).

``GET https://api.gdeltproject.org/api/v2/doc/doc`` with ``mode=artlist``,
``format=json``, ``startdatetime``/``enddatetime`` (UTC ``%Y%m%d%H%M%S``),
``maxrecords`` (<=250) and ``sort``. Source language, country and theme
are operators inside ``query``. ``seendate`` is when GDELT indexed the article, NOT the
publisher timestamp — articles carry ``first_seen_at`` semantics and
``published_at`` is left null (GDELT artlist does not return publication
timestamps)."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from financial_news.infrastructure.cache import Cache, cache_key
from financial_news.infrastructure.errors import AppError, ErrorCode
from financial_news.infrastructure.http import ProviderHttp
from financial_news.models.common import SourceRef, sanitize_url
from financial_news.providers.base import NewsProvider, ProviderResult

LANGUAGE_NAMES = {
    "en": "english",
    "es": "spanish",
    "fr": "french",
    "de": "german",
    "it": "italian",
    "pt": "portuguese",
    "nl": "dutch",
    "ru": "russian",
    "zh": "chinese",
    "ja": "japanese",
    "ko": "korean",
    "ar": "arabic",
}


class GdeltProvider(NewsProvider):
    name = "gdelt"
    capabilities = frozenset({"search_articles"})

    def __init__(self, http: ProviderHttp, cache: Cache, ttl_seconds: float) -> None:
        self._http = http
        self._cache = cache
        self._ttl_seconds = ttl_seconds

    async def search(
        self,
        query: str,
        start: datetime,
        end: datetime,
        *,
        max_records: int = 250,
        languages: list[str] | None = None,
        sourcecountry: str | None = None,
        theme: str | None = None,
        sort: str = "hybridrel",
    ) -> ProviderResult[list[dict[str, Any]]]:
        if sort not in ("datedesc", "hybridrel"):
            raise AppError(
                ErrorCode.INVALID_INPUT, f"GDELT sort must be datedesc|hybridrel, got {sort}"
            )
        terms = [query if theme is None else f"theme:{theme}"]
        if languages:
            operators = [
                f"sourcelang:{LANGUAGE_NAMES.get(code, code)}" for code in dict.fromkeys(languages)
            ]
            terms.append(operators[0] if len(operators) == 1 else f"({' OR '.join(operators)})")
        if sourcecountry:
            terms.append(f"sourcecountry:{''.join(sourcecountry.lower().split())}")
        params: dict[str, Any] = {
            "query": " ".join(terms),
            "mode": "artlist",
            "format": "json",
            "startdatetime": start.astimezone(UTC).strftime("%Y%m%d%H%M%S"),
            "enddatetime": end.astimezone(UTC).strftime("%Y%m%d%H%M%S"),
            "maxrecords": min(max_records, 250),
            "sort": sort,
        }
        key = cache_key("gdelt:artlist", params)
        cached = await self._cache.get(key)
        if cached is not None:
            return ProviderResult(cached["articles"], SourceRef.model_validate(cached["source"]))
        response = await self._http.get("/api/v2/doc/doc", params=params)
        source = SourceRef(
            provider=self.name, source_url=sanitize_url(str(response.url)), as_of=datetime.now(UTC)
        )
        try:
            data = response.json()
        except ValueError as exc:
            raise AppError(ErrorCode.UPSTREAM_UNAVAILABLE, "GDELT returned non-JSON data") from exc
        articles = data.get("articles", []) if isinstance(data, dict) else None
        if not isinstance(articles, list) or not all(isinstance(item, dict) for item in articles):
            raise AppError(ErrorCode.UPSTREAM_UNAVAILABLE, "GDELT returned an invalid article list")
        await self._cache.set(
            key, {"articles": articles, "source": source.model_dump(mode="json")}, self._ttl_seconds
        )
        return ProviderResult(articles, source)
