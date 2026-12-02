from __future__ import annotations

import json
import pathlib
from typing import Any

import pytest
import respx
from mcp.server.mcpserver import MCPServer

from financial_news.config import Settings

FIXTURES = pathlib.Path(__file__).parent / "fixtures"


def load_fixture(name: str) -> Any:
    return json.loads(load_text(name))


def load_text(name: str) -> str:
    return (FIXTURES / name).read_text(encoding="utf-8")


@pytest.fixture()
def settings() -> Settings:
    return Settings(
        finnhub_api_key="fh-key",  # type: ignore[arg-type]
        fred_api_key="fred-key",  # type: ignore[arg-type]
        news_sec_user_agent="news-mcp-tests contact@test.org",
        rate_limit_per_minute=10_000,
        news_cache_enabled=False,
        news_finnhub_rate_limit_per_minute=10_000,
        news_sec_rate_limit_per_minute=10_000,
        news_gdelt_rate_limit_per_minute=10_000,
        news_fred_rate_limit_per_minute=10_000,
        news_ecb_rate_limit_per_minute=10_000,
        news_fed_rate_limit_per_minute=10_000,
        news_provider_max_retries=2,
        news_circuit_breaker_cooldown_seconds=0.05,
    )


@pytest.fixture()
def respx_router():
    """All provider HTTP is intercepted; unmatched requests fail the test."""
    with respx.mock(assert_all_called=False, assert_all_mocked=True) as router:
        yield router


class SessionClient:
    """Opens and closes a fresh MCP connection per call so the anyio
    task group always enters/exits inside the test's own task."""

    def __init__(self, server: MCPServer[None]) -> None:
        self._server = server

    async def call_tool(self, *args: Any, **kwargs: Any) -> Any:
        from mcp import Client

        async with Client(self._server) as c:
            return await c.call_tool(*args, **kwargs)

    async def list_tools(self) -> Any:
        from mcp import Client

        async with Client(self._server) as c:
            return await c.list_tools()


@pytest.fixture()
def client(settings: Settings) -> SessionClient:
    from financial_news.server import build_server

    server, _ = build_server(settings)
    return SessionClient(server)
