"""Finnhub adapter (docs: https://finnhub.io/docs/api).

Endpoints used (base https://finnhub.io/api/v1, key via ``X-Finnhub-Token``):
- ``GET /news?category=general``           -> latest general news
- ``GET /company-news?symbol&from&to``     -> company news (US symbols)
- ``GET /calendar/economic?from&to``       -> economic calendar (plan-gated; 403
  -> DATA_NOT_ENTITLED, recorded as coverage, never an error to the user)

Finnhub news is not searchable by free-text query — ``news_search`` is served
by GDELT instead (documented in docs/data-providers.md).
"""

from __future__ import annotations

from datetime import date
from typing import Any

from financial_news.infrastructure.errors import AppError, ErrorCode
from financial_news.infrastructure.http import ProviderHttp
from financial_news.models.common import SourceRef, sanitize_url
from financial_news.providers.base import NewsProvider, ProviderResult


class FinnhubProvider(NewsProvider):
    name = "finnhub"
    capabilities = frozenset({"latest_news", "company_news", "economic_calendar"})

    def __init__(self, http: ProviderHttp, api_key: str) -> None:
        self._http = http
        self._key = api_key

    async def _get(self, path: str, params: dict[str, Any]) -> tuple[Any, SourceRef]:
        response = await self._http.get(
            f"/api/v1{path}", params=params, headers={"X-Finnhub-Token": self._key}
        )
        url = sanitize_url(str(response.url))
        return response.json(), SourceRef(provider=self.name, source_url=url)

    async def latest_news(self, category: str = "general") -> ProviderResult[list[dict[str, Any]]]:
        data, source = await self._get("/news", {"category": category})
        if not isinstance(data, list):
            raise AppError(ErrorCode.UPSTREAM_UNAVAILABLE, "Finnhub: unexpected /news payload")
        return ProviderResult(data, source)

    async def company_news(
        self, symbol: str, start: date, end: date
    ) -> ProviderResult[list[dict[str, Any]]]:
        data, source = await self._get(
            "/company-news",
            {"symbol": symbol, "from": start.isoformat(), "to": end.isoformat()},
        )
        if not isinstance(data, list):
            raise AppError(
                ErrorCode.UPSTREAM_UNAVAILABLE, "Finnhub: unexpected /company-news payload"
            )
        return ProviderResult(data, source)

    async def economic_calendar(
        self, start: date, end: date
    ) -> ProviderResult[list[dict[str, Any]]]:
        data, source = await self._get(
            "/calendar/economic",
            {"from": start.isoformat(), "to": end.isoformat()},
        )
        events = data.get("economicCalendar", []) if isinstance(data, dict) else []
        return ProviderResult(events, source)
