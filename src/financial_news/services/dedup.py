"""Deduplication and clustering (spec 3.5/3.8).

Duplicates by provider id, canonical URL or normalized-title hash within a
48h window are grouped into one cluster keeping ALL sources. ``cluster_id`` is
a stable hash of the cluster representative (provider id or canonical URL of
the earliest-published member). ``independent_sources`` counts distinct
publishers that are not syndicating the same agency copy.
"""

from __future__ import annotations

import hashlib
from datetime import timedelta

from financial_news.models.domain import NewsArticle, Syndication
from financial_news.services.sanitize import detect_syndication, normalized_title_key

DEDUP_WINDOW = timedelta(hours=48)


def article_cluster_key(article: NewsArticle) -> str:
    return hashlib.sha256(article.article_id.encode()).hexdigest()[:16]


def assign_clusters(articles: list[NewsArticle]) -> list[NewsArticle]:
    """Group near-duplicates; sets cluster_id, syndication info and returns the
    articles (all members kept — nothing is dropped)."""
    # index candidates by dedup keys
    by_url: dict[str, int] = {}
    by_title: dict[str, int] = {}
    by_pid: dict[str, int] = {}
    rep: list[int] = []  # cluster representative index per cluster
    cluster_of = [-1] * len(articles)

    ordered = sorted(
        range(len(articles)),
        key=lambda i: (articles[i].published_at is None, articles[i].published_at or 0),
    )
    for i in ordered:
        a = articles[i]
        url_key = a.canonical_url
        title_key = normalized_title_key(a.title)
        pid_key = a.article_id

        target: int | None = None
        for key, idx in ((pid_key, by_pid), (url_key, by_url), (title_key, by_title)):
            if key in idx:
                target = idx[key]
                break
        if target is None:
            rep.append(i)
            target = len(rep) - 1
        else:
            rep_i = rep[target]
            ref = articles[rep_i]
            # outside the 48h window relative to the representative -> new cluster
            if (
                a.published_at
                and ref.published_at
                and abs(a.published_at - ref.published_at) > DEDUP_WINDOW
            ):
                rep.append(i)
                target = len(rep) - 1
        cluster_of[i] = target
        by_pid.setdefault(pid_key, target)
        by_url.setdefault(url_key, target)
        by_title.setdefault(title_key, target)

    for i, a in enumerate(articles):
        rep_i = rep[cluster_of[i]]
        cluster_hash = hashlib.sha256(articles[rep_i].article_id.encode()).hexdigest()[:16]
        a.cluster_id = f"cl_{cluster_hash}"
        synd_from = detect_syndication(a.excerpt, a.title)
        a.syndication = Syndication(syndicated_from=synd_from, independent=synd_from is None)
    return articles


def cluster_stats(members: list[NewsArticle]) -> tuple[int, int]:
    """(total sources, independent sources). Syndicated copies of the same
    agency copy are not independent confirmations."""
    publishers = {m.publisher or m.provider for m in members}
    independent = {
        m.publisher or m.provider
        for m in members
        if m.syndication is None or m.syndication.independent
    }
    # syndicated copies still add diversity of outlet but not corroboration
    return len(publishers), len(independent) or len(publishers)
