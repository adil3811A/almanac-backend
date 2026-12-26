"""Step 3: score every recent story.

(log(1 + points + 2 x comments) + growth + official boost) x decay

Official announcements and new models fade more slowly and are kept for longer.
"""
import math
import sqlite3
from datetime import datetime, timedelta

from . import db
from .models import from_iso, to_iso
from .settings import Config, RankConfig
from .sources import LONG_LIVED
from .text import domain


def score(points: float, comments: float, per_hour: float, boost: float, age_hours: float, config: RankConfig,
          half_life: float | None = None) -> float:
    interest = math.log(1 + points + config.comment_weight * comments)
    growth = config.growth_weight * math.log(1 + max(0.0, per_hour))
    decay = 0.5 ** (max(0.0, age_hours) / (half_life or config.half_life_hours))
    return (interest + growth + boost) * decay


def _per_hour(conn: sqlite3.Connection, story_id: int, engagement: float, now: datetime, config: RankConfig) -> float:
    before = conn.execute(
        "SELECT * FROM signals WHERE story_id = ? AND seen_at >= ? AND seen_at < ? ORDER BY seen_at LIMIT 1",
        (story_id, to_iso(now - timedelta(hours=config.growth_window_hours)), to_iso(now))).fetchone()
    if not before:
        return 0.0
    hours = (now - from_iso(before["seen_at"])).total_seconds() / 3600
    if hours < 0.5:  # two runs close together would exaggerate any change
        return 0.0
    return (engagement - before["points"] - config.comment_weight * before["comments"]) / hours


def _boost(item: sqlite3.Row, rules: RankConfig) -> float:
    boost = rules.official_boost.get(item["source"], 0.0)
    # A company's own site counts as official even when Hacker News sent us there.
    return max(boost, rules.official_domain_boost) if domain(item["url"]) in rules.official_domains else boost


def rank(conn: sqlite3.Connection, config: Config, now: datetime, minimum: float | None = None) -> list[sqlite3.Row]:
    """Update every recent story's score and return those above the minimum, best first."""
    rules = config.rank
    since = to_iso(now - timedelta(hours=config.collect.window_hours))
    long_since = to_iso(now - timedelta(hours=config.collect.official_window_hours))
    items: dict[int, list[sqlite3.Row]] = {}
    for row in conn.execute(
            """SELECT si.story_id, r.source, r.url, r.points, r.comments, s.published_at FROM stories s
               JOIN story_items si ON si.story_id = s.id JOIN raw_items r ON r.id = si.raw_item_id
               WHERE s.published_at >= ? AND s.status != 'dropped'""", (min(since, long_since),)):
        items.setdefault(row["story_id"], []).append(row)

    lasting = {story_id for story_id, rows in items.items()
               if any(r["source"] in LONG_LIVED or _boost(r, rules) for r in rows)}
    items = {s: rows for s, rows in items.items() if s in lasting or rows[0]["published_at"] >= since}

    with db.transaction(conn):
        for story_id, rows in items.items():
            scale = [rules.point_scale.get(r["source"], 1.0) for r in rows]
            points = sum(r["points"] * s for r, s in zip(rows, scale))
            comments = sum(r["comments"] * s for r, s in zip(rows, scale))
            boost = max(_boost(r, rules) for r in rows)
            per_hour = _per_hour(conn, story_id, points + rules.comment_weight * comments, now, rules)
            age = (now - from_iso(rows[0]["published_at"])).total_seconds() / 3600
            half_life = rules.official_half_life_hours if story_id in lasting else rules.half_life_hours
            conn.execute("UPDATE stories SET score = ? WHERE id = ?",
                         (score(points, comments, per_hour, boost, age, rules, half_life), story_id))
            conn.execute("INSERT OR REPLACE INTO signals (story_id, points, comments, seen_at) VALUES (?, ?, ?, ?)",
                         (story_id, points, comments, to_iso(now)))
    minimum = rules.min_score if minimum is None else minimum
    return [s for s in conn.execute("SELECT * FROM stories ORDER BY score DESC, id")
            if s["id"] in items and s["score"] >= minimum]
