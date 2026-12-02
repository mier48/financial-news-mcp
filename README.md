<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/assets/header-dark.svg">
    <source media="(prefers-color-scheme: light)" srcset="docs/assets/header-light.svg">
    <img alt="Financial News — Financial Intelligence MCP" src="docs/assets/header-light.svg" width="100%">
  </picture>
</p>

<p align="center"><strong>English</strong> · <a href="README.es.md">Español</a></p>

<p align="center">
  Financial news MCP server: headlines, company news, SEC filings,<br>
  economic calendar, central bank releases and macro series.<br>
  Sanitized, deduplicated content with explicit provenance.
</p>

<p align="center">
  <a href="https://github.com/mier48/financial-news-mcp/actions/workflows/ci.yml"><img alt="CI" src="https://github.com/mier48/financial-news-mcp/actions/workflows/ci.yml/badge.svg"></a>
  <img alt="Python" src="https://img.shields.io/badge/Python-3.12%2B-B45309?style=flat-square&labelColor=3B3F45">
  <img alt="MCP SDK" src="https://img.shields.io/badge/MCP%20SDK-2.3.0-B45309?style=flat-square&labelColor=3B3F45">
  <img alt="Transport" src="https://img.shields.io/badge/Transport-Streamable%20HTTP%20%C2%B7%20stdio-B45309?style=flat-square&labelColor=3B3F45">
  <img alt="Docker" src="https://img.shields.io/badge/Docker-slim%20multi--stage-B45309?style=flat-square&labelColor=3B3F45">
  <img alt="Types" src="https://img.shields.io/badge/pyright-strict-B45309?style=flat-square&labelColor=3B3F45">
</p>

<p align="center">
  <a href="#quick-start">Quick start</a> ·
  <a href="#tools">Tools</a> ·
  <a href="#architecture">Architecture</a> ·
  <a href="#response-contract">Contract</a> ·
  <a href="#configuration">Configuration</a> ·
  <a href="#security-and-operations">Security</a> ·
  <a href="#documentation">Documentation</a>
</p>

---

## Principles

| Principle | Consequence in the code |
|---|---|
| Untrusted content | All article text is inert data (`untrusted_content: true`): sanitized with `html.parser`, no scripts/attributes/control/zero-width characters, title ≤300 and excerpt ≤500 chars. It never reaches instructions or logs. |
| Canonical URLs | http(s) only; no `utm_*`, `fbclid`, `gclid`, `ref`…; `javascript:`/`data:` → article dropped with a warning. |
| No false corroboration | Dedup by id/URL/title within 48 h groups clusters preserving all sources; syndicated copies of the same agency do not count as independent. |
| Evidence, not guessing | Entities tagged `provider_tagged` / `explicit_mention` / `low_confidence`; homonyms → `HOMONYM_RISK`. Never fuzzy ticker assignment. |
| Honest dates | GDELT `seendate` is indexing time, not publication (`published_at=null`); undated items are excluded from `news_get_latest` (`undated_excluded`). |
| Explicit partial | If a provider fails → `status="partial"` with `coverage.providers_failed`; never "no news" when a source failed. |

## Tools

All 13 tools are `readOnlyHint`, `idempotentHint` and `openWorldHint`.
Full reference in [docs/tools.md](docs/tools.md) (Spanish). `news_get_article`,
`news_get_event_cluster`, `news_get_news_sentiment` and `news_get_related_assets`
read an in-memory index fed by the listing tools (TTL 24 h, resets with the
process).

### P0 — headlines, search, company and filings

| Tool | Description | Key inputs |
|---|---|---|
| `news_get_latest` | Recent headlines (Finnhub + GDELT when topics given). | `since`, `until?`, `topics[]?`, `languages[]?`, `limit`, `cursor` |
| `news_search` | Free GDELT search (`date`/`relevance`). | `query`, `start`, `end`, `source_types[]?`, `languages[]?`, `sort?` |
| `news_get_company_news` | Finnhub company-news (US) + GDELT by name, with association evidence. | `company_name`, `instrument_id?`, `symbol?`, `start`, `end` |
| `news_get_article` | Article by index id. | `article_id` |
| `news_get_company_filings` | EDGAR filings by CIK or ticker (`filings.recent` + files). | `issuer_id`, `start`, `end`, `form_types[]?` |

