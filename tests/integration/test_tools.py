"""Integration tests: every tool through the in-process MCP client with
respx-mocked provider HTTP (fixtures shaped from official docs)."""

from __future__ import annotations

import httpx
import respx

from financial_news.config import Settings
from financial_news.server import build_server
from tests.conftest import SessionClient, load_fixture, load_text

FINNHUB = "https://finnhub.io"
GDELT = "https://api.gdeltproject.org"
SEC_WWW = "https://www.sec.gov"
SEC_DATA = "https://data.sec.gov"
FRED = "https://api.stlouisfed.org"
ECB = "https://www.ecb.europa.eu"
FED = "https://www.federalreserve.gov"

SINCE = "2026-11-20T00:00:00Z"
UNTIL = "2026-12-01T00:00:00Z"
START = "2026-11-01"
END = "2026-12-01"


def _finnhub_news(router: respx.MockRouter) -> None:
    router.get(f"{FINNHUB}/api/v1/news").mock(
        return_value=httpx.Response(200, json=load_fixture("finnhub_news.json"))
    )


def _gdelt(router: respx.MockRouter, status: int = 200) -> None:
    router.get(f"{GDELT}/api/v2/doc/doc").mock(
        return_value=httpx.Response(status, json=load_fixture("gdelt_artlist.json"))
    )


def _ecb_feeds(router: respx.MockRouter, xml: str | None = None) -> None:
    for path in ("/rss/press.html", "/rss/statpress.html", "/rss/blog.html"):
        router.get(f"{ECB}{path}").mock(
            return_value=httpx.Response(200, text=xml or load_text("ecb_press.xml"))
        )


def _fed_feeds(router: respx.MockRouter) -> None:
    for path in ("/feeds/press_all.xml", "/feeds/press_monetary.xml", "/feeds/speeches.xml"):
        router.get(f"{FED}{path}").mock(
            return_value=httpx.Response(200, text=load_text("fed_press.xml"))
        )


# ---------------------------------------------------------------------- P0


async def test_get_latest(client: SessionClient, respx_router: respx.MockRouter) -> None:
    _finnhub_news(respx_router)
    r = await client.call_tool("news_get_latest", {"since": SINCE, "until": UNTIL, "limit": 10})
    assert not r.is_error
    d = r.structured_content["data"]
    arts = d["articles"]
    # undated + javascript-url articles excluded
    ids = {a["article_id"] for a in arts}
    assert "finnhub:7001" in ids and "finnhub:7002" in ids
    assert len(ids) == 2
    cov = d["coverage"]
    assert cov["undated_excluded"] == 1
    # same story clustered together; canonical url strips utm
    a1 = next(a for a in arts if a["article_id"] == "finnhub:7001")
    a2 = next(a for a in arts if a["article_id"] == "finnhub:7002")
    assert a1["cluster_id"] == a2["cluster_id"]
    assert "utm_source" not in a1["canonical_url"]
    assert a1["source_type"] == "news_agency"
    assert a1["untrusted_content"] is True


async def test_latest_without_language_metadata_is_partial(
    client: SessionClient, respx_router: respx.MockRouter
) -> None:
    _finnhub_news(respx_router)
    r = await client.call_tool(
        "news_get_latest", {"since": SINCE, "until": UNTIL, "languages": ["es"]}
    )
    env = r.structured_content
    assert not r.is_error and env["status"] == "partial"
    assert env["data"]["articles"] == []
    assert {"LANGUAGE_NOT_VERIFIED", "LATEST_WINDOW_INCOMPLETE"} <= {
        warning["code"] for warning in env["warnings"]
    }


async def test_get_latest_window_cap(client: SessionClient) -> None:
    r = await client.call_tool("news_get_latest", {"since": "2020-01-01T00:00:00Z"})
    assert r.is_error and r.structured_content["code"] == "INVALID_INPUT"


