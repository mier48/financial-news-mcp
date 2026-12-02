<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/assets/header-dark.es.svg">
    <source media="(prefers-color-scheme: light)" srcset="docs/assets/header-light.es.svg">
    <img alt="Financial News — Financial Intelligence MCP" src="docs/assets/header-light.es.svg" width="100%">
  </picture>
</p>

<p align="center"><a href="README.md">English</a> · <strong>Español</strong></p>

<p align="center">
  Servidor MCP de noticias financieras: titulares, noticias de empresa, filings SEC,<br>
  calendario económico, comunicados de bancos centrales y series macro.<br>
  Contenido saneado, deduplicado y con procedencia explícita.
</p>

<p align="center">
  <a href="https://github.com/mier48/financial-news-mcp/actions/workflows/ci.yml"><img alt="CI" src="https://github.com/mier48/financial-news-mcp/actions/workflows/ci.yml/badge.svg"></a>
  <img alt="Python" src="https://img.shields.io/badge/Python-3.12%2B-B45309?style=flat-square&labelColor=3B3F45">
  <img alt="MCP SDK" src="https://img.shields.io/badge/MCP%20SDK-2.3.0-B45309?style=flat-square&labelColor=3B3F45">
  <img alt="Transporte" src="https://img.shields.io/badge/Transporte-Streamable%20HTTP%20%C2%B7%20stdio-B45309?style=flat-square&labelColor=3B3F45">
  <img alt="Docker" src="https://img.shields.io/badge/Docker-slim%20multi--stage-B45309?style=flat-square&labelColor=3B3F45">
  <img alt="Tipos" src="https://img.shields.io/badge/pyright-strict-B45309?style=flat-square&labelColor=3B3F45">
</p>

<p align="center">
  <a href="#inicio-rápido">Inicio rápido</a> ·
  <a href="#herramientas">Herramientas</a> ·
  <a href="#arquitectura">Arquitectura</a> ·
  <a href="#contrato-de-respuesta">Contrato</a> ·
  <a href="#configuración">Configuración</a> ·
  <a href="#seguridad-y-operación">Seguridad</a> ·
  <a href="#documentación">Documentación</a>
</p>

---

## Principios

| Principio | Consecuencia en el código |
|---|---|
| Contenido no confiable | Todo texto de artículos es data inerte (`untrusted_content: true`): saneado con `html.parser`, sin scripts/atributos/control/zero-width, título ≤300 y excerpt ≤500 chars. Nunca llega a instrucciones ni logs. |
| URLs canónicas | Solo http(s); sin `utm_*`, `fbclid`, `gclid`, `ref`…; `javascript:`/`data:` → artículo descartado con warning. |
| Sin corroboración falsa | Dedup por id/URL/título en 48 h agrupa en clusters conservando todas las fuentes; copias sindicadas de la misma agencia no cuentan como independientes. |
| Evidencia, no adivinación | Entidades marcadas `provider_tagged` / `explicit_mention` / `low_confidence`; homónimos → `HOMONYM_RISK`. Nunca asignación fuzzy de tickers. |
| Fechas honestas | `seendate` de GDELT es indexación, no publicación (`published_at=null`); los indatados se excluyen de `news_get_latest` (`undated_excluded`). |
| Parcial explícito | Si un proveedor falla → `status="partial"` con `coverage.providers_failed`; nunca "sin noticias" cuando una fuente falló. |

## Herramientas

Las 13 herramientas son `readOnlyHint`, `idempotentHint` y `openWorldHint`.
Referencia completa en [docs/tools.md](docs/tools.md). `news_get_article`,
`news_get_event_cluster`, `news_get_news_sentiment` y `news_get_related_assets`
leen un índice en memoria alimentado por las tools de listado (TTL 24 h,
reinicia con el proceso).

### P0 — titulares, búsqueda, empresa y filings