### P1 — sector, geopolitics, calendar, central banks and macro

| Tool | Description | Key inputs |
|---|---|---|
| `news_get_sector_news` | GICS sector → allowlisted GDELT query + `sourcecountry`. | `sector`, `region?`, `start`, `end` |
| `news_get_geopolitical_news` | Allowlisted themes (conflict, sanctions, elections…) + countries. | `topics[]?`, `countries[]?`, `start`, `end` |
| `news_get_economic_calendar` | FRED releases/dates (+ Finnhub if entitled). | `start`, `end`, `countries[]?`, `indicators[]?` |
| `news_get_central_bank_updates` | Official ECB and Fed RSS feeds, classified by type. | `institutions`, `start`, `end` |
| `news_get_macro_series` | FRED observations; `vintage_date` → ALFRED point-in-time. | `series_id`, `start`, `end`, `vintage_date?` |

### P2 — clusters, sentiment and related assets

| Tool | Description | Key inputs |
|---|---|---|
| `news_get_event_cluster` | Cluster with `sources_count` and `independent_sources`. | `cluster_id` |
| `news_get_news_sentiment` | Local lexicon `lexicon-fin/1.1`, `confidence=null`. | `article_ids`, `target_entity` |
| `news_get_related_assets` | Explicit assets; `inferred: []` (no inference). | `article_id` XOR `cluster_id` |

## Architecture

```mermaid
flowchart LR
    Client -->|JSON-RPC /mcp or stdio| Server[MCPServer]
    Server --> Wrap[tool wrapper<br/>rate limit · semaphore · metrics]
    Wrap --> Svc[NewsService]
    Svc --> Norm[ArticleNormalizer<br/>+ sanitizer]
    Svc --> Dedup[DeduplicationEngine<br/>48h clusters]
    Svc --> Ent[EntityResolver<br/>association evidence]
    Svc --> Idx[ArticleIndex<br/>TTL 24h · 10k]
    Svc --> P[Providers]
    P --> FH[Finnhub]
    P --> GD[GDELT artlist]
    P --> SEC[SEC EDGAR]
    P --> FR[FRED / ALFRED]
    P --> RSS[RSS ECB · Fed<br/>defusedxml]
    P --> HTTP[ProviderHttp<br/>allowlist · breaker · retries]
    Svc --> Sen[sentiment lexicon-fin/1.1]
```

Each adapter declares explicit capabilities; the service queries several of
them, records per-provider coverage (`queried`/`failed`/`unsupported`) and
merges the already deduplicated, indexed response. All output goes through
the normalizer with sanitization before reaching the envelope.

## Response contract

```json
{
  "schema_version": "1.0",
  "status": "partial",
  "request_id": "req_…",
  "data": {
    "articles": [{"article_id": "finnhub:7001", "untrusted_content": true, "cluster_id": "cl_…"}],
    "coverage": {"providers_queried": ["finnhub"], "providers_failed": [{"provider": "gdelt", "code": "UPSTREAM_UNAVAILABLE"}], "undated_excluded": 1}
  },
  "sources": [{"provider": "finnhub", "source_url": "https://finnhub.io/api/v1/news?…"}],
  "warnings": []
}
```

<details>
<summary>Error codes</summary>

`INVALID_INPUT` · `NOT_FOUND` · `AMBIGUOUS_INSTRUMENT` · `DATA_NOT_ENTITLED` ·
`RATE_LIMITED` · `UPSTREAM_UNAVAILABLE` · `STALE_DATA` · `INSUFFICIENT_DATA` ·
`COMPUTATION_LIMIT` · `INFEASIBLE_CONSTRAINTS` · `UNAUTHORIZED` ·
`INTERNAL_ERROR` (unexpected; added to the spec list, see
[docs/decisions.md](docs/decisions.md)).

</details>

## Quick start

```bash
uv sync
uv run financial-news-mcp                # stdio
# or: uv run python -m financial_news
```

