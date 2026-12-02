"""NewsService: tools -> adapters -> normalize -> dedup -> index -> envelope.

Query rules (spec 3.4): max 30d general / 90d filings ranges, default limit 50
max ``NEWS_MAX_RESULTS``, languages filtered against NEWS_ALLOWED_LANGUAGES,
stable sort (published_at desc, article_id), opaque cursor. Undated articles
never appear in ``news_get_latest`` (counted as ``undated_excluded``).
"""

from __future__ import annotations

import re
from collections.abc import Awaitable, Callable
from datetime import UTC, date, datetime, timedelta
from typing import Any, TypeVar

from financial_news.config import Settings
from financial_news.infrastructure.cache import Cache
from financial_news.infrastructure.errors import AppError, ErrorCode
from financial_news.models.common import (
    Pagination,
    SourceRef,
    ToolResponse,
    WarningItem,
    make_cursor,
    parse_cursor,
)
from financial_news.models.domain import (
    Coverage,
    EconomicEvent,
    FailedProvider,
    NewsArticle,
    SentimentAssessment,
)
from financial_news.providers.base import ProviderResult
from financial_news.providers.edgar import SecEdgarProvider
from financial_news.providers.finnhub import FinnhubProvider
from financial_news.providers.fred import FredProvider
from financial_news.providers.gdelt import GdeltProvider
from financial_news.providers.rss import RssProvider
from financial_news.services import normalizer
from financial_news.services.dedup import assign_clusters, cluster_stats
from financial_news.services.entities import is_likely_homonym, resolve_entity
from financial_news.services.index import ArticleIndex
from financial_news.services.sentiment import VERSION, assess

T = TypeVar("T")

# GDELT query building blocks (documented approximations, decisions.md)
SECTOR_QUERIES: dict[str, str] = {
    "technology": "(technology OR software OR semiconductor OR cloud)",
    "communication_services": '(media OR telecom OR streaming OR "social media")',
    "consumer_discretionary": "(retail OR consumer OR automotive OR travel)",
    "consumer_staples": "(food OR beverage OR household OR supermarket)",
    "energy": "(oil OR gas OR energy OR petroleum OR OPEC)",
    "financials": "(bank OR banks OR banking OR insurance OR financial)",
    "health_care": "(health OR pharma OR biotech OR vaccine OR hospital)",
    "industrials": "(industrial OR manufacturing OR aerospace OR defense)",
    "materials": "(mining OR metals OR chemicals OR steel)",
    "real_estate": '("real estate" OR property OR housing OR REIT)',
    "utilities": '(utilities OR electricity OR "power grid" OR "water utility")',
}

GEO_QUERIES: dict[str, str] = {
    "conflict": "(war OR conflict OR military OR attack OR ceasefire)",
    "sanctions": (
        '("economic sanctions" OR "trade sanctions" OR "imposed sanctions" '
        'OR "arms embargo" OR "export controls")'
    ),
    "elections": "(election OR elections OR referendum OR vote)",
    "trade": '(trade OR tariff OR tariffs OR WTO OR "trade war")',
    "central_banks": '("central bank" OR "interest rate" OR "monetary policy")',
    "energy_security": '("energy crisis" OR pipeline OR "gas supply" OR OPEC)',
}

# Finnhub company-news supports US symbols only (documented limitation)
_US_MICS = {"XNAS", "XNYS", "XASE", "ARCX", "XARC", "BATS", "XNASD"}
SERIES_ID_RE = re.compile(r"^[A-Za-z0-9_]{1,32}$")
DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
CIK_RE = re.compile(r"^\d{1,10}$")
FRED_FOMC_PRESS_RELEASE_ID = 101


