# Herramientas — financial-news-mcp

Todas las herramientas son `read_only`, `idempotent`, `open_world` y devuelven
el sobre estándar (`status`, `data`, `sources`, `warnings`, `pagination`,
`coverage` dentro de `data` cuando aplica). Paginación por cursor opaco.
Límites: ventana general 30 días (`NEWS_LOOKBACK_DAYS`), filings 90 días
(`NEWS_FILINGS_LOOKBACK_DAYS`), `limit` por defecto 50, máximo 100
(`NEWS_MAX_RESULTS`). Orden estable: `published_at` desc, `article_id`.

Códigos de error: `INVALID_INPUT`, `NOT_FOUND`, `RATE_LIMITED`,
`UPSTREAM_UNAVAILABLE`, `DATA_NOT_ENTITLED`, `STALE_DATA`,
`UNAUTHORIZED`, `COMPUTATION_LIMIT`, `INTERNAL_ERROR`, `AUTH_REQUIRED`,
`FORBIDDEN`.

## P0

### news_get_latest

- Params: `since` (datetime, oblig.), `until`, `topics[]`, `languages[]`, `limit`, `cursor`.
- Finnhub `/news?category=general` + GDELT cuando `topics` no está vacío.
- La ventana es un filtro sobre el feed reciente. La respuesta indica cobertura
  parcial si el feed no alcanza el inicio pedido. Con `languages`, solo se
  admiten artículos cuyo idioma está identificado.
- Artículos sin `published_at` se excluyen (contados en
  `coverage.undated_excluded`); URLs no http(s) → descartados con warning
  `ARTICLE_DROPPED`.

### news_search

- Params: `query`, `start`, `end`, `source_types[]`, `languages[]`,
  `sort` (`date`|`relevance`), `limit`, `cursor`.

- Solo GDELT (Finnhub no permite búsqueda libre). `date`→DateDesc,
  `relevance`→HybridRel. `seendate` de GDELT es tiempo de indexación:
  `published_at` queda `null`, `first_seen_at` lleva el seendate.

### news_get_company_news

- Params: `company_name` (oblig.), `instrument_id` (`CC:SYMBOL:MIC`), `symbol`,
  `exchange_mic`, `start`, `end`, `limit`, `cursor`.

- Finnhub `/company-news` solo MICs de EE. UU.; MIC extranjero →
  `coverage.unsupported`. GDELT con `"company_name"` entrecomillado.

- Cada entidad lleva evidencia: `provider_tagged` > `explicit_mention` >
  `low_confidence` (`uncertain=true`). Warning `HOMONYM_RISK` para nombres
  de palabra común sin sufijo legal.

### news_get_article / news_get_event_cluster

- Leen el índice en memoria del proceso (artículos indexados al ser devueltos
  por otras tools; TTL `NEWS_ARTICLE_INDEX_TTL_HOURS`, reinicio al reiniciar).

- Id desconocido → `NOT_FOUND` con mensaje explicando el alcance del índice.
- El cluster devuelve `sources_count`, `independent_sources` (las copias
  sindicadas no corroboran) y `corroboration_note`.

### news_get_company_filings

- Params: `issuer_id` (CIK de 10 dígitos o ticker), `start`, `end`,
  `form_types[]`, `limit`, `cursor`.

- Ticker → CIK vía `company_tickers.json` (caché 24 h, warning
  `TICKER_RESOLVED`). `filings.recent` + ficheros en `filings.files` cuando el
  rango lo requiere. `source_url` = Archives del documento primario;
  `available_at` = `acceptanceDateTime`.

## P1

### news_get_sector_news

- `sector` contra allowlist GICS (technology, financials, energy,
  health_care, industrials, materials, consumer_discretionary,
  consumer_staples, communication_services, real_estate, utilities);
  `region` → filtro `sourcecountry` de GDELT. Warning
  `SECTOR_KEYWORDS_APPROXIMATION`.

### news_get_geopolitical_news

- `topics` allowlist: conflict, sanctions, elections, trade, central_banks,
  energy_security. `countries` ISO-3166 alpha-2 filtra post-normalización.

### news_get_economic_calendar

- FRED `releases/dates` (US): fecha programada, con estado `unknown`
  si ya pasó. Se excluyen las entradas diarias de `FOMC Press Release`.
  [Calendario oficial del FOMC](https://www.federalreserve.gov/monetarypolicy/fomccalendars.htm).
- Finnhub `/calendar/economic` si hay clave y derecho (403 →
  `coverage.unsupported`, no error). `consensus` solo si el proveedor lo da.

- Países distintos de US → `coverage.unsupported` (FRED es US-céntrico).
- `indicators` filtra por nombre exacto (case-insensitive).

### news_get_central_bank_updates

- `institutions ⊆ [ecb, fed]`; feeds RSS oficiales parseados con defusedxml.
- Tipo por feed/título: `press_release`, `monetary_policy_decision`, `speech`
  (en `topics`). `source_type: official`.

### news_get_macro_series

- `series_id` `[A-Za-z0-9_]{1,32}`, `start`, `end`, `vintage_date` opcional
  (YYYY-MM-DD → ALFRED `realtime_start=realtime_end`).

- Sin vintage → `point_in_time=false` + warning `LATEST_REVISION`;
  con vintage → `point_in_time=true` + warning `POINT_IN_TIME`.

- Se admite el histórico disponible en FRED/ALFRED para el rango solicitado.
- `"."` de FRED → `value=null`, `missing_reason="missing"`.

## P2

### news_get_news_sentiment

- `article_ids[]` (máx. 50) + `target_entity`. Solo artículos del índice.
- `lexicon-fin/1.1`: `score=(pos-neg)/(pos+neg)` en [-1,1] sobre las
  cláusulas que mencionan la entidad, con ventana de
  negación de 3 palabras; umbrales documentados en `lexicon.py`.
  `confidence` siempre `null` (no calibrado). `not_mentioned` si la entidad
  no aparece. Warning `ARTICLES_NOT_INDEXED` para ids ajenos.

### news_get_related_assets

- `article_id` XOR `cluster_id` (validado). Devuelve `explicit` (tags del
  proveedor + menciones exactas con método) e `inferred: []` — sin
  asignación fuzzy de tickers.

## Cobertura y modo "partial"

`coverage.providers_queried`, `providers_failed` (code+message),
`unsupported`, `undated_excluded`, `as_of`. Si algún proveedor falla, el
sobre devuelve `status="partial"` — nunca "sin noticias" cuando una fuente
falló.
