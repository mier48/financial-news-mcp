"""Provider adapters and their construction from settings."""

from __future__ import annotations

from typing import Any

from financial_news.config import Settings
from financial_news.infrastructure.cache import Cache
from financial_news.infrastructure.http import ProviderHttp, ProviderLimits
from financial_news.providers.edgar import SecEdgarProvider
from financial_news.providers.finnhub import FinnhubProvider
from financial_news.providers.fred import FredProvider
from financial_news.providers.gdelt import GdeltProvider
from financial_news.providers.rss import RssProvider


def build_providers(settings: Settings, cache: Cache) -> tuple[dict[str, Any], list[ProviderHttp]]:
    """Construct configured adapters and their HTTP clients (for shutdown)."""
    clients: list[ProviderHttp] = []

    def client(
        host: str, rpm: int, name: str, *, max_retries: int = settings.news_provider_max_retries
    ) -> ProviderHttp:
        c = ProviderHttp(
            name,
            ProviderLimits(
                host=host,
                requests_per_minute=rpm,
                timeout_seconds=settings.news_request_timeout_seconds,
                max_retries=max_retries,
                breaker_failures=settings.news_circuit_breaker_failures,
                breaker_cooldown_seconds=settings.news_circuit_breaker_cooldown_seconds,
                max_response_bytes=settings.news_max_response_bytes,
            ),
        )
        clients.append(c)
        return c

    providers: dict[str, Any] = {}
    if settings.finnhub_api_key.get_secret_value():
        providers["finnhub"] = FinnhubProvider(
            client("finnhub.io", settings.news_finnhub_rate_limit_per_minute, "finnhub"),
            settings.finnhub_api_key.get_secret_value(),
        )
    if settings.news_gdelt_enabled:
        providers["gdelt"] = GdeltProvider(
            client(
                "api.gdeltproject.org",
                settings.news_gdelt_rate_limit_per_minute,
                "gdelt",
                max_retries=0,
            ),
            cache,
            settings.news_ttl_article_seconds,
        )
    providers["sec_edgar"] = SecEdgarProvider(
        client("www.sec.gov", settings.news_sec_rate_limit_per_minute, "sec_edgar"),
        client("data.sec.gov", settings.news_sec_rate_limit_per_minute, "sec_edgar"),
        settings.news_sec_user_agent,
        cache,
        settings.news_ttl_cik_map_seconds,
    )
    if settings.fred_api_key.get_secret_value():
        providers["fred"] = FredProvider(
            client("api.stlouisfed.org", settings.news_fred_rate_limit_per_minute, "fred"),
            settings.fred_api_key.get_secret_value(),
        )
    providers["rss"] = RssProvider(
        client("www.ecb.europa.eu", settings.news_ecb_rate_limit_per_minute, "ecb"),
        client("www.federalreserve.gov", settings.news_fed_rate_limit_per_minute, "fed"),
    )
    return providers, clients