```bash
MCP_TRANSPORT=http uv run financial-news-mcp
# MCP at http://127.0.0.1:8000/mcp · health at /health/live and /health/ready
```

```bash
docker build -t financial-news-mcp .
docker run --rm -p 8000:8000 \
  -e NEWS_SEC_USER_AGENT="YourApp contact@yourdomain.com" financial-news-mcp
# or: docker compose up --build
```

```bash
npx @modelcontextprotocol/inspector uv run financial-news-mcp
```

> [!IMPORTANT]
> `/health/ready` returns 503 if `NEWS_SEC_USER_AGENT` still contains the
> example contact, or if no provider is usable (`FINNHUB_API_KEY` absent and
> `NEWS_GDELT_ENABLED=false`). A missing `FRED_API_KEY` only degrades
> macro/calendar.

## Configuration

Copy `.env.example` to `.env`. Essentials:

| Variable | Default | Description |
|---|---|---|
| `NEWS_SEC_USER_AGENT` | example | Real contact required by the SEC (≤10 req/s) |
| `FINNHUB_API_KEY` | — | Latest/company news + economic calendar |
| `FRED_API_KEY` | — | Macro series and calendar (degrades if absent) |
| `NEWS_GDELT_ENABLED` | `true` | GDELT needs no key |
| `NEWS_ALLOWED_LANGUAGES` | `en,es` | ISO-639-1 allowlist |

<details>
<summary>Full variable table</summary>

| Variable | Default | Description |
|---|---|---|
| `APP_ENV` | `development` | `development` \| `test` \| `production` |
| `MCP_TRANSPORT` | `stdio` | MCP transport |
| `MCP_HOST` / `MCP_PORT` | `127.0.0.1` / `8000` | HTTP bind |
| `MCP_ALLOWED_HOSTS` / `MCP_ALLOWED_ORIGINS` | — | DNS rebinding / Origin protection |
| `MCP_MAX_REQUEST_BYTES` | `1048576` | Maximum request size |
| `MCP_AUTH_ENABLED` | `false` | JWT verification (required in production) |
| `OAUTH_ISSUER_URL` / `OAUTH_JWKS_URL` / `OAUTH_AUDIENCE` | — | Issuer, JWKS and audience |
| `MCP_RESOURCE_URL` | — | Resource server URL |
| `RATE_LIMIT_PER_MINUTE` | `60` | Per-identity limit |
| `MAX_CONCURRENT_TOOL_CALLS` | `8` | Global semaphore |
| `METRICS_ENABLED` | `false` | Exposes `/metrics` |
| `LOG_LEVEL` | `INFO` | JSON log level |
| `FINNHUB_API_KEY` | — | Finnhub key |
| `FRED_API_KEY` | — | FRED key |
| `NEWS_GDELT_ENABLED` | `true` | Enables GDELT |
| `NEWS_SEC_USER_AGENT` | example | Real contact (SEC fair access) |
| `NEWS_REQUEST_TIMEOUT_SECONDS` | `10` | Per-request timeout |
| `NEWS_FINNHUB_RATE_LIMIT_PER_MINUTE` | `50` | Finnhub bucket |
| `NEWS_SEC_RATE_LIMIT_PER_MINUTE` | `540` | < 10 req/s (fair access) |
| `NEWS_GDELT_RATE_LIMIT_PER_MINUTE` | `30` | GDELT bucket |
| `NEWS_FRED_RATE_LIMIT_PER_MINUTE` | `60` | FRED bucket |
| `NEWS_ECB_RATE_LIMIT_PER_MINUTE` | `30` | ECB bucket |
| `NEWS_FED_RATE_LIMIT_PER_MINUTE` | `30` | Fed bucket |
| `NEWS_PROVIDER_MAX_RETRIES` | `3` | Retries with jitter |
| `NEWS_CIRCUIT_BREAKER_FAILURES` | `5` | Failures that open the breaker |
| `NEWS_CIRCUIT_BREAKER_COOLDOWN_SECONDS` | `60` | Breaker cooldown |
| `NEWS_MAX_RESPONSE_BYTES` | `20971520` | Response cap |
| `NEWS_MAX_RESULTS` | `100` | Maximum per-page limit |
| `NEWS_DEFAULT_RESULTS` | `50` | Default limit |
| `NEWS_LOOKBACK_DAYS` | `30` | General window |
| `NEWS_FILINGS_LOOKBACK_DAYS` | `90` | Filings window |
| `NEWS_ALLOWED_LANGUAGES` | `en,es` | Language allowlist |
| `NEWS_ARTICLE_INDEX_MAX` | `10000` | Index entries |
| `NEWS_ARTICLE_INDEX_TTL_HOURS` | `24` | Index TTL |
| `NEWS_EXCERPT_MAX_CHARS` | `500` | Excerpt cap |
| `NEWS_TITLE_MAX_CHARS` | `300` | Title cap |
| `NEWS_CACHE_ENABLED` | `false` | Enables cache |
| `NEWS_REDIS_URL` | — | Redis backend (memory otherwise) |
| `NEWS_TTL_ARTICLE_SECONDS` | `120` | Articles TTL |
| `NEWS_TTL_CALENDAR_SECONDS` | `900` | Calendar TTL |
| `NEWS_TTL_CIK_MAP_SECONDS` | `86400` | ticker→CIK map TTL |
| `NEWS_TTL_MACRO_SECONDS` | `86400` | Macro series TTL |
| `NEWS_TTL_RSS_SECONDS` | `300` | RSS feeds TTL |
| `NEWS_DATABASE_URL` | — | Reserved (P1, unused in the MVP) |

