"""Deterministic local lexicon sentiment (``lexicon-fin/1.0``).

score = (pos - neg) / (pos + neg) in [-1, 1]; a negation flips the polarity of
the next ``NEGATION_WINDOW`` words. ``confidence`` is always null — the model
is not calibrated. Target entity must be mentioned, else ``not_mentioned``.
"""

from __future__ import annotations

import re
from typing import Any

from financial_news.models.domain import NewsArticle, SentimentAssessment
from financial_news.services.entities import word_boundary
from financial_news.services.lexicon import (
    LIMITATIONS,
    NEGATION_WINDOW,
    NEGATIONS,
    NEGATIVE,
    NEGATIVE_THRESHOLD,
    POSITIVE,
    POSITIVE_THRESHOLD,
)

_TOKEN = re.compile(r"[a-z']+")


def _score_text(text: str) -> tuple[int, int]:
    tokens = _TOKEN.findall(text.lower())
    pos = neg = 0
    negate_until = -1
    for i, tok in enumerate(tokens):
        if tok in NEGATIONS:
            negate_until = i + NEGATION_WINDOW
            continue
        flipped = i <= negate_until
        if tok in POSITIVE:
            neg += 1 if flipped else 0
            pos += 0 if flipped else 1
        elif tok in NEGATIVE:
            pos += 1 if flipped else 0
            neg += 0 if flipped else 1
    return pos, neg


def assess(article: NewsArticle, target_entity: str) -> SentimentAssessment:
    text = " ".join(p for p in (article.title, article.excerpt) if p)
    mentioned = word_boundary(text, target_entity) or any(
        word_boundary(e.name, target_entity) or word_boundary(text, e.name)
        for e in article.entities
    )
    base: dict[str, Any] = {
        "article_id": article.article_id,
        "target_entity": target_entity,
        "limitations": LIMITATIONS,
    }
    if not mentioned:
        return SentimentAssessment(score=None, label="not_mentioned", **base)
    pos, neg = _score_text(text)
    if pos + neg == 0:
        return SentimentAssessment(score=0.0, label="neutral", **base)
    score = (pos - neg) / (pos + neg)
    label = (
        "positive"
        if score >= POSITIVE_THRESHOLD
        else "negative"
        if score <= NEGATIVE_THRESHOLD
        else "neutral"
    )
    return SentimentAssessment(score=round(score, 4), label=label, **base)