| Herramienta | Descripción | Entradas clave |
|---|---|---|
| `news_get_latest` | Titulares recientes (Finnhub + GDELT si hay topics). | `since`, `until?`, `topics[]?`, `languages[]?`, `limit`, `cursor` |
| `news_search` | Búsqueda libre GDELT (`date`/`relevance`). | `query`, `start`, `end`, `source_types[]?`, `languages[]?`, `sort?` |
| `news_get_company_news` | Finnhub company-news (US) + GDELT por nombre, con evidencia de asociación. | `company_name`, `instrument_id?`, `symbol?`, `start`, `end` |
| `news_get_article` | Artículo por id del índice. | `article_id` |
| `news_get_company_filings` | Filings EDGAR por CIK o ticker (`filings.recent` + archivos). | `issuer_id`, `start`, `end`, `form_types[]?` |

### P1 — sector, geopolítica, calendario, bancos centrales y macro

| Herramienta | Descripción | Entradas clave |
|---|---|---|
| `news_get_sector_news` | Sector GICS → query GDELT allowlist + `sourcecountry`. | `sector`, `region?`, `start`, `end` |
| `news_get_geopolitical_news` | Temas allowlist (conflict, sanctions, elections…) + países. | `topics[]?`, `countries[]?`, `start`, `end` |
| `news_get_economic_calendar` | FRED releases/dates (+ Finnhub si con derecho). | `start`, `end`, `countries[]?`, `indicators[]?` |
| `news_get_central_bank_updates` | RSS oficiales ECB y Fed, clasificados por tipo. | `institutions`, `start`, `end` |
| `news_get_macro_series` | Observaciones FRED; `vintage_date` → ALFRED point-in-time. | `series_id`, `start`, `end`, `vintage_date?` |

### P2 — clusters, sentimiento y activos relacionados

| Herramienta | Descripción | Entradas clave |
|---|---|---|
| `news_get_event_cluster` | Cluster con `sources_count` e `independent_sources`. | `cluster_id` |
| `news_get_news_sentiment` | Léxico local `lexicon-fin/1.0`, `confidence=null`. | `article_ids`, `target_entity` |
| `news_get_related_assets` | Activos explícitos; `inferred: []` (sin inferencia). | `article_id` XOR `cluster_id` |

## Arquitectura

```mermaid
flowchart LR
    Client -->|JSON-RPC /mcp o stdio| Server[MCPServer]
    Server --> Wrap[tool wrapper<br/>rate limit · semáforo · métricas]
    Wrap --> Svc[NewsService]
    Svc --> Norm[ArticleNormalizer<br/>+ sanitizer]
    Svc --> Dedup[DeduplicationEngine<br/>clusters 48h]
    Svc --> Ent[EntityResolver<br/>evidencia de asociación]
    Svc --> Idx[ArticleIndex<br/>TTL 24h · 10k]
    Svc --> P[Proveedores]
    P --> FH[Finnhub]
    P --> GD[GDELT artlist]
    P --> SEC[SEC EDGAR]
    P --> FR[FRED / ALFRED]
    P --> RSS[RSS ECB · Fed<br/>defusedxml]
    P --> HTTP[ProviderHttp<br/>allowlist · breaker · retries]
    Svc --> Sen[sentiment lexicon-fin/1.0]
```

Cada adaptador declara capacidades explícitas; el servicio consulta varios,
marca la cobertura por proveedor (`queried`/`failed`/`unsupported`) y une la
respuesta ya deduplicada e indexada. Toda la salida pasa por el normalizador
con saneado antes de tocar el sobre.

## Contrato de respuesta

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
<summary>Códigos de error</summary>

`INVALID_INPUT` · `NOT_FOUND` · `AMBIGUOUS_INSTRUMENT` · `DATA_NOT_ENTITLED` ·
`RATE_LIMITED` · `UPSTREAM_UNAVAILABLE` · `STALE_DATA` · `INSUFFICIENT_DATA` ·
`COMPUTATION_LIMIT` · `INFEASIBLE_CONSTRAINTS` · `UNAUTHORIZED` ·
`INTERNAL_ERROR` (inesperados; añadido al listado del spec, ver
[docs/decisions.md](docs/decisions.md)).

</details>

## Inicio rápido

```bash
uv sync
uv run financial-news-mcp                # stdio
# o: uv run python -m financial_news
```

```bash
MCP_TRANSPORT=http uv run financial-news-mcp
# MCP en http://127.0.0.1:8000/mcp · salud en /health/live y /health/ready
```

```bash
docker build -t financial-news-mcp .
docker run --rm -p 8000:8000 \
  -e NEWS_SEC_USER_AGENT="TuApp contacto@tudominio.com" financial-news-mcp
# o: docker compose up --build
```

