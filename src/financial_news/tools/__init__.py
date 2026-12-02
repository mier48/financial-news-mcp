"""MCP tool registration. All news_* tools are read-only and idempotent;
they reach external sources so open_world_hint=True."""

from __future__ import annotations

from datetime import date, datetime
from typing import Annotated, Literal

from mcp.server.mcpserver import MCPServer
from mcp.types import ToolAnnotations
from pydantic import Field

from financial_news.infrastructure.rate_limit import RateLimiter
from financial_news.infrastructure.tool_wrapper import execute_tool
from financial_news.models.common import ToolResponse
from financial_news.models.responses import (
    ArticleData,
    ArticlesData,
    CalendarData,
    ClusterData,
    ClusteredArticlesData,
    FilingsData,
    MacroData,
    RelatedAssetsData,
    SentimentData,
    UpdatesData,
)
from financial_news.services.news_service import NewsService

ANNOTATIONS = ToolAnnotations(
    read_only_hint=True,
    destructive_hint=False,
    idempotent_hint=True,
    open_world_hint=True,  # reaches external news sources
)

Institutions = Literal["ecb", "fed"]
SourceTypes = Literal["official", "news_agency", "editorial", "other"]
SortLit = Literal["date", "relevance"]


def register_tools(server: MCPServer[None], service: NewsService, limiter: RateLimiter) -> None:
    """Register all 13 news_* tools on the server."""

    @server.tool(
        name="news_get_latest",
        description=(
            "Recent articles from Finnhub general news (+GDELT when topics are "
            "given). This is a recent feed with no archive guarantee. A language filter "
            "requires a known language. Window capped by NEWS_LOOKBACK_DAYS (default 30d). "
            "Articles "
            "without a known published_at are excluded (reported in "
            "coverage.undated_excluded). limit default 50, max NEWS_MAX_RESULTS; "
            "cursor pagination. Sorted by published_at desc, article_id."
        ),
        title="Latest financial news",
        annotations=ANNOTATIONS,
        structured_output=True,
    )
    async def news_get_latest(
        since: Annotated[datetime, Field(description="ISO datetime, inclusive")],
        until: Annotated[datetime | None, Field(description="ISO datetime, inclusive")] = None,
        topics: Annotated[
            list[str] | None, Field(description="Free-text topics (GDELT query)", max_length=10)
        ] = None,
        languages: Annotated[
            list[str] | None, Field(description="ISO-639-1; must be within NEWS_ALLOWED_LANGUAGES")
        ] = None,
        limit: Annotated[int, Field(ge=1, le=100)] = 50,
        cursor: Annotated[str | None, Field()] = None,
    ) -> ToolResponse[ArticlesData]:
        return await execute_tool(  # type: ignore[return-value]
            "news_get_latest",
            limiter,
            lambda rid: service.get_latest(since, until, topics, languages, limit, cursor),
        )

    @server.tool(
        name="news_search",
        description=(
            "Free-text search over GDELT artlist (Finnhub is not searchable by "
            "query). sort 'date' (GDELT DateDesc) or 'relevance' (HybridRel). "
            "GDELT seendate is indexing time, not publication time — results "
            "carry published_at=null. Max 30-day window; cursor pagination."
        ),
        title="Search news",
        annotations=ANNOTATIONS,
        structured_output=True,
    )
    async def news_search(
        query: Annotated[str, Field(min_length=1, max_length=500)],
        start: Annotated[date, Field()],
        end: Annotated[date, Field()],
        source_types: Annotated[list[SourceTypes] | None, Field()] = None,
        languages: Annotated[list[str] | None, Field()] = None,
        sort: Annotated[SortLit, Field()] = "relevance",
        limit: Annotated[int, Field(ge=1, le=100)] = 50,
        cursor: Annotated[str | None, Field()] = None,
    ) -> ToolResponse[ArticlesData]:
        return await execute_tool(  # type: ignore[return-value]
            "news_search",
            limiter,
            lambda rid: service.search(
                query,
                start,
                end,
                [str(t) for t in source_types] if source_types else None,
                languages,
                sort,
                limit,
                cursor,
            ),
        )

    @server.tool(
        name="news_get_company_news",
        description=(
            "News for a company: Finnhub company-news (US symbols only) when "
            "symbol/instrument_id given, plus GDELT quoted-name search. Each "
            "article's entity carries association evidence: provider_tagged, "
            "explicit_mention or low_confidence (+uncertain for homonyms). "
            "Max 30-day window."
        ),
        title="Company news",
        annotations=ANNOTATIONS,
        structured_output=True,
    )
    async def news_get_company_news(
        company_name: Annotated[str, Field(min_length=1, max_length=200)],
        start: Annotated[date, Field()],
        end: Annotated[date, Field()],
        instrument_id: Annotated[str | None, Field(description="CC:SYMBOL:MIC")] = None,
        symbol: Annotated[str | None, Field()] = None,
        exchange_mic: Annotated[str | None, Field()] = None,
        cursor: Annotated[str | None, Field()] = None,
        limit: Annotated[int, Field(ge=1, le=100)] = 50,
    ) -> ToolResponse[ArticlesData]:
        return await execute_tool(  # type: ignore[return-value]
            "news_get_company_news",
            limiter,
            lambda rid: service.get_company_news(
                company_name, instrument_id, symbol, exchange_mic, start, end, cursor, limit
            ),
        )

    @server.tool(
        name="news_get_article",
        description=(
            "Fetch a previously indexed article (metadata, authorized excerpt, "
            "original URL). The in-process index only holds articles returned "
            "by other tools in this process (TTL 24h) — unknown/expired ids "
            "return NOT_FOUND."
        ),
        title="Get article",
        annotations=ANNOTATIONS,
        structured_output=True,
    )
    async def news_get_article(
        article_id: Annotated[str, Field(min_length=1, max_length=200)],
    ) -> ToolResponse[ArticleData]:
        return await execute_tool(  # type: ignore[return-value]
            "news_get_article",
            limiter,
            lambda rid: service.get_article(article_id),
        )

    @server.tool(
        name="news_get_company_filings",
        description=(
            "SEC EDGAR filings. issuer_id = 10-digit CIK, or a ticker resolved "
            "via company_tickers.json (resolution reported in warnings). "
            "Max 90-day window; form_types filter (e.g. 8-K, 10-Q); cursor "
            "pagination. source_url = Archives primary document; available_at = "
            "acceptanceDateTime."
        ),
        title="Company filings",
        annotations=ANNOTATIONS,
        structured_output=True,
    )
    async def news_get_company_filings(
        issuer_id: Annotated[str, Field(min_length=1, max_length=20)],
        start: Annotated[date, Field()],
        end: Annotated[date, Field()],
        form_types: Annotated[list[str] | None, Field(max_length=20)] = None,
        cursor: Annotated[str | None, Field()] = None,
        limit: Annotated[int, Field(ge=1, le=100)] = 50,
    ) -> ToolResponse[FilingsData]:
        return await execute_tool(  # type: ignore[return-value]
            "news_get_company_filings",
            limiter,
            lambda rid: service.get_company_filings(
                issuer_id, start, end, form_types, cursor, limit
            ),
        )

    @server.tool(
        name="news_get_sector_news",
        description=(
            "Sector news via GDELT. sector is an allowlisted GICS sector name "
            "(keyword/theme approximation — see warnings). region maps to the "
            "GDELT sourcecountry filter (source country, not event location). "
            "Max 30-day window."
        ),
        title="Sector news",
        annotations=ANNOTATIONS,
        structured_output=True,
    )
    async def news_get_sector_news(
        sector: Annotated[str, Field(min_length=1, max_length=60)],
        start: Annotated[date, Field()],
        end: Annotated[date, Field()],
        region: Annotated[
            str | None, Field(description="GDELT sourcecountry code, e.g. 'unitedstates'")
        ] = None,
        cursor: Annotated[str | None, Field()] = None,
        limit: Annotated[int, Field(ge=1, le=100)] = 50,
    ) -> ToolResponse[ClusteredArticlesData]:
        return await execute_tool(  # type: ignore[return-value]
            "news_get_sector_news",
            limiter,
            lambda rid: service.get_sector_news(sector, region, start, end, cursor, limit),
        )

    @server.tool(
        name="news_get_geopolitical_news",
        description=(
            "Geopolitical news via GDELT. topics ⊆ {conflict, sanctions, "
            "elections, trade, central_banks, energy_security}; countries "
            "filter on source country (ISO2 uppercase). Results clustered — "
            "syndicated copies are not independent confirmations. "
            "Max 30-day window."
        ),
        title="Geopolitical news",
        annotations=ANNOTATIONS,
        structured_output=True,
    )
    async def news_get_geopolitical_news(
        start: Annotated[date, Field()],
        end: Annotated[date, Field()],
        countries: Annotated[list[str] | None, Field(max_length=20)] = None,
        topics: Annotated[list[str] | None, Field(max_length=10)] = None,
        cursor: Annotated[str | None, Field()] = None,
        limit: Annotated[int, Field(ge=1, le=100)] = 50,
    ) -> ToolResponse[ClusteredArticlesData]:
        return await execute_tool(  # type: ignore[return-value]
            "news_get_geopolitical_news",
            limiter,
            lambda rid: service.get_geopolitical_news(countries, topics, start, end, cursor, limit),
        )

    @server.tool(
        name="news_get_economic_calendar",
        description=(
            "Economic release calendar: FRED releases/dates (US only; scheduled "
            "dates, FOMC placeholders excluded) merged with Finnhub /calendar/economic when "
            "entitled (actual/previous/estimate as given — consensus only if "
            "the provider supplies it; 403 recorded in coverage.unsupported). "
            "Status: scheduled|released|revised|cancelled|unknown. "
            "Max 90-day window."
        ),
        title="Economic calendar",
        annotations=ANNOTATIONS,
        structured_output=True,
    )
    async def news_get_economic_calendar(
        start: Annotated[date, Field()],
        end: Annotated[date, Field()],
        countries: Annotated[list[str] | None, Field(max_length=20)] = None,
        indicators: Annotated[list[str] | None, Field(max_length=30)] = None,
        cursor: Annotated[str | None, Field()] = None,
        limit: Annotated[int, Field(ge=1, le=100)] = 50,
    ) -> ToolResponse[CalendarData]:
        return await execute_tool(  # type: ignore[return-value]
            "news_get_economic_calendar",
            limiter,
            lambda rid: service.get_economic_calendar(
                start, end, countries, indicators, cursor, limit
            ),
        )

    @server.tool(
        name="news_get_central_bank_updates",
        description=(
            "Official ECB and Federal Reserve RSS items (press releases, "
            "monetary-policy decisions, speeches) filtered by date range. "
            "institutions ⊆ ['ecb','fed']. Max 30-day window."
        ),
        title="Central bank updates",
        annotations=ANNOTATIONS,
        structured_output=True,
    )
    async def news_get_central_bank_updates(
        institutions: Annotated[list[Institutions], Field(min_length=1, max_length=2)],
        start: Annotated[date, Field()],
        end: Annotated[date, Field()],
        cursor: Annotated[str | None, Field()] = None,
        limit: Annotated[int, Field(ge=1, le=100)] = 50,
    ) -> ToolResponse[UpdatesData]:
        return await execute_tool(  # type: ignore[return-value]
            "news_get_central_bank_updates",
            limiter,
            lambda rid: service.get_central_bank_updates(
                [str(i) for i in institutions], start, end, cursor, limit
            ),
        )

    @server.tool(
        name="news_get_macro_series",
        description=(
            "FRED observations for a series_id ([A-Za-z0-9_]{1,32}). "
            "vintage_date (YYYY-MM-DD) queries ALFRED "
            "realtime_start=realtime_end — only then is the series labeled "
            "point_in_time=true; otherwise it is the latest revision. "
            "FRED '.' values become null with missing_reason."
        ),
        title="Macro series",
        annotations=ANNOTATIONS,
        structured_output=True,
    )
    async def news_get_macro_series(
        series_id: Annotated[str, Field(min_length=1, max_length=32)],
        start: Annotated[date, Field()],
        end: Annotated[date, Field()],
        vintage_date: Annotated[str | None, Field(pattern=r"^\d{4}-\d{2}-\d{2}$")] = None,
    ) -> ToolResponse[MacroData]:
        return await execute_tool(  # type: ignore[return-value]
            "news_get_macro_series",
            limiter,
            lambda rid: service.get_macro_series(series_id, start, end, vintage_date),
        )

    @server.tool(
        name="news_get_event_cluster",
        description=(
            "All indexed articles of a dedup cluster: every source kept, "
            "sources_count vs independent_sources (syndicated copies are not "
            "independent confirmations), first_seen_at (in-process index only)."
        ),
        title="Event cluster",
        annotations=ANNOTATIONS,
        structured_output=True,
    )
    async def news_get_event_cluster(
        cluster_id: Annotated[str, Field(min_length=1, max_length=64)],
    ) -> ToolResponse[ClusterData]:
        return await execute_tool(  # type: ignore[return-value]
            "news_get_event_cluster",
            limiter,
            lambda rid: service.get_event_cluster(cluster_id),
        )

    @server.tool(
        name="news_get_news_sentiment",
        description=(
            "Local lexicon sentiment (lexicon-fin/1.1) over clauses mentioning the target "
            "in the headline or excerpt of an indexed article. "
            "target_entity must be mentioned, else label=not_mentioned and "
            "score=null. confidence is null — not calibrated. Sentiment is "
            "not price impact."
        ),
        title="News sentiment",
        annotations=ANNOTATIONS,
        structured_output=True,
    )
    async def news_get_news_sentiment(
        article_ids: Annotated[list[str], Field(min_length=1, max_length=50)],
        target_entity: Annotated[str, Field(min_length=1, max_length=120)],
    ) -> ToolResponse[SentimentData]:
        return await execute_tool(  # type: ignore[return-value]
            "news_get_news_sentiment",
            limiter,
            lambda rid: service.get_news_sentiment(article_ids, target_entity),
        )

    @server.tool(
        name="news_get_related_assets",
        description=(
            "Assets explicitly associated with an indexed article or cluster "
            "(provider tags / exact mentions with method and confidence). "
            "inferred is always empty: sector inference is not implemented and "
            "tickers are never assigned by fuzzy similarity. article_id XOR "
            "cluster_id."
        ),
        title="Related assets",
        annotations=ANNOTATIONS,
        structured_output=True,
    )
    async def news_get_related_assets(
        article_id: Annotated[str | None, Field()] = None,
        cluster_id: Annotated[str | None, Field()] = None,
    ) -> ToolResponse[RelatedAssetsData]:
        return await execute_tool(  # type: ignore[return-value]
            "news_get_related_assets",
            limiter,
            lambda rid: service.get_related_assets(article_id, cluster_id),
        )
