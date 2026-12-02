"""Deterministic local lexicon sentiment (``lexicon-fin/1.1``).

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

VERSION = "lexicon-fin/1.1"
_TOKEN = re.compile(r"[a-z']+")
_CLAUSE = re.compile(r"(?<=[.!?;])\s+|\s+[\u2013\u2014]\s+")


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
    target_entity = target_entity.strip()
    names = {target_entity}
    for entity in article.entities:
        if entity.association_method == "low_confidence":
            continue
        if word_boundary(entity.name, target_entity) or (
            entity.symbol and entity.symbol.casefold() == target_entity.casefold()
        ):
            names.add(entity.name)
    clauses = [
        clause
        for field in (article.title, article.excerpt or "")
        for clause in _CLAUSE.split(field)
        if any(word_boundary(clause, name) for name in names)
    ]
    base: dict[str, Any] = {
        "article_id": article.article_id,
        "target_entity": target_entity,
        "limitations": LIMITATIONS,
        "model_version": VERSION,
    }
    if not clauses:
        return SentimentAssessment(score=None, label="not_mentioned", **base)
    scores = [_score_text(clause) for clause in clauses]
    pos = sum(positive for positive, _ in scores)
    neg = sum(negative for _, negative in scores)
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
