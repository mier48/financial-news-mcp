"""SEC EDGAR adapter (docs:
https://www.sec.gov/search-filings/edgar-application-programming-interfaces).

Endpoints used:
- ``GET https://www.sec.gov/files/company_tickers.json``  ticker -> CIK (24h cache)
- ``GET https://data.sec.gov/submissions/CIK{10d}.json``  filings.recent +
  ``filings.files`` (older history loaded on demand when the range requires)

Fair access: <= 10 req/s (settings throttle) and a User-Agent with a real
contact is mandatory — readiness fails while it contains ``example.com``.

Filing ``source_url`` = Archives URL of the primary document;
``available_at`` = ``acceptanceDateTime``.
"""

from __future__ import annotations

from datetime import date, datetime
from typing import Any

from financial_news.infrastructure.cache import Cache
from financial_news.infrastructure.errors import AppError, ErrorCode
from financial_news.infrastructure.http import ProviderHttp
from financial_news.models.common import SourceRef, sanitize_url
from financial_news.models.domain import Filing
from financial_news.providers.base import NewsProvider, ProviderResult


class SecEdgarProvider(NewsProvider):
    name = "sec_edgar"
    capabilities = frozenset({"filings"})

    def __init__(
        self,
        www_http: ProviderHttp,
        data_http: ProviderHttp,
        user_agent: str,
        cache: Cache,
        cik_map_ttl: float,
    ) -> None:
        self._www = www_http
        self._data = data_http
        self._ua = user_agent
        self._cache = cache
        self._cik_ttl = cik_map_ttl

    async def _tickers_map(self) -> dict[str, dict[str, Any]]:
        cached = await self._cache.get("edgar:tickers")
        if isinstance(cached, dict):
            return cached
        data = await self._www.get_json(
            "/files/company_tickers.json", headers={"User-Agent": self._ua}
        )
        if not isinstance(data, dict):
            raise AppError(ErrorCode.UPSTREAM_UNAVAILABLE, "SEC returned an invalid ticker map")
        out = {
            str(v["ticker"]).upper(): {"cik": int(v["cik_str"]), "title": v["title"]}
            for v in data.values()
        }
        await self._cache.set("edgar:tickers", out, self._cik_ttl)
        return out

    async def resolve_ticker(self, symbol: str) -> tuple[int, str, bool] | None:
        symbol = symbol.strip().upper()
        try:
            mapping = await self._tickers_map()
        except AppError as exc:
            cached = await self._cache.get_stale("edgar:tickers")
            if isinstance(cached, dict) and (hit := cached.get(symbol)):
                return hit["cik"], hit["title"], True
            raise AppError(
                exc.code,
                f"SEC ticker lookup failed. Use the issuer's numeric CIK instead. {exc.message}",
                retryable=exc.retryable,
            ) from exc
        hit = mapping.get(symbol)
        return (hit["cik"], hit["title"], False) if hit else None

    @staticmethod
    def _archives_url(cik: int, accession: str, primary_doc: str) -> str:
        acc = accession.replace("-", "")
        return f"https://www.sec.gov/Archives/edgar/data/{cik}/{acc}/{primary_doc}"

    async def get_filings(
        self,
        cik: int,
        start: date,
        end: date,
        form_types: list[str] | None = None,
    ) -> ProviderResult[list[Filing]]:
        response = await self._data.get(
            f"/submissions/CIK{cik:010d}.json", headers={"User-Agent": self._ua}
        )
        data = response.json()
        issuer = str(data.get("name", ""))
        source = SourceRef(
            provider=self.name,
            source_url=sanitize_url(str(response.url)),
        )
        forms_wanted = {f.upper() for f in form_types} if form_types else None

        filings = self._collect(data.get("filings", {}).get("recent", {}), cik, issuer)
        # Older history lives in extra files listed under filings.files
        earliest = min((f.filed_at.date() for f in filings if f.filed_at), default=None)
        if earliest is None or earliest > start:
            for entry in data.get("filings", {}).get("files", []):
                filing_from = date.fromisoformat(entry["filingFrom"])
                filing_to = entry.get("filingTo")
                if filing_from > end or (filing_to and date.fromisoformat(filing_to) < start):
                    continue
                resp = await self._data.get(
                    f"/submissions/{entry['name']}", headers={"User-Agent": self._ua}
                )
                filings += self._collect(resp.json(), cik, issuer)

        out = [
            f
            for f in filings
            if f.filed_at is not None
            and start <= f.filed_at.date() <= end
            and (forms_wanted is None or f.form_type.upper() in forms_wanted)
        ]
        out.sort(key=lambda f: (f.filed_at or datetime.min, f.filing_id), reverse=True)
        return ProviderResult(out, source)

    def _collect(self, recent: dict[str, Any], cik: int, issuer: str) -> list[Filing]:
        out: list[Filing] = []
        forms = recent.get("form", [])
        for i, form in enumerate(forms):
            accession = recent["accessionNumber"][i]
            primary = recent.get("primaryDocument", [""] * len(forms))[i]
            filed = recent.get("filingDate", [None] * len(forms))[i]
            accepted = recent.get("acceptanceDateTime", [None] * len(forms))[i]
            out.append(
                Filing(
                    filing_id=f"sec_edgar:{accession}",
                    issuer=issuer,
                    issuer_id=f"{cik:010d}",
                    form_type=str(form),
                    filed_at=datetime.fromisoformat(filed) if filed else None,
                    available_at=(
                        datetime.fromisoformat(accepted.replace("Z", "+00:00"))
                        if accepted
                        else None
                    ),
                    period_end=recent.get("reportDate", [None] * len(forms))[i],
                    source_url=self._archives_url(cik, accession, primary or ""),
                )
            )
        return out
