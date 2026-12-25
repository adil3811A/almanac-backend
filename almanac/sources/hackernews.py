"""Recent popular Hacker News posts, narrowed to AI news here.

Searching Algolia for "AI" misses posts like "GLM-5.4 Weights Released" and matches
words like "air", so we fetch every popular post and filter by the configured words.
"""
import re
from datetime import datetime, timedelta, timezone

from ..fetch import Fetcher
from ..models import RawItem
from ..settings import Config, HackerNewsConfig
from ..text import on_domain, squash

NAME = "hackernews"
LABEL = "Hacker News"
OFFICIAL = False
URL = "https://hn.algolia.com/api/v1/search_by_date"


def _any_word(words: list[str], flags: int = 0) -> re.Pattern:
    return re.compile(r"(?<!\w)(?:" + "|".join(map(re.escape, words)) + r")(?!\w)", flags)


def is_ai_news(title: str, url: str, config: HackerNewsConfig, year: int) -> bool:
    if title.lower().startswith(tuple(p.lower() for p in config.skip_title_prefixes)):
        return False
    if on_domain(url, config.skip_domains):
        return False
    # Hacker News marks old articles with their year: "How it works (2021)".
    old = re.search(r"\((20\d\d|19\d\d)\)", title)
    if old and int(old[1]) < year:
        return False
    return bool(
        on_domain(url, config.ai_domains)
        or _any_word(config.keywords_exact).search(title)
        or _any_word(config.keywords, re.I).search(title)
    )


def parse(data: dict, config: HackerNewsConfig) -> list[RawItem]:
    items = []
    for hit in data["hits"]:
        title, url = squash(hit.get("title") or ""), hit.get("url")
        when = datetime.fromtimestamp(hit["created_at_i"], timezone.utc)
        if not url or not is_ai_news(title, url, config, when.year):
            continue
        items.append(RawItem(
            source=NAME, url=url, title=re.sub(r"\s*\[(pdf|video)\]$", "", title), published_at=when,
            points=hit.get("points") or 0, comments=hit.get("num_comments") or 0,
        ))
    return items


def collect(fetcher: Fetcher, config: Config, now: datetime) -> list[RawItem]:
    since = int((now - timedelta(hours=config.collect.window_hours)).timestamp())
    data = fetcher.get(URL, params={
        "tags": "story", "hitsPerPage": 1000,
        "numericFilters": f"created_at_i>{since},points>={config.hackernews.min_points}",
    }).json()
    return parse(data, config.hackernews)
