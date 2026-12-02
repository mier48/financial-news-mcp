# Proveedores de datos — financial-news-mcp

Todos los endpoints usados y su documentación oficial. Ninguna URL devuelta
incluye claves (se sanea con `sanitize_url`).

## Finnhub — <https://finnhub.io/docs/api>

Base `https://finnhub.io/api/v1`, clave por cabecera `X-Finnhub-Token`.

| Endpoint | Uso |
| --- | --- |
| `GET /news?category=general` | `news_get_latest` |
| `GET /company-news?symbol&from&to` | `news_get_company_news` (solo símbolos US) |
| `GET /calendar/economic?from&to` | `news_get_economic_calendar` (merge si con derecho) |

Limitaciones: `company-news` solo cubre símbolos estadounidenses (MICs no-US →
`coverage.unsupported`); `/calendar/economic` puede no estar incluido en el
plan (403 → `coverage.unsupported`, no error). Finnhub no ofrece búsqueda
libre de noticias → `news_search` usa solo GDELT.

## SEC EDGAR — <https://www.sec.gov/search-filings/edgar-application-programming-interfaces>

Requiere `NEWS_SEC_USER_AGENT` con contacto real (fair access ≤ 10 req/s;
límite interno 540 req/min).

| Endpoint | Uso |
| --- | --- |
| `GET https://www.sec.gov/files/company_tickers.json` | ticker → CIK (caché 24 h) |
| `GET https://data.sec.gov/submissions/CIK{10d}.json` | `filings.recent` + `filings.files` |

`source_url` del filing = Archives del documento primario
(`https://www.sec.gov/Archives/edgar/data/{cik}/{accession-sin-guiones}/{primaryDoc}`);
`available_at` = `acceptanceDateTime`. Si falla la descarga del mapa, el MCP
puede usar una copia reciente de la caché para un ticker conocido. Los CIK
numéricos se consultan directamente en `data.sec.gov`.

## GDELT DOC 2.0 — <https://blog.gdeltproject.org/gdelt-doc-2-0-api-debuts/>

`GET https://api.gdeltproject.org/api/v2/doc/doc` con `mode=artlist`,
`format=json`, `startdatetime`/`enddatetime` (yyyyMMddHHmmss UTC),
`maxrecords` ≤ 250 y `sort` (DateDesc | HybridRel).
`sourcelang`, `sourcecountry` y `theme` van dentro de `query`. Se limita
a un intento por consulta. Con `NEWS_CACHE_ENABLED=true`, los resultados
se reutilizan durante `NEWS_TTL_ARTICLE_SECONDS`.

Semántica: `seendate` es **tiempo de indexación de GDELT**, no de
publicación → los artículos llevan `published_at=null` y `first_seen_at` con
el seendate; se excluyen de `news_get_latest` (`undated_excluded`).

## FRED/ALFRED — <https://fred.stlouisfed.org/docs/api/fred/>

Base `https://api.stlouisfed.org/fred`, `api_key` + `file_type=json`.

| Endpoint | Uso |
| --- | --- |
| `GET /fred/series/observations` | `news_get_macro_series`; `realtime_start`/`realtime_end` = vintage ALFRED |
| `GET /fred/series` | metadatos: units, frequency, seasonal_adjustment |
| `GET /fred/releases/dates?include_release_dates_with_no_data=true` | `news_get_economic_calendar` |

`"."` en `value` → `null` + `missing_reason="missing"`. FRED es US-céntrico:
otros países → `coverage.unsupported`.

## RSS de bancos centrales (oficiales, parseados con defusedxml)

- ECB (<https://www.ecb.europa.eu/home/html/rss.en.html>):
  `/rss/press.html`, `/rss/statpress.html`, `/rss/blog.html` — clasificados
  como `press_release`, o `monetary_policy_decision`/`speech` por título.
- Federal Reserve (<https://www.federalreserve.gov/feeds/feeds.htm>):
  `/feeds/press_all.xml` (press_release), `/feeds/press_monetary.xml`
  (monetary_policy_decision), `/feeds/speeches.xml` (speech).

## No implementados (documentado en decisions.md)

- **Benzinga**: sin contrato/clave.
- **CNMV**: no hay API pública para esto y el spec prohíbe scraping.

## Licencias y uso del contenido

Solo se devuelven títulos, metadatos y excerpts cortos (≤ 500 chars) junto al
URL original — nunca texto completo ni fetch de páginas. Respetar takedown de
editores vía exclusión de dominio si se solicita.