async def test_search_gdelt(client: SessionClient, respx_router: respx.MockRouter) -> None:
    _gdelt(respx_router)
    r = await client.call_tool(
        "news_search",
        {"query": "fed rates", "start": START, "end": END, "sort": "date"},
    )
    assert not r.is_error
    arts = r.structured_content["data"]["articles"]
    assert len(arts) == 2
    assert all(a["provider"] == "gdelt" for a in arts)
    assert all(a["published_at"] is None for a in arts)  # seendate != published
    assert all(a["first_seen_at"] for a in arts)


async def test_search_language_filter(
    client: SessionClient, respx_router: respx.MockRouter
) -> None:
    fixture = load_fixture("gdelt_artlist.json")
    fixture["articles"].append({**fixture["articles"][0], "language": None})
    route = respx_router.get(f"{GDELT}/api/v2/doc/doc").mock(
        return_value=httpx.Response(200, json=fixture)
    )
    r = await client.call_tool(
        "news_search",
        {"query": "ecb", "start": START, "end": END, "languages": ["es"]},
    )
    assert route.calls.last.request.url.params["query"] == "ecb sourcelang:spanish"
    assert not r.is_error
    arts = r.structured_content["data"]["articles"]
    assert {a["language"] for a in arts} == {"es"}


async def test_search_caches_success_across_pages(
    settings: Settings, respx_router: respx.MockRouter
) -> None:
    server, _ = build_server(settings.model_copy(update={"news_cache_enabled": True}))
    client = SessionClient(server)
    _gdelt(respx_router)
    args = {
        "query": "ecb",
        "start": START,
        "end": END,
        "languages": ["en", "es"],
        "limit": 1,
    }
    first = await client.call_tool("news_search", args)
    cursor = first.structured_content["pagination"]["next_cursor"]
    assert cursor
    second = await client.call_tool("news_search", {**args, "cursor": cursor})
    assert not second.is_error
    assert second.structured_content["pagination"]["returned"] == 1
    assert len(respx_router.calls) == 1
    assert respx_router.calls.last.request.url.params["query"] == (
        "ecb (sourcelang:english OR sourcelang:spanish)"
    )


async def test_search_partial_when_gdelt_fails(
    client: SessionClient, respx_router: respx.MockRouter
) -> None:
    _gdelt(respx_router, status=500)
    r = await client.call_tool("news_search", {"query": "x", "start": START, "end": END})
    assert not r.is_error
    env = r.structured_content
    assert env["status"] == "partial"
    cov = env["data"]["coverage"]
    assert any(fp["provider"] == "gdelt" for fp in cov["providers_failed"])
    assert len(respx_router.calls) == 1  # bounded upstream time even on failure


async def test_company_news_merges(client: SessionClient, respx_router: respx.MockRouter) -> None:
    respx_router.get(f"{FINNHUB}/api/v1/company-news").mock(
        return_value=httpx.Response(200, json=load_fixture("finnhub_company_news.json"))
    )
    _gdelt(respx_router)
    r = await client.call_tool(
        "news_get_company_news",
        {
            "company_name": "Apple Inc.",
            "instrument_id": "US:AAPL:XNAS",
            "start": START,
            "end": END,
        },
    )
    assert not r.is_error
    arts = r.structured_content["data"]["articles"]
    fh = next(a for a in arts if a["provider"] == "finnhub")
    ent = fh["entities"][0]
    assert ent["association_method"] == "provider_tagged"
    assert ent["instrument_id"] == "US:AAPL:XNAS"
    # gdelt article: name not mentioned in title -> low_confidence
    gd = next(a for a in arts if a["provider"] == "gdelt" and a["entities"])
    if gd["entities"]:
        assert gd["entities"][0]["association_method"] in (
            "explicit_mention",
            "low_confidence",
        )


