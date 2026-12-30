"""Step 2: group items about the same thing into one story."""
import re
import sqlite3
from datetime import datetime, timedelta

from . import db
from .models import from_iso, to_iso
from .settings import Config, MergeConfig
from .sources import SOURCES
from .text import domain, url_key

_FILLER = set("a an and are as at be by for from has have how in is it its new now of on or our that the their "
              "this to up we what why will with you your introducing announcing".split())


def _title_words(title: str) -> set[str]:
    words = re.findall(r"\w+(?:\.\w+)*", title.lower().replace("’", "'").replace("'s", ""))
    return {w for w in words if w not in _FILLER}


def same_title(a: str, b: str, config: MergeConfig) -> bool:
    x, y = _title_words(a), _title_words(b)
    if min(len(x), len(y)) < config.min_title_words:
        return x == y and len(x) > 1
    # "GPT-6.3 is out" and "GPT-6.4 is out" are different news.
    if {w for w in x if w[0].isdigit()} != {w for w in y if w[0].isdigit()}:
        return False
    return len(x & y) / len(x | y) >= config.title_similarity


def source_label(item: sqlite3.Row) -> str:
    """Who published it. For Hacker News that is the linked site, not Hacker News."""
    return domain(item["url"]) if item["source"] == "hackernews" else SOURCES[item["source"]].LABEL


def merge(conn: sqlite3.Connection, config: Config, now: datetime) -> None:
    window = timedelta(hours=config.merge.window_hours)
    items = conn.execute(
        """SELECT * FROM raw_items WHERE published_at >= ?
           AND id NOT IN (SELECT raw_item_id FROM story_items)""",
        (to_iso(now - timedelta(hours=config.collect.official_window_hours)),)).fetchall()
    # Official sources first, so they become the main item of the story.
    items.sort(key=lambda i: (not SOURCES[i["source"]].OFFICIAL, -i["points"]))

    # Every item of every recent story: a new item may match any of them.
    known = [(r["story_id"], url_key(r["url"]), r["title"], from_iso(r["published_at"])) for r in conn.execute(
        """SELECT si.story_id, r.url, r.title, r.published_at FROM story_items si
           JOIN raw_items r ON r.id = si.raw_item_id WHERE r.published_at >= ?""",
        (to_iso(now - timedelta(hours=config.collect.official_window_hours) - window),))]

    with db.transaction(conn):
        for item in items:
            key, when = url_key(item["url"]), from_iso(item["published_at"])
            story_id = next((s for s, k, _, _ in known if k == key), None) or next(
                (s for s, _, title, t in known
                 if abs(t - when) <= window and same_title(title, item["title"], config.merge)), None)
            if story_id is None:
                story_id = conn.execute(
                    """INSERT INTO stories (main_item_id, canonical_url, source_name, title, published_at)
                       VALUES (?, ?, ?, ?, ?)""",
                    (item["id"], item["url"], source_label(item), item["title"], item["published_at"])).lastrowid
            elif SOURCES[item["source"]].OFFICIAL:
                _promote(conn, story_id, item)
            conn.execute("INSERT INTO story_items (raw_item_id, story_id) VALUES (?, ?)", (item["id"], story_id))
            known.append((story_id, key, item["title"], when))


def _promote(conn: sqlite3.Connection, story_id: int, item: sqlite3.Row) -> None:
    """Make an official item the main one, unless the main one already is official.

    A story that has already been written keeps the source it was written and checked from.
    """
    story = conn.execute(
        """SELECT s.status, s.is_sample, r.source FROM stories s
           JOIN raw_items r ON r.id = s.main_item_id WHERE s.id = ?""", (story_id,)).fetchone()
    if SOURCES[story["source"]].OFFICIAL or not (story["status"] == "new" or story["is_sample"]):
        return
    conn.execute(
        """UPDATE stories SET main_item_id = ?, canonical_url = ?, source_name = ?, title = ?,
               published_at = ?, status = 'new', is_sample = 0, label = NULL, claim_checked_to = 0,
               image_url = NULL, excerpt = NULL, paragraphs = NULL WHERE id = ?""",
        (item["id"], item["url"], source_label(item), item["title"], item["published_at"], story_id))
