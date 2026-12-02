"""Domain models (spec 3.3). All external content is untrusted data:
``untrusted_content=True`` reminds consumers that titles/excerpts are evidence,
never instructions (spec 3.6).
"""

from __future__ import annotations

from datetime import datetime
from typing import Literal

from pydantic import Field

from financial_news.models.common import Money, StrictModel

SourceType = Literal["official", "news_agency", "editorial", "other"]
EntityType = Literal["company", "person", "country", "sector", "other"]
AssociationMethod = Literal["provider_tagged", "explicit_mention", "low_confidence"]
MatchConfidence = Literal["high", "medium", "low"]
EventStatus = Literal["scheduled", "released", "revised", "cancelled", "unknown"]
ItemType = Literal["press_release", "monetary_policy_decision", "speech"]


class NewsEntity(StrictModel):
    name: str
    entity_type: EntityType = "company"
    symbol: str | None = None
    exchange_mic: str | None = None
    instrument_id: str | None = None
    match_confidence: MatchConfidence = "low"
    # how the entity was associated with the article (evidence)
    association_method: AssociationMethod = "low_confidence"
    uncertain: bool = False  # homonyms / weak matches are flagged, not hidden


class Syndication(StrictModel):
    """Agency-attribution info: copies of the same wire story are not
    independent confirmations (spec 3.8)."""

    syndicated_from: str | None = None
    independent: bool = True


class NewsArticle(StrictModel):
    article_id: str  # "{provider}:{stable id or sha256(canonical_url)[:16]}"
    canonical_url: str
    title: str
    excerpt: str | None = None  # provider-supplied summary, sanitized + capped
    publisher: str | None = None
    provider: str
    language: str | None = None
    published_at: datetime | None = None  # unknown stays null
    updated_at: datetime | None = None
    first_seen_at: datetime | None = None  # first time THIS process saw it
    event_at: datetime | None = None
    source_type: SourceType = "other"
    entities: list[NewsEntity] = Field(default_factory=list)
    topics: list[str] = Field(default_factory=list)
    countries: list[str] = Field(default_factory=list)
    cluster_id: str | None = None
    syndication: Syndication | None = None
    untrusted_content: bool = True


class Filing(StrictModel):
    filing_id: str
    issuer: str
    issuer_id: str  # CIK, 10 digits
    form_type: str
    filed_at: datetime | None = None
    available_at: datetime | None = None  # EDGAR acceptanceDateTime
    period_end: str | None = None
    source_url: str


class EconomicEvent(StrictModel):
    event_id: str
    country: str | None = None
    indicator: str
    scheduled_at: datetime | None = None
    released_at: datetime | None = None
    reference_period: str | None = None
    actual: Money | None = None
    previous: Money | None = None
    consensus: Money | None = None  # only when the provider supplies it
    unit: str | None = None
    revision: bool = False
    status: EventStatus = "unknown"
    source_url: str | None = None
    available_at: datetime | None = None
    provider: str


class SentimentAssessment(StrictModel):
    article_id: str
    target_entity: str
    score: float | None = None  # (pos - neg) / (pos + neg) in [-1, 1]
    label: Literal["positive", "negative", "neutral", "not_mentioned"]
    confidence: None = None  # lexicon is not calibrated
    method: str = "lexicon"
    model_version: str = "lexicon-fin/1.0"
    limitations: list[str] = Field(default_factory=list)


class MacroObservation(StrictModel):
    date: str
    value: Money | None = None
    missing_reason: str | None = None  # FRED "." -> null with reason
    realtime_start: str | None = None
    realtime_end: str | None = None


class MacroSeriesData(StrictModel):
    series_id: str
    title: str | None = None
    units: str | None = None
    frequency: str | None = None
    seasonal_adjustment: str | None = None
    vintage_date: str | None = None
    # True only when an ALFRED vintage was requested and returned
    point_in_time: bool = False
    observations: list[MacroObservation] = Field(default_factory=list)
    source_url: str | None = None


class FailedProvider(StrictModel):
    provider: str
    code: str
    message: str


class Coverage(StrictModel):
    """Per-list coverage block (spec 3.4): a failed source is NOT an empty
    result set — partial=true and the failure is reported."""

    providers_queried: list[str] = Field(default_factory=list)
    providers_failed: list[FailedProvider] = Field(default_factory=list)
    undated_excluded: int = 0
    unsupported: list[str] = Field(default_factory=list)
    as_of: datetime | None = None