async def test_company_news_homonym_warning(
    client: SessionClient, respx_router: respx.MockRouter
) -> None:
    respx_router.get(f"{FINNHUB}/api/v1/company-news").mock(
        return_value=httpx.Response(200, json=[])
    )
    _gdelt(respx_router)
    r = await client.call_tool(
        "news_get_company_news",
        {"company_name": "Shell", "symbol": "SHEL", "start": START, "end": END},
    )
    assert not r.is_error
    codes = [w["code"] for w in r.structured_content["warnings"]]
    assert "HOMONYM_RISK" in codes


async def test_get_article_index_flow(
    client: SessionClient, respx_router: respx.MockRouter
) -> None:
    _finnhub_news(respx_router)
    r = await client.call_tool("news_get_latest", {"since": SINCE, "limit": 10})
    aid = r.structured_content["data"]["articles"][0]["article_id"]
    r2 = await client.call_tool("news_get_article", {"article_id": aid})
    assert not r2.is_error
    assert r2.structured_content["data"]["article"]["article_id"] == aid
    r3 = await client.call_tool("news_get_article", {"article_id": "finnhub:nope"})
    assert r3.is_error and r3.structured_content["code"] == "NOT_FOUND"
    assert "in-process index" in r3.structured_content["message"]


async def test_get_event_cluster(client: SessionClient, respx_router: respx.MockRouter) -> None:
    _finnhub_news(respx_router)
    r = await client.call_tool("news_get_latest", {"since": SINCE, "limit": 10})
    cid = r.structured_content["data"]["articles"][0]["cluster_id"]
    r2 = await client.call_tool("news_get_event_cluster", {"cluster_id": cid})
    assert not r2.is_error
    d = r2.structured_content["data"]
    assert d["sources_count"] >= 2
    # Reuters + syndicated copy do not corroborate independently
    assert d["independent_sources"] <= d["sources_count"]
    assert d["corroboration_note"]
    r3 = await client.call_tool("news_get_event_cluster", {"cluster_id": "cl_nope"})
    assert r3.is_error and r3.structured_content["code"] == "NOT_FOUND"


async def test_filings_by_cik(client: SessionClient, respx_router: respx.MockRouter) -> None:
    respx_router.get(f"{SEC_DATA}/submissions/CIK0000320193.json").mock(
        return_value=httpx.Response(200, json=load_fixture("edgar_submissions.json"))
    )
    r = await client.call_tool(
        "news_get_company_filings",
        {"issuer_id": "0000320193", "start": "2026-10-25", "end": "2026-11-23"},
    )
    assert not r.is_error
    d = r.structured_content["data"]
    assert d["issuer_id"] == "0000320193"
    forms = [f["form_type"] for f in d["filings"]]
    assert "10-Q" in forms and "8-K" in forms
    f8k = next(f for f in d["filings"] if f["form_type"] == "8-K")
    assert f8k["source_url"].startswith("https://www.sec.gov/Archives/")
    assert f8k["available_at"]


async def test_filings_form_filter_and_ticker_resolution(
    client: SessionClient, respx_router: respx.MockRouter
) -> None:
    respx_router.get(f"{SEC_WWW}/files/company_tickers.json").mock(
        return_value=httpx.Response(200, json=load_fixture("edgar_tickers.json"))
    )
    respx_router.get(f"{SEC_DATA}/submissions/CIK0000320193.json").mock(
        return_value=httpx.Response(200, json=load_fixture("edgar_submissions.json"))
    )
    r = await client.call_tool(
        "news_get_company_filings",
        {
            "issuer_id": "AAPL",
            "start": "2026-10-01",
            "end": "2026-12-01",
            "form_types": ["10-Q"],
        },
    )
    assert not r.is_error
    d = r.structured_content["data"]
    assert [f["form_type"] for f in d["filings"]] == ["10-Q"]
    assert any(w["code"] == "TICKER_RESOLVED" for w in r.structured_content["warnings"])


