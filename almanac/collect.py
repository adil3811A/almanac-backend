"""Step 1: ask every source for its latest items. One failing never stops the rest."""
import logging
import sqlite3
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, time, timedelta, timezone

from . import db
from .fetch import Fetcher
from .models import RawItem, to_iso
from .settings import Config
from .sources import LONG_LIVED, SOURCES
from .text import clean_url

log = logging.getLogger(__name__)


def _settle_time(when: datetime, now: datetime) -> datetime:
    """Several sources give a day but no time, which would look like midnight.

    Treat those as published when we first saw them, or at the end of that day if
    we came later. Otherwise a story from this afternoon already looks 15 hours old.
    """
    when = when.astimezone(timezone.utc)
    if when.time() == time(0):
        return min(when + timedelta(hours=23, minutes=59, seconds=59), now)
    return min(when, now)


def _ask(name: str, fetcher: Fetcher, config: Config, now: datetime) -> tuple[list[RawItem], str | None]:
    try:
        items = SOURCES[name].collect(fetcher, config, now)
        if not items:
            # These sources always list something, so this means the format changed.
            raise ValueError("no items found")
        return items, None
    except Exception as e:  # any surprise from one source must stay with that source
        log.warning("source %s failed: %s: %s", name, type(e).__name__, e)
        return [], f"{type(e).__name__}: {e}"[:500]


def collect(conn: sqlite3.Connection, fetcher: Fetcher, config: Config, now: datetime) -> int:
    """Store new items and refresh the points of known ones. Returns how many sources worked."""
    names = config.sources.enabled
    if unknown := set(names) - set(SOURCES):
        raise ValueError(f"unknown sources in ranking.toml: {', '.join(sorted(unknown))}")
    with ThreadPoolExecutor(max_workers=len(names) or 1) as pool:
        results = list(pool.map(lambda name: _ask(name, fetcher, config, now), names))

    for name, (items, error) in zip(names, results):
        since = now - timedelta(hours=config.collect.official_window_hours if name in LONG_LIVED
                                else config.collect.window_hours)
        # The same link can be posted twice; keep the more popular post.
        fresh: dict[str, RawItem] = {}
        for item in items:
            url = clean_url(item.url)
            if _settle_time(item.published_at, now) >= since and (
                    url not in fresh or item.points > fresh[url].points):
                fresh[url] = item
        with db.transaction(conn):
            conn.execute(
                "INSERT INTO source_runs (source, time, ok, item_count, error) VALUES (?, ?, ?, ?, ?)",
                (name, to_iso(now), error is None, len(items), error))
            for url, item in fresh.items():
                conn.execute(
                    """INSERT INTO raw_items (source, url, title, text, published_at, points, comments, fetched_at)
                       VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                       ON CONFLICT (source, url) DO UPDATE SET
                           points = excluded.points, comments = excluded.comments, fetched_at = excluded.fetched_at""",
                    (name, url, item.title, item.text, to_iso(_settle_time(item.published_at, now)),
                     item.points, item.comments, to_iso(now)))
        log.info("source %s: %d items, %d recent", name, len(items), len(fresh))
    return sum(error is None for _, error in results)
