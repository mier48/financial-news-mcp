"""Entity resolution (spec 3.4): explain HOW an entity was associated —
provider tag, exact mention, or low confidence — and flag homonyms.
Never assign tickers by fuzzy similarity.
"""

from __future__ import annotations

import re
from typing import Any

from financial_news.models.domain import NewsEntity

LEGAL_SUFFIXES = (
    "inc",
    "corp",
    "corporation",
    "ltd",
    "llc",
    "plc",
    "sa",
    "ag",
    "se",
    "nv",
    "spa",
    "gmbh",
    "sarl",
    "holdings",
    "group",
    "co",
    "company",
)

# Very common English words frequently used as company names -> homonym risk
COMMON_WORDS = {
    "apple",
    "amazon",
    "delta",
    "square",
    "block",
    "unity",
    "shell",
    "visa",
    "target",
    "gap",
    "tidal",
    "compass",
    "sprout",
    "rocket",
    "atlas",
    "mercury",
}


def word_boundary(text: str, needle: str) -> bool:
    return re.search(rf"(?<!\w){re.escape(needle.lower())}(?!\w)", text.lower()) is not None


def is_likely_homonym(company_name: str) -> bool:
    """Heuristic: single common word without legal suffix context."""
    words = company_name.strip().lower().split()
    if len(words) > 1 and words[-1] in LEGAL_SUFFIXES:
        return False
    if len(words) == 1 and words[0] in COMMON_WORDS:
        return True
    return all(w not in LEGAL_SUFFIXES for w in words) and len(words) == 1


def resolve_entity(
    company_name: str,
    article_text: str,
    *,
    provider_tagged_symbol: str | None = None,
    symbol: str | None = None,
    exchange_mic: str | None = None,
    instrument_id: str | None = None,
) -> NewsEntity:
    """Association evidence: provider_tagged > explicit_mention > low_confidence."""
    base: dict[str, Any] = {
        "name": company_name,
        "entity_type": "company",
        "symbol": symbol,
        "exchange_mic": exchange_mic,
        "instrument_id": instrument_id,
    }
    homonym = is_likely_homonym(company_name)
    if provider_tagged_symbol:
        return NewsEntity(
            match_confidence="high",
            association_method="provider_tagged",
            uncertain=homonym,
            **base,
        )
    name_hit = word_boundary(article_text, company_name)
    symbol_hit = bool(symbol) and word_boundary(article_text, symbol)
    if name_hit or symbol_hit:
        return NewsEntity(
            match_confidence="high" if name_hit else "medium",
            association_method="explicit_mention",
            uncertain=homonym,
            **base,
        )
    return NewsEntity(
        match_confidence="low",
        association_method="low_confidence",
        uncertain=True,
        **base,
    )