async def test_filings_ticker_denied_suggests_cik(
    client: SessionClient, respx_router: respx.MockRouter
) -> None:
    respx_router.get(f"{SEC_WWW}/files/company_tickers.json").mock(return_value=httpx.Response(403))
    r = await client.call_tool(
        "news_get_company_filings", {"issuer_id": "BA", "start": START, "end": END}
    )
    assert r.is_error and r.structured_content["code"] == "DATA_NOT_ENTITLED"
    assert "numeric CIK" in r.structured_content["message"]


async def test_filings_retains_known_ticker_when_sec_denies_refresh(
    settings: Settings, respx_router: respx.MockRouter
) -> None:
    server, _ = build_server(
        settings.model_copy(
            update={
                "news_cache_enabled": True,
                "news_ttl_cik_map_seconds": -1,
            }
        )
    )
    client = SessionClient(server)
    respx_router.get(f"{SEC_WWW}/files/company_tickers.json").mock(
        side_effect=[
            httpx.Response(200, json=load_fixture("edgar_tickers.json")),
            httpx.Response(403),
        ]
    )
    respx_router.get(f"{SEC_DATA}/submissions/CIK0000320193.json").mock(
        return_value=httpx.Response(200, json=load_fixture("edgar_submissions.json"))
    )
    args = {"issuer_id": "AAPL", "start": START, "end": END}
    first = await client.call_tool("news_get_company_filings", args)
    assert not first.is_error
    second = await client.call_tool("news_get_company_filings", args)
    assert not second.is_error
    assert second.structured_content["data"]["issuer_id"] == "0000320193"
    assert "SEC_TICKER_MAP_STALE" in {w["code"] for w in second.structured_content["warnings"]}


async def test_filings_unknown_ticker(
    client: SessionClient, respx_router: respx.MockRouter
) -> None:
    respx_router.get(f"{SEC_WWW}/files/company_tickers.json").mock(
        return_value=httpx.Response(200, json=load_fixture("edgar_tickers.json"))
    )
    r = await client.call_tool(
        "news_get_company_filings",
        {"issuer_id": "ZZZZZ", "start": "2026-10-25", "end": "2026-11-23"},
    )
    assert r.is_error and r.structured_content["code"] == "NOT_FOUND"


# ---------------------------------------------------------------------- P1


async def test_sector_news(client: SessionClient, respx_router: respx.MockRouter) -> None:
    _gdelt(respx_router)
    r = await client.call_tool(
        "news_get_sector_news",
        {"sector": "technology", "start": START, "end": END},
    )
    assert not r.is_error
    codes = [w["code"] for w in r.structured_content["warnings"]]
    assert any("SECTOR" in c for c in codes)


async def test_sector_news_unknown_sector(client: SessionClient) -> None:
    r = await client.call_tool(
        "news_get_sector_news",
        {"sector": "alchemy", "start": START, "end": END},
    )
    assert r.is_error and r.structured_content["code"] == "INVALID_INPUT"


async def test_geopolitical_news(client: SessionClient, respx_router: respx.MockRouter) -> None:
    _gdelt(respx_router)
    r = await client.call_tool(
        "news_get_geopolitical_news",
        {"topics": ["sanctions", "trade"], "start": START, "end": END},
    )
    assert not r.is_error
    query = respx_router.calls.last.request.url.params["query"]
    assert '"export controls"' in query
    assert query.count("(") == 1
    clusters = r.structured_content["data"]["clusters"]
    assert clusters
    entry = await client.call_tool(
        "news_get_event_cluster", {"cluster_id": clusters[0]["cluster_id"]}
    )
    assert not entry.is_error
    assert (
        entry.structured_content["data"]["independent_sources"]
        == clusters[0]["independent_sources"]
    )


