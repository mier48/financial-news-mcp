# Decisiones — financial-news-mcp

Desviaciones y decisiones de diseño respecto al spec §3 (+§1, §5).

1. **`INTERNAL_ERROR` añadido a la lista de códigos del spec** (retryable=false,
   mensaje genérico): las excepciones inesperadas no se reportan como
   `COMPUTATION_LIMIT`.
2. **Errores de validación de argumentos del SDK**: `StructuredErrorMCPServer`
   (subclase de `MCPServer`) reescribe los `ToolError` de validación de
   argumentos al payload `{code: INVALID_INPUT, message, retryable:false,
   request_id, details:{fields:[...]}}` — solo nombres de campo, sin valores.
3. **Errores de validación de pydantic en la tool**: `err.errors()` sin url,
   contexto ni inputs — los valores del usuario no se devuelven.
4. **Sin PostgreSQL en MVP**: índice de artículos en memoria
   (`NEWS_ARTICLE_INDEX_MAX`, TTL `NEWS_ARTICLE_INDEX_TTL_HOURS`).
   `first_seen_at` = primera observación EN ESTE PROCESO — se reinicia al
   reiniciar y no se comparte entre réplicas. P1 (ingestión + FTS persistente)
   queda diferido.
5. **Benzinga y CNMV no implementados**: Benzinga sin contrato/clave; CNMV no
   expone API pública para ello y el spec prohíbe scraping.
6. **GDELT `seendate` ≠ fecha de publicación**: `published_at=null`,
   `first_seen_at`=seendate. Los artículos sin fecha se excluyen de
   `news_get_latest` y se cuentan en `undated_excluded`.
7. **Finnhub `/calendar/economic` opcional**: 403 → `coverage.unsupported`
   (información de cobertura, no error). El consenso solo se devuelve si el
   proveedor lo suministra (`estimate`).
8. **FRED US-céntrico**: otros países en `news_get_economic_calendar` →
   `coverage.unsupported`, no error.
9. **Dedup**: por id de proveedor, URL canónica y hash de título normalizado
   (lowercase, sin puntuación ni sufijo de editorial) en ventana de 48 h.
   `cluster_id` = hash estable del representante; se conservan TODAS las
   fuentes. Sindicación detectada por atribución "(Reuters)", "— AP", etc.:
   las copias sindicadas no cuentan como corroboración independiente.
10. **Asociación de entidades**: `provider_tagged` (campo `related` de
    Finnhub) > `explicit_mention` (nombre/símbolo exacto con límites de
    palabra) > `low_confidence` (`uncertain=true`). Heurística de homónimos:
    palabra común de un solo token sin sufijo legal → `HOMONYM_RISK`.
    Nunca asignación fuzzy de tickers.
11. **Saneado**: extracción de texto con `html.parser` (stdlib), entidades
    desescapadas, control/zero-width/bidi eliminados, título ≤ 300 chars,
    excerpt ≤ `NEWS_EXCERPT_MAX_CHARS`. Solo resúmenes del proveedor; nunca
    se descargan páginas ni se devuelve texto completo. El contenido es data
    (`untrusted_content: true`), jamás instrucciones/logs/descripciones.
12. **URL canónica**: solo http(s), sin parámetros de tracking
    (utm_*, fbclid, gclid, mc_cid, mc_eid, ref, cmpid), host en minúsculas,
    sin fragmento. `javascript:`/`data:` → artículo descartado con warning.
13. **XML/RSS con defusedxml**; feed malformado → `UPSTREAM_UNAVAILABLE`
    registrado en `providers_failed` (el resto de instituciones sigue
    respondiendo → `status="partial"`).
14. **Sector/geopolítica por queries allowlist** (mapa GICS → keywords y
    temas → expresiones GDELT); aproximación documentada con warning
    `SECTOR_KEYWORDS_APPROXIMATION`.
15. **Finnhub company-news solo US**: MIC no-US → `coverage.unsupported`;
    se sigue consultando GDELT por nombre.
16. **Sentimiento `lexicon-fin/1.1`**: léxico curado y versionado; score
    `(pos-neg)/(pos+neg)` con ventana de negación 3; umbrales ±0.2;
    `confidence=null` (no calibrado); limitaciones explícitas.
17. **`article_id` = `{provider}:{id estable | sha256(canonical_url)[:16]}`**;
    `filing_id` = `sec_edgar:{accession}`.
18. **`source_type`**: mapa estático editorial→tipo (agencias → `news_agency`,
    SEC/ECB/Fed/FRED → `official`); por defecto `other`.
