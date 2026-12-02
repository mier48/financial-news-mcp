"""Contract tests: tool names/annotations, outputSchema, error payload shape,
strict JSON serialization of results."""

from __future__ import annotations

import json

import httpx
import respx

from tests.conftest import SessionClient, load_fixture

EXPECTED_TOOLS = {
    "news_get_latest",
    "news_search",
    "news_get_company_news",
    "news_get_article",
    "news_get_company_filings",
    "news_get_sector_news",
    "news_get_geopolitical_news",
    "news_get_economic_calendar",
    "news_get_central_bank_updates",
    "news_get_macro_series",
    "news_get_event_cluster",
    "news_get_news_sentiment",
    "news_get_related_assets",
}


async def test_all_tools_registered_with_annotations(client: SessionClient) -> None:
    tools = await client.list_tools()
    names = {t.name for t in tools.tools}
    assert names == EXPECTED_TOOLS
    assert len(names) == 13
    for t in tools.tools:
        assert t.name.startswith("news_")
        a = t.annotations
        assert a is not None
        assert a.read_only_hint is True
        assert a.destructive_hint is False
        assert a.idempotent_hint is True
        assert a.open_world_hint is True  # external providers
        assert t.output_schema
        assert t.input_schema.get("type") == "object"


async def test_error_payload_shape(client: SessionClient) -> None:
    r = await client.call_tool("news_get_article", {"article_id": "nope:123"})
    assert r.is_error
    err = r.structured_content
    for key in ("code", "message", "retryable", "request_id"):
        assert key in err
    assert err["code"] == "NOT_FOUND"
    assert err["retryable"] is False
    json.dumps(err, allow_nan=False)


async def test_schema_violation_is_invalid_input(client: SessionClient) -> None:
    """SDK argument-validation failures are rewritten by StructuredErrorMCPServer
    into the INVALID_INPUT payload (field names only, no values)."""
    r = await client.call_tool("news_get_latest", {"since": "not-a-date", "limit": "x"})
    assert r.is_error
    err = r.structured_content
    assert err["code"] == "INVALID_INPUT"
    assert "fields" in err["details"]
    assert "not-a-date" not in json.dumps(err)


async def test_success_envelope_strict_json(
    client: SessionClient, respx_router: respx.MockRouter
) -> None:
    respx_router.get("https://finnhub.io/api/v1/news").mock(
        return_value=httpx.Response(200, json=load_fixture("finnhub_news.json"))
    )
    r = await client.call_tool("news_get_latest", {"since": "2026-11-20T00:00:00Z"})
    assert not r.is_error
    env = r.structured_content
    assert env["schema_version"] == "1.0"
    assert env["status"] == "ok"
    assert env["request_id"].startswith("req_")
    assert "retrieved_at" in env and "sources" in env
    json.dumps(env, allow_nan=False)


async def test_malicious_article_returned_as_inert_data(
    client: SessionClient, respx_router: respx.MockRouter
) -> None:
    """Spec 3.6: article content is data only — sanitized, untrusted marker set,
    never executable (javascript: URL articles are dropped, not returned)."""
    respx_router.get("https://finnhub.io/api/v1/news").mock(
        return_value=httpx.Response(200, json=load_fixture("finnhub_news.json"))
    )
    r = await client.call_tool("news_get_latest", {"since": "2026-11-20T00:00:00Z"})
    env = r.structured_content
    blob = json.dumps(env)
    assert "javascript:" not in blob
    for a in env["data"]["articles"]:
        assert a["untrusted_content"] is True
        assert "<script" not in a["title"]
        if a["excerpt"]:
            assert "<script" not in a["excerpt"]