```bash
npx @modelcontextprotocol/inspector uv run financial-news-mcp
```

> [!IMPORTANT]
> `/health/ready` devuelve 503 si `NEWS_SEC_USER_AGENT` sigue conteniendo el
> contacto de ejemplo, o si no hay ningún proveedor usable
> (`FINNHUB_API_KEY` ausente y `NEWS_GDELT_ENABLED=false`). La falta de
> `FRED_API_KEY` solo degrada macro/calendario.

## Configuración

Copia `.env.example` a `.env`. Esenciales:

| Variable | Defecto | Descripción |
|---|---|---|
| `NEWS_SEC_USER_AGENT` | ejemplo | Contacto real exigido por la SEC (≤10 req/s) |
| `FINNHUB_API_KEY` | — | Latest/company news + calendario económico |
| `FRED_API_KEY` | — | Series macro y calendario (degrada si falta) |
| `NEWS_GDELT_ENABLED` | `true` | GDELT no requiere clave |
| `NEWS_ALLOWED_LANGUAGES` | `en,es` | Allowlist ISO-639-1 |

<details>
<summary>Tabla completa de variables</summary>

| Variable | Defecto | Descripción |
|---|---|---|
| `APP_ENV` | `development` | `development` \| `test` \| `production` |
| `MCP_TRANSPORT` | `stdio` | Transporte MCP |
| `MCP_HOST` / `MCP_PORT` | `127.0.0.1` / `8000` | Bind HTTP |
| `MCP_ALLOWED_HOSTS` / `MCP_ALLOWED_ORIGINS` | — | Protección DNS rebinding / Origin |
| `MCP_MAX_REQUEST_BYTES` | `1048576` | Tamaño máximo de petición |
| `MCP_AUTH_ENABLED` | `false` | Verificación JWT (oblig. en producción) |
| `OAUTH_ISSUER_URL` / `OAUTH_JWKS_URL` / `OAUTH_AUDIENCE` | — | Emisor, JWKS y audiencia |
| `MCP_RESOURCE_URL` | — | URL del resource server |
| `RATE_LIMIT_PER_MINUTE` | `60` | Límite por identidad |
| `MAX_CONCURRENT_TOOL_CALLS` | `8` | Semáforo global |
| `METRICS_ENABLED` | `false` | Expone `/metrics` |
| `LOG_LEVEL` | `INFO` | Nivel de logs JSON |
| `FINNHUB_API_KEY` | — | Clave Finnhub |
| `FRED_API_KEY` | — | Clave FRED |
| `NEWS_GDELT_ENABLED` | `true` | Activa GDELT |
| `NEWS_SEC_USER_AGENT` | ejemplo | Contacto real (fair access SEC) |
| `NEWS_REQUEST_TIMEOUT_SECONDS` | `10` | Timeout por petición |
| `NEWS_FINNHUB_RATE_LIMIT_PER_MINUTE` | `50` | Bucket Finnhub |
| `NEWS_SEC_RATE_LIMIT_PER_MINUTE` | `540` | < 10 req/s (fair access) |
| `NEWS_GDELT_RATE_LIMIT_PER_MINUTE` | `30` | Bucket GDELT |
| `NEWS_FRED_RATE_LIMIT_PER_MINUTE` | `60` | Bucket FRED |
| `NEWS_ECB_RATE_LIMIT_PER_MINUTE` | `30` | Bucket ECB |
| `NEWS_FED_RATE_LIMIT_PER_MINUTE` | `30` | Bucket Fed |
| `NEWS_PROVIDER_MAX_RETRIES` | `3` | Retries con jitter |
| `NEWS_CIRCUIT_BREAKER_FAILURES` | `5` | Fallos que abren el breaker |
| `NEWS_CIRCUIT_BREAKER_COOLDOWN_SECONDS` | `60` | Enfriamiento del breaker |
| `NEWS_MAX_RESPONSE_BYTES` | `20971520` | Límite de respuesta |
| `NEWS_MAX_RESULTS` | `100` | Límite máximo por página |
| `NEWS_DEFAULT_RESULTS` | `50` | Límite por defecto |
| `NEWS_LOOKBACK_DAYS` | `30` | Ventana general |
| `NEWS_FILINGS_LOOKBACK_DAYS` | `90` | Ventana de filings |
| `NEWS_ALLOWED_LANGUAGES` | `en,es` | Allowlist de idiomas |
| `NEWS_ARTICLE_INDEX_MAX` | `10000` | Entradas del índice |
| `NEWS_ARTICLE_INDEX_TTL_HOURS` | `24` | TTL del índice |
| `NEWS_EXCERPT_MAX_CHARS` | `500` | Tope de excerpt |
| `NEWS_TITLE_MAX_CHARS` | `300` | Tope de título |
| `NEWS_CACHE_ENABLED` | `false` | Activa caché |
| `NEWS_REDIS_URL` | — | Backend Redis (si no, memoria) |
| `NEWS_TTL_ARTICLE_SECONDS` | `120` | TTL de artículos |
| `NEWS_TTL_CALENDAR_SECONDS` | `900` | TTL de calendario |
| `NEWS_TTL_CIK_MAP_SECONDS` | `86400` | TTL del mapa ticker→CIK |
| `NEWS_TTL_MACRO_SECONDS` | `86400` | TTL de series macro |
| `NEWS_TTL_RSS_SECONDS` | `300` | TTL de feeds RSS |
| `NEWS_DATABASE_URL` | — | Reservada (P1, sin uso en MVP) |

