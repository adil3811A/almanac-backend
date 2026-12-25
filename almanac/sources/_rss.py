import calendar
from datetime import datetime, timezone

import feedparser

from ..models import RawItem
from ..text import squash, strip_html


def parse_feed(source: str, content: bytes) -> list[RawItem]:
    items = []
    for entry in feedparser.parse(content).entries:
        when = entry.get("published_parsed") or entry.get("updated_parsed")
        if not (when and entry.get("link") and entry.get("title")):
            continue
        items.append(RawItem(
            source=source,
            url=entry.link,
            title=squash(strip_html(entry.title)),
            published_at=datetime.fromtimestamp(calendar.timegm(when), timezone.utc),
            text=strip_html(entry.get("summary", "")),
        ))
    return items
