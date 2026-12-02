"""Opt-in live tests: skipped unless RUN_LIVE_TESTS=1 and keys are set."""

from __future__ import annotations

import os

import pytest

from financial_news.config import Settings
from financial_news.server import build_server

pytestmark = pytest.mark.live

RUN = os.environ.get("RUN_LIVE_TESTS") == "1"


@pytest.mark.skipif(not RUN or not os.environ.get("FINNHUB_API_KEY"), reason="live")
async def test_live_latest() -> None:
    from datetime import UTC, datetime, timedelta

    from mcp import Client

    settings = Settings(
        news_sec_user_agent=os.environ.get("NEWS_SEC_USER_AGENT", "live-tests contact@example.org")
    )
    server, _ = build_server(settings)
    async with Client(server) as c:
        r = await c.call_tool(
            "news_get_latest",
            {"since": (datetime.now(UTC) - timedelta(days=2)).isoformat(), "limit": 5},
        )
        assert not r.is_error
        assert "articles" in r.structured_content["data"]


@pytest.mark.skipif(not RUN, reason="live — GDELT needs no key")
async def test_live_gdelt_search() -> None:
    from mcp import Client

    settings = Settings(
        news_sec_user_agent=os.environ.get("NEWS_SEC_USER_AGENT", "live-tests contact@example.org")
    )
    server, _ = build_server(settings)
    async with Client(server) as c:
        r = await c.call_tool(
            "news_search",
            {"query": "federal reserve", "start": "2026-11-25", "end": "2026-11-28"},
        )
        assert not r.is_error


@pytest.mark.skipif(not RUN, reason="live — EDGAR needs no key, only UA")
async def test_live_edgar_filings() -> None:
    from mcp import Client

    settings = Settings(
        news_sec_user_agent=os.environ.get("NEWS_SEC_USER_AGENT", "live-tests contact@example.org")
    )
    server, _ = build_server(settings)
    async with Client(server) as c:
        r = await c.call_tool(
            "news_get_company_filings",
            {"issuer_id": "0000320193", "start": "2026-10-01", "end": "2026-12-31"},
        )
        assert not r.is_error
        assert r.structured_content["data"]["filings"]
