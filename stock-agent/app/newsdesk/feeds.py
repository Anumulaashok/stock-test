"""RSS and Atom parsing into plain items. Feed text is data: nothing in
it is executed or followed."""

import hashlib
import html
import re
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime

_TAG = re.compile(r"<[^>]+>")
_ATOM = "{http://www.w3.org/2005/Atom}"


@dataclass(frozen=True)
class FeedItem:
    id: str
    title: str
    summary: str
    link: str
    published_at: datetime | None


def _clean(text: str | None, limit: int) -> str:
    return re.sub(r"\s+", " ", html.unescape(_TAG.sub(" ", text or ""))).strip()[:limit]


def _when(text: str | None) -> datetime | None:
    if not text:
        return None
    text = text.strip()
    try:
        dt = parsedate_to_datetime(text)
    except (TypeError, ValueError):
        try:
            dt = datetime.fromisoformat(text.replace("Z", "+00:00"))
        except ValueError:
            return None
    # stored as UTC: SQLite keeps wall time and drops the zone
    return (dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)).astimezone(timezone.utc)


_NSE_FILING = re.compile(r"/corporate/([A-Z0-9&-]+)_\d")


def filing_symbol(link: str) -> str | None:
    """NSE names each filing's file after the company's symbol."""
    m = _NSE_FILING.search(link)
    return m.group(1) if m else None


def item_id(link: str, title: str) -> str:
    return hashlib.sha1(f"{link.strip()}|{title.strip()}".encode()).hexdigest()


def parse_feed(body: bytes) -> list[FeedItem]:
    try:
        root = ET.fromstring(body)
    except ET.ParseError:
        return []
    items: list[FeedItem] = []
    for node in root.iter("item"):
        title = _clean(node.findtext("title"), 500)
        link = (node.findtext("link") or "").strip()
        if not title or not link:
            continue
        items.append(FeedItem(item_id(link, title), title, _clean(node.findtext("description"), 2000), link, _when(node.findtext("pubDate"))))
    for node in root.iter(f"{_ATOM}entry"):
        title = _clean(node.findtext(f"{_ATOM}title"), 500)
        link_node = node.find(f"{_ATOM}link")
        link = (link_node.get("href") if link_node is not None else "") or ""
        if not title or not link:
            continue
        items.append(FeedItem(item_id(link, title), title, _clean(node.findtext(f"{_ATOM}summary"), 2000), link, _when(node.findtext(f"{_ATOM}updated"))))
    return items
