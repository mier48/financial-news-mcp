"""Central-bank RSS adapter (official feeds only).

ECB (https://www.ecb.europa.eu/home/html/rss.en.html):
- ``/rss/press.html``    press releases, speeches, interviews, transcripts
- ``/rss/statpress.html`` statistical press releases
- ``/rss/blog.html``     blog posts
Federal Reserve (https://www.federalreserve.gov/feeds/feeds.htm):
- ``/feeds/press_all.xml``      all press releases
- ``/feeds/press_monetary.xml`` monetary-policy press releases
- ``/feeds/speeches.xml``       speeches & testimony

All XML is parsed with ``defusedxml`` (XXE/entity-expansion safe). Item type is
classified by feed: monetary_policy_decision | speech | press_release (ECB's
combined press feed is split by title keywords — documented approximation).
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import UTC, datetime
from email.utils import parsedate_to_datetime

import defusedxml.ElementTree as ET

from financial_news.infrastructure.errors import AppError, ErrorCode
from financial_news.infrastructure.http import ProviderHttp
from financial_news.models.common import SourceRef, sanitize_url
from financial_news.models.domain import ItemType
from financial_news.providers.base import NewsProvider, ProviderResult

FEEDS: dict[str, dict[str, tuple[str, ItemType]]] = {
    "ecb": {
        "press": ("/rss/press.html", "press_release"),
        "statpress": ("/rss/statpress.html", "press_release"),
        "blog": ("/rss/blog.html", "press_release"),
    },
    "fed": {
        "press_all": ("/feeds/press_all.xml", "press_release"),
        "press_monetary": ("/feeds/press_monetary.xml", "monetary_policy_decision"),
        "speeches": ("/feeds/speeches.xml", "speech"),
    },
}

_ECB_SPEECH_HINTS = re.compile(
    r"^(speech|interview|keynote|lecture|introductory statement|hearing)\b", re.I
)
_ECB_DECISION_HINTS = re.compile(
    r"monetary policy decision|governing council.*(decide|decision)|"
    r"decisions? (on|of) interest rate",
    re.I,
)


@dataclass
class RssItem:
    institution: str
    feed: str
    item_type: ItemType
    title: str
    link: str
    description: str
    published_at: datetime | None
    guid: str


class RssProvider(NewsProvider):
    """One adapter serving the ECB and the Fed official feeds."""

    def __init__(self, ecb_http: ProviderHttp | None, fed_http: ProviderHttp | None) -> None:
        self._clients = {"ecb": ecb_http, "fed": fed_http}
        caps = set()
        if ecb_http is not None:
            caps.add("ecb_updates")
        if fed_http is not None:
            caps.add("fed_updates")
        self.capabilities = frozenset(caps)
        self.name = "central_banks"

    def _classify(self, institution: str, feed: str, title: str) -> ItemType:
        base = FEEDS[institution][feed][1]
        if institution == "ecb" and feed == "press":
            if _ECB_SPEECH_HINTS.search(title):
                return "speech"
            if _ECB_DECISION_HINTS.search(title):
                return "monetary_policy_decision"
        return base

    async def fetch(
        self, institution: str, feeds: list[str] | None = None
    ) -> ProviderResult[list[RssItem]]:
        http = self._clients.get(institution)
        if http is None or institution not in FEEDS:
            raise AppError(
                ErrorCode.DATA_NOT_ENTITLED, f"Institution not configured: {institution}"
            )
        items: list[RssItem] = []
        source_url: str | None = None
        for feed_name in feeds or list(FEEDS[institution]):
            path = FEEDS[institution][feed_name][0]
            response = await http.get(path)
            source_url = source_url or sanitize_url(str(response.url))
            try:
                root = ET.fromstring(response.text)
            except ET.ParseError as exc:
                raise AppError(
                    ErrorCode.UPSTREAM_UNAVAILABLE,
                    f"{institution}: malformed RSS feed",
                ) from exc
            for item in root.iter("item"):
                title = item.findtext("title") or ""
                pub = item.findtext("pubDate")
                try:
                    published = parsedate_to_datetime(pub).astimezone(UTC) if pub else None
                except (TypeError, ValueError):
                    published = None
                items.append(
                    RssItem(
                        institution=institution,
                        feed=feed_name,
                        item_type=self._classify(institution, feed_name, title),
                        title=title,
                        link=item.findtext("link") or "",
                        description=item.findtext("description") or "",
                        published_at=published,
                        guid=item.findtext("guid") or item.findtext("link") or "",
                    )
                )
        return ProviderResult(items, SourceRef(provider=self.name, source_url=source_url))