async def test_economic_calendar(client: SessionClient, respx_router: respx.MockRouter) -> None:
    respx_router.get(f"{FRED}/fred/releases/dates").mock(
        return_value=httpx.Response(200, json=load_fixture("fred_release_dates.json"))
    )
    respx_router.get(f"{FINNHUB}/api/v1/calendar/economic").mock(
        return_value=httpx.Response(200, json=load_fixture("finnhub_econ.json"))
    )
    r = await client.call_tool(
        "news_get_economic_calendar",
        {"start": "2026-11-01", "end": "2026-12-31"},
    )
    assert not r.is_error
    events = r.structured_content["data"]["events"]
    cpi = next(e for e in events if e["provider"] == "fred" and "Consumer" in e["indicator"])
    assert cpi["status"] == "unknown" and cpi["released_at"] is None
    assert all(e["indicator"] != "FOMC Press Release" for e in events)
    future = next(e for e in events if e["provider"] == "fred" and "2026-12-15" in e["event_id"])
    assert future["status"] == "scheduled"
    fin = next(e for e in events if e["provider"] == "finnhub")
    assert fin["consensus"] is not None  # only because provider supplied it


async def test_economic_calendar_finnhub_403_is_coverage(
    client: SessionClient, respx_router: respx.MockRouter
) -> None:
    respx_router.get(f"{FRED}/fred/releases/dates").mock(
        return_value=httpx.Response(200, json=load_fixture("fred_release_dates.json"))
    )
    respx_router.get(f"{FINNHUB}/api/v1/calendar/economic").mock(
        return_value=httpx.Response(403, text="no entitlement")
    )
    r = await client.call_tool(
        "news_get_economic_calendar",
        {"start": "2026-11-01", "end": "2026-12-31"},
    )
    assert not r.is_error
    cov = r.structured_content["data"]["coverage"]
    assert any("finnhub" in u and "entitled" in u for u in cov["unsupported"])


async def test_economic_calendar_unsupported_country(
    client: SessionClient, respx_router: respx.MockRouter
) -> None:
    respx_router.get(f"{FINNHUB}/api/v1/calendar/economic").mock(
        return_value=httpx.Response(200, json={"economicCalendar": []})
    )
    r = await client.call_tool(
        "news_get_economic_calendar",
        {"start": START, "end": END, "countries": ["DE"]},
    )
    assert not r.is_error
    cov = r.structured_content["data"]["coverage"]
    assert any("US" in u for u in cov["unsupported"])


async def test_central_bank_updates(client: SessionClient, respx_router: respx.MockRouter) -> None:
    _ecb_feeds(respx_router)
    _fed_feeds(respx_router)
    r = await client.call_tool(
        "news_get_central_bank_updates",
        {"institutions": ["ecb", "fed"], "start": "2026-10-25", "end": "2026-11-23"},
    )
    assert not r.is_error
    updates = r.structured_content["data"]["updates"]
    ecb = next(u for u in updates if u["provider"] == "ecb")
    next(u for u in updates if u["provider"] == "fed")
    assert ecb["source_type"] == "official"
    assert "monetary_policy_decision" in ecb["topics"]
    fed_types = {u["topics"][0] for u in updates if u["provider"] == "fed"}
    assert fed_types <= {"press_release", "monetary_policy_decision", "speech"}


async def test_central_bank_malformed_feed(
    client: SessionClient, respx_router: respx.MockRouter
) -> None:
    _ecb_feeds(respx_router, xml="<rss><broken")
    _fed_feeds(respx_router)
    r = await client.call_tool(
        "news_get_central_bank_updates",
        {"institutions": ["ecb", "fed"], "start": "2026-10-25", "end": "2026-11-23"},
    )
    assert not r.is_error
    env = r.structured_content
    assert env["status"] == "partial"
    cov = env["data"]["coverage"]
    assert any(fp["provider"] == "ecb" for fp in cov["providers_failed"])


async def test_central_bank_xxe_rejected_safely(
    client: SessionClient, respx_router: respx.MockRouter
) -> None:
    _ecb_feeds(respx_router, xml=load_text("rss_xxe.xml"))
    _fed_feeds(respx_router)
    r = await client.call_tool(
        "news_get_central_bank_updates",
        {"institutions": ["ecb", "fed"], "start": "2026-10-25", "end": "2026-11-23"},
    )
    env = r.structured_content
    # XXE either parses as an inert entity ref or fails safely — never leaks
    assert "/etc/passwd" not in str(env)