</details>

## Seguridad y operación

- **OAuth 2.0 resource server**: JWT RS256/ES256 vía JWKS; scope `news:read`.
- **Transport security**: `MCP_ALLOWED_HOSTS` (ej. `localhost:*,127.0.0.1:*`);
  en producción con HTTP es obligatorio.
- **Saneado anti-inyección**: texto extraído con `html.parser`, sin fetch de
  páginas ni texto completo; `javascript:`/`data:` rechazados; XML solo vía
  `defusedxml` (XXE seguro por defecto).
- **HTTP saliente endurecido**: host allowlist, sin auto-redirects, límite de
  bytes, bucket + semáforo por proveedor, circuit breaker, retries con jitter;
  claves eliminadas de `source_url` y nunca registradas.
- **Salud**: `/health/live`, `/health/ready` (503 si UA de ejemplo o sin
  proveedor usable; reporta proveedores degradados), `/metrics` opcional.

## Calidad

```bash
uv run ruff check . && uv run ruff format --check .
uv run pyright          # strict, 0 errores
uv run pytest           # unit + integración (respx) + contract; live con RUN_LIVE_TESTS=1
uv run pip-audit
```

CI (`.github/workflows/ci.yml`): ruff, format, pyright, pytest y
`docker build` en cada push/PR.

## Alcance y limitaciones

- Índice en memoria del proceso (TTL 24 h): `first_seen_at` reinicia con el
  proceso y no se comparte entre réplicas; PostgreSQL/FTS queda diferido (P1).
- Benzinga no implementado (sin contrato); CNMV no tiene API pública para ello
  y el spec prohíbe scraping.
- Finnhub solo US para `company-news`; el calendario económico cubre US
  (FRED) — otros países se reportan como `unsupported`.
- Sentimiento: `confidence` siempre `null` (no calibrado); solo headline +
  excerpt, sin causalidad ni impacto en precio.
- **ChatGPT**: soporte MCP completo en planes Business/Enterprise (Pro
  permite conectores de lectura); endpoint HTTPS con OAuth tras proxy TLS.
- Solo se devuelven títulos, metadatos y excerpts con el URL original — nunca
  texto completo. Nada de lo devuelto constituye asesoramiento de inversión.

## Documentación

- [docs/tools.md](docs/tools.md) — referencia de las 13 herramientas
- [docs/data-providers.md](docs/data-providers.md) — endpoints, doc oficial y licencias
- [docs/decisions.md](docs/decisions.md) — desviaciones y convenciones

---

## Financial Intelligence MCP

| Repositorio | Rol |
|---|---|
| **financial-news-mcp** (este) | Noticias, filings y macro |
| [portfolio-intelligence-mcp](https://github.com/mier48/portfolio-intelligence-mcp) | Análisis cuantitativo de carteras |
| [market-intelligence-mcp](https://github.com/mier48/market-intelligence-mcp) | Datos de mercado con procedencia |
