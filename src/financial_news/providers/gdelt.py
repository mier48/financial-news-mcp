"""GDELT DOC 2.0 adapter (docs: https://blog.gdeltproject.org/gdelt-doc-2-0-api-debuts/).

``GET https://api.gdeltproject.org/api/v2/doc/doc`` with ``mode=artlist``,
``format=json``, ``startdatetime``/``enddatetime`` (UTC ``%Y%m%d%H%M%S``),
``maxrecords`` (<=250), ``sourcelang``, ``sourcecountry``, ``sort`` and
optional ``theme``. ``seendate`` is when GDELT indexed the article, NOT the
publisher timestamp — articles carry ``first_seen_at`` semantics and
``published_at`` is left null (GDELT artlist does not return publication
timestamps)."""

from __future__ import annotations

from datetime import datetime
from typing import Any

from financial_news.infrastructure.errors import AppError, ErrorCode
from financial_news.infrastructure.http import ProviderHttp
from financial_news.models.common import SourceRef, sanitize_url
from financial_news.providers.base import NewsProvider, ProviderResult

_GDELT_LANG = {"en": "english", "es": "spanish"}


class GdeltProvider(NewsProvider):
    name = "gdelt"
    capabilities = frozenset({"search_articles"})

    def __init__(self, http: ProviderHttp) -> None:
        self._http = http

    async def search(
        self,
        query: str,
        start: datetime,
        end: datetime,
        *,
        max_records: int = 250,
        sourcelang: str | None = None,
        sourcecountry: str | None = None,
        theme: str | None = None,
        sort: str = "hybridrel",
    ) -> ProviderResult[list[dict[str, Any]]]:
        if sort not in ("datedesc", "hybridrel"):
            raise AppError(
                ErrorCode.INVALID_INPUT, f"GDELT sort must be datedesc|hybridrel, got {sort}"
            )
        q = query if theme is None else f"theme:{theme}"
        params: dict[str, Any] = {
            "query": q,
            "mode": "artlist",
            "format": "json",
            "startdatetime": start.strftime("%Y%m%d%H%M%S"),
            "enddatetime": end.strftime("%Y%m%d%H%M%S"),
            "maxrecords": min(max_records, 250),
            "sort": sort,
        }
        if sourcelang:
            params["sourcelang"] = _GDELT_LANG.get(sourcelang, sourcelang)
        if sourcecountry:
            params["sourcecountry"] = sourcecountry
        response = await self._http.get("/api/v2/doc/doc", params=params)
        source = SourceRef(provider=self.name, source_url=sanitize_url(str(response.url)))
        data = response.json()
        articles = data.get("articles", []) if isinstance(data, dict) else []
        return ProviderResult(articles, source)