</details>

## Security and operations

- **OAuth 2.0 resource server**: RS256/ES256 JWT via JWKS; scope `news:read`.
- **Transport security**: `MCP_ALLOWED_HOSTS` (e.g. `localhost:*,127.0.0.1:*`);
  mandatory in production with HTTP.
- **Anti-injection sanitization**: text extracted with `html.parser`; no page
  fetching and no full text; `javascript:`/`data:` rejected; XML only via
  `defusedxml` (XXE-safe by default).
- **Hardened outbound HTTP**: host allowlist, no auto-redirects, byte cap,
  per-provider bucket + semaphore, circuit breaker, retries with jitter;
  keys stripped from `source_url` and never logged.
- **Health**: `/health/live`, `/health/ready` (503 on example UA or no usable
  provider; reports degraded providers), optional `/metrics`.

## Quality

```bash
uv run ruff check . && uv run ruff format --check .
uv run pyright          # strict, 0 errors
uv run pytest           # unit + integration (respx) + contract; live with RUN_LIVE_TESTS=1
uv run pip-audit
```

CI (`.github/workflows/ci.yml`): ruff, format, pyright, pytest and
`docker build` on every push/PR.

## Scope and limitations

- In-memory per-process index (TTL 24 h): `first_seen_at` resets with the
  process and is not shared across replicas; PostgreSQL/FTS is deferred (P1).
- Benzinga not implemented (no contract); CNMV has no public API for this and
  the spec forbids scraping.
- Finnhub is US-only for `company-news`; the economic calendar covers the US
  (FRED) — other countries are reported as `unsupported`.
- Sentiment: `confidence` is always `null` (not calibrated); headline +
  excerpt only, no causality or price impact.
- **ChatGPT**: full MCP support on Business/Enterprise plans (Pro allows
  read-only connectors); HTTPS endpoint with OAuth behind a TLS proxy.
- Only titles, metadata and excerpts are returned with the original URL —
  never full text. Nothing returned constitutes investment advice.

## Documentation

- [docs/tools.md](docs/tools.md) — 13-tool reference (Spanish)
- [docs/data-providers.md](docs/data-providers.md) — endpoints, official docs and licensing (Spanish)
- [docs/decisions.md](docs/decisions.md) — deviations and conventions (Spanish)

---

## Financial Intelligence MCP

| Repository | Role |
|---|---|
| **financial-news-mcp** (this one) | News, filings and macro |
| [portfolio-intelligence-mcp](https://github.com/mier48/portfolio-intelligence-mcp) | Quantitative portfolio analysis |
| [market-intelligence-mcp](https://github.com/mier48/market-intelligence-mcp) | Market data with provenance |
