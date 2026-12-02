"""Bounded in-memory article index (stateless MVP).

Every article returned by any tool is upserted (idempotent by article_id);
``first_seen_at`` is set the first time THIS process observes the article —
it resets on restart and is not shared across replicas (documented in
decisions.md). The deferred P1 design (PostgreSQL FTS + persistent dedup)
replaces this component without changing the tools.
"""

from __future__ import annotations

import time
from dataclasses import dataclass, field
from datetime import UTC, datetime

from financial_news.models.domain import NewsArticle


@dataclass
class ArticleIndex:
    max_entries: int = 10_000
    ttl_hours: float = 24.0
    _articles: dict[str, tuple[float, NewsArticle]] = field(default_factory=dict)
    _clusters: dict[str, set[str]] = field(default_factory=dict)

    def upsert(self, article: NewsArticle, now: float | None = None) -> NewsArticle:
        now = time.time() if now is None else now
        existing = self._articles.get(article.article_id)
        if existing is not None:
            previously_indexed = existing[1]
            if previously_indexed.cluster_id != article.cluster_id:
                self._drop(article.article_id)
            # A broad feed can omit associations already supplied by company news.
            entities = list(article.entities)
            known = {entity.instrument_id or entity.symbol or entity.name for entity in entities}
            entities.extend(
                entity
                for entity in previously_indexed.entities
                if (entity.instrument_id or entity.symbol or entity.name) not in known
            )
            article = article.model_copy(
                update={"first_seen_at": previously_indexed.first_seen_at, "entities": entities}
            )
        elif article.first_seen_at is None:
            article = article.model_copy(update={"first_seen_at": datetime.now(UTC)})
        self._articles[article.article_id] = (now, article)
        if article.cluster_id:
            self._clusters.setdefault(article.cluster_id, set()).add(article.article_id)
        self._evict(now)
        return article

    def get(self, article_id: str, now: float | None = None) -> NewsArticle | None:
        now = time.time() if now is None else now
        entry = self._articles.get(article_id)
        if entry is None:
            return None
        ts, article = entry
        if self._expired(ts, now):
            self._drop(article_id)
            return None
        return article

    def cluster(self, cluster_id: str, now: float | None = None) -> list[NewsArticle]:
        now = time.time() if now is None else now
        out = []
        for aid in sorted(self._clusters.get(cluster_id, ())):
            article = self.get(aid, now)
            if article is not None:
                out.append(article)
        return out

    def _expired(self, ts: float, now: float) -> bool:
        return now - ts > self.ttl_hours * 3600

    def _drop(self, article_id: str) -> None:
        entry = self._articles.pop(article_id, None)
        cluster_id = entry[1].cluster_id if entry else None
        if cluster_id and cluster_id in self._clusters:
            self._clusters[cluster_id].discard(article_id)
            if not self._clusters[cluster_id]:
                del self._clusters[cluster_id]

    def _evict(self, now: float) -> None:
        for aid in [a for a, (ts, _) in self._articles.items() if self._expired(ts, now)]:
            self._drop(aid)
        while len(self._articles) > self.max_entries:
            oldest = min(self._articles, key=lambda a: self._articles[a][0])
            self._drop(oldest)
