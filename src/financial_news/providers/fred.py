"""FRED/ALFRED adapter (docs: https://fred.stlouisfed.org/docs/api/fred/).

Endpoints used (base https://api.stlouisfed.org/fred, ``api_key`` +
``file_type=json`` — the key is stripped from ``source_url``):
- ``GET /fred/series?series_id``                    -> units/frequency/seasonal adj.
- ``GET /fred/series/observations?series_id&observation_start&observation_end``
  with ``realtime_start=realtime_end=<vintage>`` for point-in-time (ALFRED)
- ``GET /fred/releases/dates``                      -> scheduled release calendar

FRED is US-centric: only US coverage is provided by the calendar; other
countries are reported as unsupported (never fabricated). ``"."`` values are
missing observations -> null with reason.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal, InvalidOperation
from typing import Any

from financial_news.infrastructure.http import ProviderHttp
from financial_news.models.common import SourceRef, sanitize_url
from financial_news.models.domain import MacroObservation, MacroSeriesData
from financial_news.providers.base import NewsProvider, ProviderResult


class FredProvider(NewsProvider):
    name = "fred"
    capabilities = frozenset({"macro_series", "economic_calendar"})

    def __init__(self, http: ProviderHttp, api_key: str) -> None:
        self._http = http
        self._key = api_key

    async def _get(self, path: str, params: dict[str, Any]) -> tuple[dict[str, Any], SourceRef]:
        response = await self._http.get(
            path, params={**params, "api_key": self._key, "file_type": "json"}
        )
        url = sanitize_url(str(response.url))
        return response.json(), SourceRef(provider=self.name, source_url=url)

    async def series_info(self, series_id: str) -> tuple[dict[str, Any], SourceRef]:
        data, source = await self._get("/fred/series", {"series_id": series_id})
        series = data.get("seriess") or []
        return (series[0] if series else {}, source)

    async def observations(
        self,
        series_id: str,
        start: date,
        end: date,
        vintage: str | None,
    ) -> ProviderResult[MacroSeriesData]:
        params: dict[str, Any] = {
            "series_id": series_id,
            "observation_start": start.isoformat(),
            "observation_end": end.isoformat(),
        }
        if vintage:
            params["realtime_start"] = vintage
            params["realtime_end"] = vintage
        data, source = await self._get("/fred/series/observations", params)
        info, _ = await self.series_info(series_id)
        obs: list[MacroObservation] = []
        for o in data.get("observations", []):
            raw = o.get("value")
            try:
                value = Decimal(raw) if raw not in (None, ".") else None
            except InvalidOperation:
                value = None
            obs.append(
                MacroObservation(
                    date=o.get("date", ""),
                    value=value,
                    missing_reason="missing" if value is None else None,
                    realtime_start=o.get("realtime_start"),
                    realtime_end=o.get("realtime_end"),
                )
            )
        return ProviderResult(
            MacroSeriesData(
                series_id=series_id,
                title=info.get("title"),
                units=info.get("units"),
                frequency=info.get("frequency"),
                seasonal_adjustment=info.get("seasonal_adjustment"),
                vintage_date=vintage,
                point_in_time=bool(vintage),
                observations=obs,
                source_url=source.source_url,
            ),
            source,
        )

    async def release_dates(self, start: date, end: date) -> ProviderResult[list[dict[str, Any]]]:
        data, source = await self._get(
            "/fred/releases/dates",
            {"limit": "1000", "include_release_dates_with_no_data": "true"},
        )
        rows = [
            r
            for r in data.get("release_dates", [])
            if start <= date.fromisoformat(r["date"]) <= end
        ]
        return ProviderResult(rows, source)
