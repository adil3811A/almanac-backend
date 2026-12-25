"""For news pages without a feed: find links that sit next to exactly one date.

Class names on these pages are generated and change often, so they are not used.
"""
import re
from datetime import datetime, timezone
from urllib.parse import urljoin

from selectolax.lexbor import LexborHTMLParser as HTMLParser, LexborNode as Node

from ..models import RawItem
from ..text import squash

_DATE = re.compile(
    r"\b(Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)[a-z]*\.? (\d{1,2}), (20\d\d)\b")


def _nearest_date(node: Node) -> datetime | None:
    parent = node.parent
    while parent is not None:
        dates = set(_DATE.findall(parent.text(separator=" ")))
        if len(dates) > 1:
            return None  # climbed past this entry into its neighbours
        if dates:
            month, day, year = dates.pop()
            return datetime.strptime(f"{month} {day} {year}", "%b %d %Y").replace(tzinfo=timezone.utc)
        parent = parent.parent
    return None


def dated_links(source: str, html: str, base: str, link_pattern: str, need_heading: bool) -> list[RawItem]:
    found: dict[str, RawItem] = {}
    for link in HTMLParser(html).css("a[href]"):
        url = urljoin(base, link.attributes["href"] or "")
        if not re.fullmatch(link_pattern, url):
            continue
        heading = link.css_first("h1, h2, h3, h4")
        if need_heading and heading is None:
            continue
        title = squash((heading or link).text(separator=" "))
        # Cards link twice, once as "Learn More" or "FEATURED". The longer text is the title.
        if len(title) < 12 or (url in found and len(title) <= len(found[url].title)):
            continue
        if not (when := _nearest_date(link)):
            continue
        found[url] = RawItem(source=source, url=url, title=title, published_at=when)
    return list(found.values())