class NewsService:
    def __init__(
        self,
        settings: Settings,
        index: ArticleIndex,
        cache: Cache,
        *,
        finnhub: FinnhubProvider | None = None,
        gdelt: GdeltProvider | None = None,
        edgar: SecEdgarProvider | None = None,
        fred: FredProvider | None = None,
        rss: RssProvider | None = None,
    ) -> None:
        self._s = settings
        self._index = index
        self._cache = cache
        self._finnhub = finnhub
        self._gdelt = gdelt
        self._edgar = edgar
        self._fred = fred
        self._rss = rss

    # ------------------------------------------------------------------ helpers

    def _warn(self, code: str, message: str) -> WarningItem:
        return WarningItem(code=code, message=message)

    def _check_range(self, start: date, end: date, max_days: int | None = None) -> None:
        if end < start:
            raise AppError(ErrorCode.INVALID_INPUT, "end must be >= start")
        if max_days is not None and (end - start).days > max_days:
            raise AppError(
                ErrorCode.INVALID_INPUT,
                f"Range exceeds the {max_days}-day limit; narrow the window",
            )

    def _check_languages(self, languages: list[str] | None) -> list[str] | None:
        if not languages:
            return None
        allowed = set(self._s.news_allowed_languages)
        bad = [lang for lang in languages if lang not in allowed]
        if bad:
            raise AppError(
                ErrorCode.INVALID_INPUT,
                f"Languages not allowed: {bad} (allowed: {sorted(allowed)})",
            )
        return languages

    async def _try(
        self,
        coverage: Coverage,
        provider: str,
        call: Callable[[], Awaitable[ProviderResult[T]]],
        sources: list[SourceRef],
    ) -> T | None:
        coverage.providers_queried.append(provider)
        try:
            result = await call()
        except AppError as err:
            coverage.providers_failed.append(
                FailedProvider(provider=provider, code=str(err.code), message=err.message)
            )
            return None
        sources.append(result.source)
        return result.data

    def _page(
        self,
        articles: list[NewsArticle],
        offset: int,
        limit: int,
        fp: dict[str, Any],
    ) -> tuple[list[NewsArticle], Pagination]:
        total = len(articles)
        page = articles[offset : offset + limit]
        has_more = offset + limit < total
        return page, Pagination(
            next_cursor=make_cursor(offset + limit, fp) if has_more else None,
            limit=limit,
            returned=len(page),
            has_more=has_more,
            total=total,
        )

    def _index_articles(self, articles: list[NewsArticle]) -> list[NewsArticle]:
        return [self._index.upsert(a) for a in articles]

    def _envelope(
        self,
        data: Any,
        coverage: Coverage,
        sources: list[SourceRef],
        warnings: list[WarningItem],
        pagination: Pagination | None = None,
        *,
        incomplete: bool = False,
    ) -> ToolResponse[Any]:
        coverage.as_of = datetime.now(UTC)
        return ToolResponse(
            status="partial" if coverage.providers_failed or incomplete else "ok",
            data=data,
            sources=sources,
            warnings=warnings,
            pagination=pagination,
        )

    def _sort(self, articles: list[NewsArticle]) -> list[NewsArticle]:
        return sorted(
            articles,
            key=lambda a: (
                a.published_at or datetime.min.replace(tzinfo=UTC),
                a.article_id,
            ),
            reverse=True,
        )

    # ---------------------------------------------------------------------- P0

    async def get_latest(
        self,
        since: datetime,
        until: datetime | None,
        topics: list[str] | None,
        languages: list[str] | None,
        limit: int,
        cursor: str | None,
    ) -> ToolResponse[Any]:
        fp = {"since": since, "until": until, "topics": topics, "languages": languages}
        offset = parse_cursor(cursor, fp) if cursor else 0
        self._check_languages(languages)
        if until and until < since:
            raise AppError(ErrorCode.INVALID_INPUT, "until must be >= since")
        if (
            min(until or datetime.now(UTC), datetime.now(UTC)) - since
        ).days > self._s.news_lookback_days:
            raise AppError(
                ErrorCode.INVALID_INPUT,
                f"Window exceeds NEWS_LOOKBACK_DAYS={self._s.news_lookback_days}",
            )
        coverage = Coverage()
        sources: list[SourceRef] = []
        warnings: list[WarningItem] = []
        raw: list[dict[str, Any]] = []
        if self._finnhub is not None:
            raw = await self._try(coverage, "finnhub", self._finnhub.latest_news, sources) or []
        else:
            coverage.unsupported.append("finnhub: FINNHUB_API_KEY not configured")
        if topics and self._gdelt is not None:
            terms = [f'"{topic}"' for topic in topics]
            query = terms[0] if len(terms) == 1 else f"({' OR '.join(terms)})"
            gd = self._gdelt
            gdelt = await self._try(
                coverage,
                "gdelt",
                lambda: gd.search(
                    query, since, until or datetime.now(UTC), languages=languages, sort="datedesc"
                ),
                sources,
            )
            for item in gdelt or []:
                a = normalizer.from_gdelt(
                    item,
                    title_max=self._s.news_title_max_chars,
                    excerpt_max=self._s.news_excerpt_max_chars,
                )
                if a:
                    raw.append({"__gdelt__": True, "article": a})

        articles: list[NewsArticle] = []
        undated = 0
        unknown_language = 0
        oldest: datetime | None = None
        for item in raw:
            if "__gdelt__" in item:
                a = item["article"]
            else:
                a = normalizer.from_finnhub(
                    item,
                    title_max=self._s.news_title_max_chars,
                    excerpt_max=self._s.news_excerpt_max_chars,
                )
            if a is None:
                warnings.append(self._warn("ARTICLE_DROPPED", "Article dropped: unusable URL"))
                continue
            if a.published_at is None:
                undated += 1  # never presented as "latest"
                continue
            oldest = min(oldest, a.published_at) if oldest else a.published_at
            if not (since <= a.published_at <= (until or datetime.now(UTC))):
                continue
            if languages and a.language not in languages:
                unknown_language += int(a.language is None)
                continue
            articles.append(a)
        if unknown_language:
            warnings.append(
                self._warn(
                    "LANGUAGE_NOT_VERIFIED",
                    f"{unknown_language} articles excluded because their language is unknown. "
                    "Use news_search for source-language searches.",
                )
            )
        historical_gap = oldest is None or oldest > since
        if historical_gap:
            warnings.append(
                self._warn(
                    "LATEST_WINDOW_INCOMPLETE",
                    "The latest news feed does not establish coverage for the full window. "
                    "Use news_search or news_get_company_news for dated searches.",
                )
            )
        coverage.undated_excluded = undated
        articles = self._index_articles(assign_clusters(self._sort(articles)))
        page, pagination = self._page(articles, offset, limit, fp)
        return self._envelope(
            {"articles": page, "coverage": coverage},
            coverage,
            sources,
            warnings,
            pagination,
            incomplete=bool(unknown_language or historical_gap),
        )

    async def search(
        self,
        query: str,
        start: date,
        end: date,
        source_types: list[str] | None,
        languages: list[str] | None,
        sort: str,
        limit: int,
        cursor: str | None,
    ) -> ToolResponse[Any]:
        fp = {
            "query": query,
            "start": start,
            "end": end,
            "source_types": source_types,
            "languages": languages,
            "sort": sort,
        }
        offset = parse_cursor(cursor, fp) if cursor else 0
        if not query.strip():
            raise AppError(ErrorCode.INVALID_INPUT, "query must not be empty")
        self._check_range(start, end, self._s.news_lookback_days)
        self._check_languages(languages)
        coverage = Coverage()
        sources: list[SourceRef] = []
        warnings: list[WarningItem] = []
        articles: list[NewsArticle] = []
        if self._gdelt is None:
            coverage.unsupported.append("gdelt: NEWS_GDELT_ENABLED=false")
        else:
            # Finnhub is not searchable by free-text (docs/data-providers.md)
            gdelt = self._gdelt
            data = await self._try(
                coverage,
                "gdelt",
                lambda: gdelt.search(
                    query,
                    datetime.combine(start, datetime.min.time(), tzinfo=UTC),
                    datetime.combine(end + timedelta(days=1), datetime.min.time(), tzinfo=UTC),
                    max_records=self._s.news_max_results,
                    languages=languages,
                    sort="datedesc" if sort == "date" else "hybridrel",
                ),
                sources,
            )
            for item in data or []:
                a = normalizer.from_gdelt(
                    item,
                    title_max=self._s.news_title_max_chars,
                    excerpt_max=self._s.news_excerpt_max_chars,
                )
                if a is None:
                    warnings.append(self._warn("ARTICLE_DROPPED", "Article dropped: unusable URL"))
                    continue
                if source_types and a.source_type not in source_types:
                    continue
                if languages and a.language not in languages:
                    continue
                articles.append(a)
        # Preserve provider relevance; for date sort GDELT only supplies indexing time.
        articles = self._index_articles(assign_clusters(articles))
        page, pagination = self._page(articles, offset, limit, fp)
        return self._envelope(
            {"articles": page, "coverage": coverage},
            coverage,
            sources,
            warnings,
            pagination,
        )

    async def get_company_news(
        self,
        company_name: str,
        instrument_id: str | None,
        symbol: str | None,
        exchange_mic: str | None,
        start: date,
        end: date,
        cursor: str | None,
        limit: int,
    ) -> ToolResponse[Any]:
        if not company_name.strip():
            raise AppError(ErrorCode.INVALID_INPUT, "company_name required")
        fp = {
            "company_name": company_name,
            "instrument_id": instrument_id,
            "symbol": symbol,
            "exchange_mic": exchange_mic,
            "start": start,
            "end": end,
        }
        offset = parse_cursor(cursor, fp) if cursor else 0
        self._check_range(start, end, self._s.news_lookback_days)
        if instrument_id:
            parts = instrument_id.split(":")
            if len(parts) != 3:
                raise AppError(ErrorCode.INVALID_INPUT, "instrument_id must be CC:SYMBOL:MIC")
            symbol = symbol or parts[1]
            exchange_mic = exchange_mic or parts[2]
        coverage = Coverage()
        sources: list[SourceRef] = []
        warnings: list[WarningItem] = []
        homonym = is_likely_homonym(company_name)
        if homonym:
            warnings.append(
                self._warn(
                    "HOMONYM_RISK",
                    f"'{company_name}' is a common word / lacks legal-suffix "
                    "context; associations may be uncertain",
                )
            )
        articles: list[NewsArticle] = []

        if self._finnhub is not None and symbol:
            if exchange_mic and exchange_mic.upper() not in _US_MICS:
                coverage.unsupported.append(
                    f"finnhub: company-news supports US symbols only (mic={exchange_mic})"
                )
            else:
                fh = self._finnhub
                assert fh is not None
                tagged = await self._try(
                    coverage,
                    "finnhub",
                    lambda: fh.company_news(symbol, start, end),
                    sources,
                )
                for item in tagged or []:
                    a = normalizer.from_finnhub(
                        item,
                        title_max=self._s.news_title_max_chars,
                        excerpt_max=self._s.news_excerpt_max_chars,
                        entity=resolve_entity(
                            company_name,
                            f"{item.get('headline', '')} {item.get('summary', '')}",
                            provider_tagged_symbol=symbol,
                            symbol=symbol,
                            exchange_mic=exchange_mic,
                            instrument_id=instrument_id,
                        ),
                    )
                    if a:
                        articles.append(a)
        elif self._finnhub is None:
            coverage.unsupported.append("finnhub: FINNHUB_API_KEY not configured")

        if self._gdelt is not None:
            gd = self._gdelt
            data = await self._try(
                coverage,
                "gdelt",
                lambda: gd.search(
                    f'"{company_name}"',
                    datetime.combine(start, datetime.min.time(), tzinfo=UTC),
                    datetime.combine(end + timedelta(days=1), datetime.min.time(), tzinfo=UTC),
                    max_records=self._s.news_max_results,
                ),
                sources,
            )
            for item in data or []:
                a = normalizer.from_gdelt(
                    item,
                    title_max=self._s.news_title_max_chars,
                    excerpt_max=self._s.news_excerpt_max_chars,
                )
                if a:
                    a.entities.append(
                        resolve_entity(
                            company_name,
                            a.title,
                            symbol=symbol,
                            exchange_mic=exchange_mic,
                            instrument_id=instrument_id,
                        )
                    )
                    articles.append(a)
        else:
            coverage.unsupported.append("gdelt: NEWS_GDELT_ENABLED=false")

        articles = self._index_articles(assign_clusters(self._sort(articles)))
        page, pagination = self._page(articles, offset, limit, fp)
        return self._envelope(
            {"articles": page, "coverage": coverage},
            coverage,
            sources,
            warnings,
            pagination,
        )

    async def get_article(self, article_id: str) -> ToolResponse[Any]:
        article = self._index.get(article_id)
        if article is None:
            raise AppError(
                ErrorCode.NOT_FOUND,
                f"Article '{article_id}' not in the in-process index. The index "
                f"holds only articles returned by previous calls in this "
                f"process (TTL {self._s.news_article_index_ttl_hours}h, "
                "reset on restart). Fetch it again via news_get_latest or "
                "news_search.",
            )
        return self._envelope({"article": article}, Coverage(), [], [])

    async def get_company_filings(
        self,
        issuer_id: str,
        start: date,
        end: date,
        form_types: list[str] | None,
        cursor: str | None,
        limit: int,
    ) -> ToolResponse[Any]:
        fp = {"issuer_id": issuer_id, "start": start, "end": end, "form_types": form_types}
        offset = parse_cursor(cursor, fp) if cursor else 0
        self._check_range(start, end, self._s.news_filings_lookback_days)
        if self._edgar is None:
            raise AppError(
                ErrorCode.DATA_NOT_ENTITLED,
                "SEC EDGAR not configured (NEWS_SEC_USER_AGENT with a real contact is required)",
            )
        warnings: list[WarningItem] = []
        cik: int
        if CIK_RE.fullmatch(issuer_id.strip()):
            cik = int(issuer_id)
        else:
            resolved = await self._edgar.resolve_ticker(issuer_id)
            if resolved is None:
                raise AppError(
                    ErrorCode.NOT_FOUND,
                    f"'{issuer_id}' is not a CIK and could not be resolved to a "
                    "ticker via company_tickers.json",
                )
            cik, title, stale = resolved
            if stale:
                warnings.append(
                    self._warn(
                        "SEC_TICKER_MAP_STALE",
                        "Ticker resolved from a cached SEC map after a refresh failed",
                    )
                )
            warnings.append(
                self._warn(
                    "TICKER_RESOLVED",
                    f"'{issuer_id}' resolved via company_tickers.json to CIK {cik:010d} ({title})",
                )
            )
        coverage = Coverage()
        coverage.providers_queried.append("sec_edgar")
        result = await self._edgar.get_filings(cik, start, end, form_types)
        sources = [result.source]
        filings = result.data
        total = len(filings)
        page = filings[offset : offset + limit]
        has_more = offset + limit < total
        return self._envelope(
            {"filings": page, "issuer_id": f"{cik:010d}", "coverage": coverage},
            coverage,
            sources,
            warnings,
            Pagination(
                next_cursor=make_cursor(offset + limit, fp) if has_more else None,
                limit=limit,
                returned=len(page),
                has_more=has_more,
                total=total,
            ),
        )

    # ---------------------------------------------------------------------- P1

    async def get_sector_news(
        self,
        sector: str,
        region: str | None,
        start: date,
        end: date,
        cursor: str | None,
        limit: int,
    ) -> ToolResponse[Any]:
        key = sector.strip().lower().replace(" ", "_").replace("-", "_")
        query = SECTOR_QUERIES.get(key)
        if query is None:
            raise AppError(
                ErrorCode.INVALID_INPUT,
                f"Unknown sector '{sector}'; allowed: {sorted(SECTOR_QUERIES)}",
            )
        return await self._gdelt_query(
            query,
            start,
            end,
            region,
            cursor,
            limit,
            fp_extra={"sector": key},
            approx_warning=(
                "SECTOR_KEYWORDS_APPROXIMATION: sector filter is an allowlisted "
                "GICS keyword query, not an authoritative classification"
            ),
        )

    async def get_geopolitical_news(
        self,
        countries: list[str] | None,
        topics: list[str] | None,
        start: date,
        end: date,
        cursor: str | None,
        limit: int,
    ) -> ToolResponse[Any]:
        parts: list[str] = []
        for t in topics or []:
            q = GEO_QUERIES.get(t.strip().lower())
            if q is None:
                raise AppError(
                    ErrorCode.INVALID_INPUT,
                    f"Unknown topic '{t}'; allowed: {sorted(GEO_QUERIES)}",
                )
            parts.append(q[1:-1])
        query = f"({' OR '.join(parts)})" if parts else "(geopolitics OR sanctions OR election)"
        return await self._gdelt_query(
            query,
            start,
            end,
            None,
            cursor,
            limit,
            fp_extra={"countries": countries, "topics": topics},
            country_filter=[c.upper() for c in countries] if countries else None,
        )

    async def _gdelt_query(
        self,
        query: str,
        start: date,
        end: date,
        region: str | None,
        cursor: str | None,
        limit: int,
        *,
        fp_extra: dict[str, Any],
        approx_warning: str | None = None,
        country_filter: list[str] | None = None,
    ) -> ToolResponse[Any]:
        fp = {"query": query, "start": start, "end": end, **fp_extra}
        offset = parse_cursor(cursor, fp) if cursor else 0
        self._check_range(start, end, self._s.news_lookback_days)
        coverage = Coverage()
        sources: list[SourceRef] = []
        warnings: list[WarningItem] = []
        if approx_warning:
            warnings.append(self._warn(approx_warning.split(":")[0], approx_warning))
        if region:
            warnings.append(
                self._warn(
                    "REGION_APPROXIMATION",
                    f"region '{region}' maps to GDELT sourcecountry filter (source "
                    "country, not event location)",
                )
            )
        articles: list[NewsArticle] = []
        if self._gdelt is None:
            coverage.unsupported.append("gdelt: NEWS_GDELT_ENABLED=false")
        else:
            gd = self._gdelt
            data = await self._try(
                coverage,
                "gdelt",
                lambda: gd.search(
                    query,
                    datetime.combine(start, datetime.min.time(), tzinfo=UTC),
                    datetime.combine(end + timedelta(days=1), datetime.min.time(), tzinfo=UTC),
                    max_records=self._s.news_max_results,
                    sourcecountry=region,
                    sort="datedesc",
                ),
                sources,
            )
            for item in data or []:
                a = normalizer.from_gdelt(
                    item,
                    title_max=self._s.news_title_max_chars,
                    excerpt_max=self._s.news_excerpt_max_chars,
                )
                if a is None:
                    continue
                if (
                    country_filter
                    and a.countries
                    and not any(c in country_filter for c in a.countries)
                ):
                    continue
                articles.append(a)
        articles = self._index_articles(assign_clusters(self._sort(articles)))
        cluster_ids = dict.fromkeys(a.cluster_id for a in articles if a.cluster_id)
        clusters = []
        for cluster_id in cluster_ids:
            members = self._index.cluster(cluster_id)
            _, independent = cluster_stats(members)
            clusters.append(
                {"cluster_id": cluster_id, "size": len(members), "independent_sources": independent}
            )
        page, pagination = self._page(articles, offset, limit, fp)
        return self._envelope(
            {"articles": page, "clusters": clusters, "coverage": coverage},
            coverage,
            sources,
            warnings,
            pagination,
        )

    async def get_economic_calendar(
        self,
        start: date,
        end: date,
        countries: list[str] | None,
        indicators: list[str] | None,
        cursor: str | None,
        limit: int,
    ) -> ToolResponse[Any]:
        fp = {"start": start, "end": end, "countries": countries, "indicators": indicators}
        offset = parse_cursor(cursor, fp) if cursor else 0
        self._check_range(start, end, self._s.news_filings_lookback_days)
        coverage = Coverage()
        sources: list[SourceRef] = []
        warnings: list[WarningItem] = []
        wanted = {c.upper() for c in countries} if countries else None
        if wanted and wanted != {"US"}:
            coverage.unsupported.append(
                "fred: economic calendar covers US releases only; other "
                f"countries unsupported: {sorted(wanted - {'US'})}"
            )
        today = date.today()
        events: list[EconomicEvent] = []
        if wanted is None or "US" in wanted:
            if self._fred is not None:
                coverage.unsupported.append(
                    "fred: FOMC press release dates are excluded because this series lists daily "
                    "data dates. See https://www.federalreserve.gov/monetarypolicy/fomccalendars.htm"
                )
                fred = self._fred
                rows = await self._try(
                    coverage,
                    "fred",
                    lambda: fred.release_dates(start, end),
                    sources,
                )
                for r in rows or []:
                    if int(r["release_id"]) == FRED_FOMC_PRESS_RELEASE_ID:
                        continue
                    d = date.fromisoformat(r["date"])
                    scheduled_at = datetime.combine(d, datetime.min.time(), tzinfo=UTC)
                    events.append(
                        EconomicEvent(
                            event_id=f"fred:release:{r['release_id']}:{r['date']}",
                            country="US",
                            indicator=r.get("release_name", ""),
                            scheduled_at=scheduled_at,
                            status="unknown" if d <= today else "scheduled",
                            provider="fred",
                            source_url=f"https://fred.stlouisfed.org/release?rid={r['release_id']}",
                        )
                    )
            else:
                coverage.unsupported.append("fred: FRED_API_KEY not configured")
            if self._finnhub is not None:
                try:
                    data = await self._finnhub.economic_calendar(start, end)
                    sources.append(data.source)
                    coverage.providers_queried.append("finnhub")
                    for e in data.data:
                        time_raw = e.get("time")
                        events.append(
                            EconomicEvent(
                                event_id=f"finnhub:{e.get('event')}:{time_raw}",
                                country=e.get("country"),
                                indicator=e.get("event", ""),
                                scheduled_at=datetime.fromisoformat(
                                    str(time_raw).replace("Z", "+00:00")
                                )
                                if time_raw
                                else None,
                                actual=e.get("actual"),
                                previous=e.get("prev"),
                                consensus=e.get("estimate"),  # only if supplied
                                unit=e.get("unit"),
                                status=("released" if e.get("actual") is not None else "scheduled"),
                                provider="finnhub",
                            )
                        )
                except AppError as err:
                    if err.code == ErrorCode.DATA_NOT_ENTITLED:
                        # entitlement gap is coverage information, not an error
                        coverage.unsupported.append(
                            "finnhub: /calendar/economic not entitled (403)"
                        )
                    else:
                        coverage.providers_failed.append(
                            FailedProvider(
                                provider="finnhub", code=str(err.code), message=err.message
                            )
                        )
        ind_wanted = {i.lower() for i in indicators} if indicators else None
        if ind_wanted:
            events = [e for e in events if e.indicator.lower() in ind_wanted]
        events.sort(key=lambda e: (e.scheduled_at or datetime.max.replace(tzinfo=UTC), e.event_id))
        total = len(events)
        page = events[offset : offset + limit]
        has_more = offset + limit < total
        return self._envelope(
            {"events": page, "coverage": coverage},
            coverage,
            sources,
            warnings,
            Pagination(
                next_cursor=make_cursor(offset + limit, fp) if has_more else None,
                limit=limit,
                returned=len(page),
                has_more=has_more,
                total=total,
            ),
        )

    async def get_central_bank_updates(
        self,
        institutions: list[str],
        start: date,
        end: date,
        cursor: str | None,
        limit: int,
    ) -> ToolResponse[Any]:
        bad = [i for i in institutions if i not in ("ecb", "fed")]
        if bad:
            raise AppError(
                ErrorCode.INVALID_INPUT,
                f"Unknown institutions {bad}; allowed: ['ecb', 'fed']",
            )
        fp = {"institutions": institutions, "start": start, "end": end}
        offset = parse_cursor(cursor, fp) if cursor else 0
        self._check_range(start, end, self._s.news_lookback_days)
        if self._rss is None:
            raise AppError(ErrorCode.DATA_NOT_ENTITLED, "Central-bank feeds not configured")
        coverage = Coverage()
        sources: list[SourceRef] = []
        articles: list[NewsArticle] = []
        for inst in institutions:
            if f"{inst}_updates" not in self._rss.capabilities:
                coverage.unsupported.append(f"{inst}: feed not configured")
                continue
            rss = self._rss
            assert rss is not None
            items = await self._try(coverage, inst, lambda i=inst, r=rss: r.fetch(i), sources)
            for item in items or []:
                if item.published_at and not (start <= item.published_at.date() <= end):
                    continue
                a = normalizer.from_rss(
                    item,
                    title_max=self._s.news_title_max_chars,
                    excerpt_max=self._s.news_excerpt_max_chars,
                )
                if a:
                    articles.append(a)
        articles = self._index_articles(assign_clusters(self._sort(articles)))
        page, pagination = self._page(articles, offset, limit, fp)
        return self._envelope(
            {"updates": page, "coverage": coverage},
            coverage,
            sources,
            [],
            pagination,
        )

    async def get_macro_series(
        self,
        series_id: str,
        start: date,
        end: date,
        vintage_date: str | None,
    ) -> ToolResponse[Any]:
        if not SERIES_ID_RE.fullmatch(series_id):
            raise AppError(
                ErrorCode.INVALID_INPUT,
                f"Invalid series_id '{series_id}' (expected [A-Za-z0-9_]{{1,32}})",
            )
        self._check_range(start, end)
        if vintage_date is not None and not DATE_RE.fullmatch(vintage_date):
            raise AppError(ErrorCode.INVALID_INPUT, "vintage_date must be YYYY-MM-DD")
        if self._fred is None:
            raise AppError(
                ErrorCode.DATA_NOT_ENTITLED,
                "FRED not configured (FRED_API_KEY missing)",
            )
        result = await self._fred.observations(series_id, start, end, vintage_date)
        warnings = [
            self._warn(
                "LATEST_REVISION" if not vintage_date else "POINT_IN_TIME",
                (
                    "Latest revision; not a point-in-time snapshot"
                    if not vintage_date
                    else f"ALFRED vintage {vintage_date} (realtime window)"
                ),
            )
        ]
        return self._envelope({"series": result.data}, Coverage(), [result.source], warnings)

    async def get_event_cluster(self, cluster_id: str) -> ToolResponse[Any]:
        members = self._index.cluster(cluster_id)
        if not members:
            raise AppError(
                ErrorCode.NOT_FOUND,
                f"Cluster '{cluster_id}' not in the in-process index (articles "
                "are indexed when returned by other tools; TTL "
                f"{self._s.news_article_index_ttl_hours}h, reset on restart)",
            )
        total, independent = cluster_stats(members)
        first_seen = min((m.first_seen_at for m in members if m.first_seen_at), default=None)
        return self._envelope(
            {
                "cluster_id": cluster_id,
                "articles": members,
                "sources_count": total,
                "independent_sources": independent,
                "first_seen_at": first_seen,
                "corroboration_note": (
                    "Syndicated copies of the same agency story do not count as "
                    "independent confirmation"
                ),
            },
            Coverage(),
            [],
            [],
        )

    # ---------------------------------------------------------------------- P2

    async def get_news_sentiment(
        self, article_ids: list[str], target_entity: str
    ) -> ToolResponse[Any]:
        if not target_entity.strip():
            raise AppError(ErrorCode.INVALID_INPUT, "target_entity required")
        missing: list[str] = []
        out: list[SentimentAssessment] = []
        for aid in article_ids:
            article = self._index.get(aid)
            if article is None:
                missing.append(aid)
                continue
            out.append(assess(article, target_entity))
        warnings = []
        if missing:
            warnings.append(
                self._warn(
                    "ARTICLES_NOT_INDEXED",
                    f"{len(missing)} article_id(s) not in the in-process index: {missing}",
                )
            )
        return self._envelope(
            {
                "assessments": out,
                "methodology": {
                    "version": VERSION,
                    "assumptions": [
                        "score=(pos-neg)/(pos+neg) over clauses mentioning the target",
                        "negation window=3 words",
                        "confidence=null (not calibrated)",
                    ],
                },
            },
            Coverage(),
            [],
            warnings,
        )

    async def get_related_assets(
        self, article_id: str | None, cluster_id: str | None
    ) -> ToolResponse[Any]:
        if (article_id is None) == (cluster_id is None):
            raise AppError(
                ErrorCode.INVALID_INPUT,
                "Exactly one of article_id or cluster_id is required",
            )
        articles = (
            [self._index.get(article_id)] if article_id else self._index.cluster(cluster_id)  # type: ignore[arg-type]
        )
        articles = [a for a in articles if a is not None]
        if not articles:
            raise AppError(
                ErrorCode.NOT_FOUND,
                "Not in the in-process index (fetch via a list tool first)",
            )
        explicit: list[dict[str, Any]] = []
        seen: set[str] = set()
        for a in articles:
            for e in a.entities:
                if e.association_method == "low_confidence":
                    continue
                key = e.instrument_id or e.symbol or e.name
                if key in seen:
                    continue
                seen.add(key)
                explicit.append(
                    {
                        "name": e.name,
                        "symbol": e.symbol,
                        "exchange_mic": e.exchange_mic,
                        "instrument_id": e.instrument_id,
                        "association_method": e.association_method,
                        "match_confidence": e.match_confidence,
                        "uncertain": e.uncertain,
                        "article_id": a.article_id,
                    }
                )
        return self._envelope(
            {
                "explicit": explicit,
                "inferred": [],
                "note": (
                    "Sector-based inference is not implemented; entities are "
                    "only explicit provider tags or exact mentions — no fuzzy "
                    "ticker assignment"
                ),
            },
            Coverage(),
            [],
            [],
        )