async def test_macro_series_latest(client: SessionClient, respx_router: respx.MockRouter) -> None:
    respx_router.get(f"{FRED}/fred/series/observations").mock(
        return_value=httpx.Response(200, json=load_fixture("fred_observations.json"))
    )
    respx_router.get(f"{FRED}/fred/series").mock(
        return_value=httpx.Response(200, json=load_fixture("fred_series.json"))
    )
    r = await client.call_tool(
        "news_get_macro_series",
        {"series_id": "CPIAUCSL", "start": "2020-01-01", "end": "2026-11-01"},
    )
    assert not r.is_error
    s = r.structured_content["data"]["series"]
    assert s["point_in_time"] is False
    assert s["units"] == "Index 1982-1984=100"
    missing = next(o for o in s["observations"] if o["date"] == "2026-10-01")
    assert missing["value"] is None and missing["missing_reason"] == "missing"
    assert any(w["code"] == "LATEST_REVISION" for w in r.structured_content["warnings"])


async def test_macro_series_vintage_point_in_time(
    client: SessionClient, respx_router: respx.MockRouter
) -> None:
    respx_router.get(f"{FRED}/fred/series/observations").mock(
        return_value=httpx.Response(200, json=load_fixture("fred_observations.json"))
    )
    respx_router.get(f"{FRED}/fred/series").mock(
        return_value=httpx.Response(200, json=load_fixture("fred_series.json"))
    )
    r = await client.call_tool(
        "news_get_macro_series",
        {
            "series_id": "CPIAUCSL",
            "start": "2026-09-01",
            "end": "2026-11-01",
            "vintage_date": "2026-11-01",
        },
    )
    assert not r.is_error
    s = r.structured_content["data"]["series"]
    assert s["point_in_time"] is True
    assert s["vintage_date"] == "2026-11-01"


async def test_macro_series_bad_id(client: SessionClient) -> None:
    r = await client.call_tool(
        "news_get_macro_series",
        {"series_id": "bad id!", "start": START, "end": END},
    )
    assert r.is_error and r.structured_content["code"] == "INVALID_INPUT"


# ---------------------------------------------------------------------- P2


async def test_news_sentiment_and_related_assets(
    client: SessionClient, respx_router: respx.MockRouter
) -> None:
    respx_router.get(f"{FINNHUB}/api/v1/company-news").mock(
        return_value=httpx.Response(200, json=load_fixture("finnhub_company_news.json"))
    )
    _gdelt(respx_router)
    r = await client.call_tool(
        "news_get_company_news",
        {
            "company_name": "Apple Inc.",
            "symbol": "AAPL",
            "start": START,
            "end": END,
        },
    )
    arts = r.structured_content["data"]["articles"]
    fh_id = next(a["article_id"] for a in arts if a["provider"] == "finnhub")

    rs = await client.call_tool(
        "news_get_news_sentiment",
        {"article_ids": [fh_id, "finnhub:ghost"], "target_entity": "Apple"},
    )
    assert not rs.is_error
    d = rs.structured_content["data"]
    assert d["methodology"]["version"] == "lexicon-fin/1.1"
    a0 = d["assessments"][0]
    assert a0["confidence"] is None and a0["limitations"]
    assert any(w["code"] == "ARTICLES_NOT_INDEXED" for w in rs.structured_content["warnings"])

    rr = await client.call_tool("news_get_related_assets", {"article_id": fh_id})
    assert not rr.is_error
    d2 = rr.structured_content["data"]
    assert d2["explicit"][0]["symbol"] == "AAPL"
    assert d2["inferred"] == []

    rb = await client.call_tool(
        "news_get_related_assets",
        {"article_id": fh_id, "cluster_id": "cl_x"},
    )
    assert rb.is_error and rb.structured_content["code"] == "INVALID_INPUT"
