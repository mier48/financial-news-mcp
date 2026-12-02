"""Per-tool ``data`` payload models."""

from __future__ import annotations

from datetime import datetime
from typing import Any

from pydantic import Field

from financial_news.models.common import Methodology, StrictModel
from financial_news.models.domain import (
    Coverage,
    EconomicEvent,
    Filing,
    MacroSeriesData,
    NewsArticle,
    SentimentAssessment,
)


class ArticlesData(StrictModel):
    articles: list[NewsArticle]
    coverage: Coverage


class ClusteredArticlesData(StrictModel):
    articles: list[NewsArticle]
    clusters: list[dict[str, Any]] = Field(default_factory=list)
    coverage: Coverage


class ArticleData(StrictModel):
    article: NewsArticle


class FilingsData(StrictModel):
    filings: list[Filing]
    issuer_id: str
    coverage: Coverage


class CalendarData(StrictModel):
    events: list[EconomicEvent]
    coverage: Coverage


class UpdatesData(StrictModel):
    updates: list[NewsArticle]
    coverage: Coverage


class MacroData(StrictModel):
    series: MacroSeriesData


class ClusterData(StrictModel):
    cluster_id: str
    articles: list[NewsArticle]
    sources_count: int
    independent_sources: int
    first_seen_at: datetime | None = None
    corroboration_note: str


class SentimentData(StrictModel):
    assessments: list[SentimentAssessment]
    methodology: Methodology


class RelatedAssetsData(StrictModel):
    explicit: list[dict[str, Any]] = Field(default_factory=list)
    inferred: list[dict[str, Any]] = Field(default_factory=list)
    note: str
