"""Environment-driven settings (pydantic-settings)."""

from __future__ import annotations

from typing import Annotated, Literal

from pydantic import BeforeValidator, SecretStr
from pydantic_settings import BaseSettings, NoDecode, SettingsConfigDict

SERVER_SCOPE = "news:read"
SERVER_NAME = "financial-news-mcp"
EXAMPLE_SEC_USER_AGENT = "FinancialIntelligence contact@example.com"

# NoDecode: pydantic-settings would otherwise require JSON arrays in env vars.
CommaList = Annotated[
    list[str],
    NoDecode,
    BeforeValidator(
        lambda v: [s.strip() for s in v.split(",") if s.strip()] if isinstance(v, str) else v
    ),
]


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    app_env: Literal["development", "test", "production"] = "development"

    mcp_transport: Literal["stdio", "http"] = "stdio"
    mcp_host: str = "127.0.0.1"
    mcp_port: int = 8000
    mcp_allowed_hosts: CommaList = []
    mcp_allowed_origins: CommaList = []
    mcp_max_request_bytes: int = 1 * 1024 * 1024

    mcp_auth_enabled: bool = False
    mcp_auth_mode: Literal["oauth", "cloudflare_access", "token"] = "oauth"
    mcp_auth_token: SecretStr = SecretStr("")
    oauth_issuer_url: str = ""
    oauth_jwks_url: str = ""
    oauth_audience: str = ""
    mcp_resource_url: str = ""

    rate_limit_per_minute: int = 60
    max_concurrent_tool_calls: int = 8
    metrics_enabled: bool = False
    log_level: str = "INFO"

    # Providers (spec 3.7)
    finnhub_api_key: SecretStr = SecretStr("")
    fred_api_key: SecretStr = SecretStr("")
    news_gdelt_enabled: bool = True
    # SEC fair-access requires a real contact; the example value fails readiness
    news_sec_user_agent: str = EXAMPLE_SEC_USER_AGENT

    # Query rules (spec 3.4)
    news_max_results: int = 100
    news_default_results: int = 50
    news_lookback_days: int = 30
    news_filings_lookback_days: int = 90
    news_allowed_languages: CommaList = ["en", "es"]

    # Article index (stateless MVP)
    news_article_index_max: int = 10_000
    news_article_index_ttl_hours: float = 24.0

    # Sanitization
    news_excerpt_max_chars: int = 500
    news_title_max_chars: int = 300

    # Outbound HTTP
    news_request_timeout_seconds: float = 10.0
    news_finnhub_rate_limit_per_minute: int = 50
    news_sec_rate_limit_per_minute: int = 540  # < 10 req/s per SEC fair access
    news_gdelt_rate_limit_per_minute: int = 30
    news_fred_rate_limit_per_minute: int = 60
    news_ecb_rate_limit_per_minute: int = 30
    news_fed_rate_limit_per_minute: int = 30
    news_provider_max_retries: int = 3
    news_circuit_breaker_failures: int = 5
    news_circuit_breaker_cooldown_seconds: float = 60.0
    news_max_response_bytes: int = 20 * 1024 * 1024

    # Cache
    news_cache_enabled: bool = False
    news_redis_url: SecretStr = SecretStr("")
    news_ttl_article_seconds: float = 120.0
    news_ttl_calendar_seconds: float = 900.0
    news_ttl_cik_map_seconds: float = 86_400.0
    news_ttl_macro_seconds: float = 86_400.0
    news_ttl_rss_seconds: float = 300.0

    # Reserved for the deferred P1 persistent index (spec 3.5); unused in MVP
    news_database_url: str = ""


def load_settings() -> Settings:
    settings = Settings()
    if settings.app_env == "production" and settings.mcp_transport == "http":
        if not settings.mcp_auth_enabled:
            msg = (
                "Refusing to start: APP_ENV=production with HTTP transport "
                "requires MCP_AUTH_ENABLED=true"
            )
            raise ValueError(msg)
        if not settings.mcp_allowed_hosts:
            msg = (
                "Refusing to start: APP_ENV=production with HTTP transport "
                "requires MCP_ALLOWED_HOSTS (e.g. 'mcp.example.com') to be set"
            )
            raise ValueError(msg)
    return settings
