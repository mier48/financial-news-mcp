"""Provider adapters: explicit capability declarations, no fake methods."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, TypeVar

from financial_news.models.common import SourceRef

T = TypeVar("T")


@dataclass
class ProviderResult[T]:
    data: T
    source: SourceRef


class NewsProvider:
    """Base for news data adapters. ``capabilities`` is the allowlist of
    operations the adapter actually implements — the service checks it instead
    of calling unimplemented methods."""

    name: str = "base"
    capabilities: frozenset[str] = frozenset()

    def supports(self, capability: str, **context: Any) -> bool:
        return capability in self.capabilities
