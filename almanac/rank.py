"""Step 3: score every recent story.

(log(1 + points + 2 x comments) + growth + official boost) x decay
"""
import math
import sqlite3
from datetime import datetime, timedelta

from . import db
from .models import from_iso, to_iso
from .settings import Config, RankConfig


def score(points: float, comments: float, per_hour: float, boost: float, age_hours: float, config: RankConfig) -> float:
    interest = math.log(1 + points + config.comment_weight * comments)
    growth = config.growth_weight * math.log(1 + max(0.0, per_hour))
    decay = 0.5 ** (max(0.0, age_hours) / config.half_life_hours)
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


def rank(conn: sqlite3.Connection, config: Config, now: datetime) -> list[sqlite3.Row]:
    """Update every recent story's score and return those above the minimum, best first."""
    rules = config.rank
    since = to_iso(now - timedelta(hours=config.collect.window_hours))
    items: dict[int, list[sqlite3.Row]] = {}
    for row in conn.execute(
            """SELECT si.story_id, r.source, r.points, r.comments, s.published_at FROM stories s
               JOIN story_items si ON si.story_id = s.id JOIN raw_items r ON r.id = si.raw_item_id
               WHERE s.published_at >= ? AND s.status != 'dropped'""", (since,)):
        items.setdefault(row["story_id"], []).append(row)

    with db.transaction(conn):
        for story_id, rows in items.items():
            scale = [rules.point_scale.get(r["source"], 1.0) for r in rows]
            points = sum(r["points"] * s for r, s in zip(rows, scale))
            comments = sum(r["comments"] * s for r, s in zip(rows, scale))
            boost = max(rules.official_boost.get(r["source"], 0.0) for r in rows)
            per_hour = _per_hour(conn, story_id, points + rules.comment_weight * comments, now, rules)
            age = (now - from_iso(rows[0]["published_at"])).total_seconds() / 3600
            conn.execute("UPDATE stories SET score = ? WHERE id = ?",
                         (score(points, comments, per_hour, boost, age, rules), story_id))
            conn.execute("INSERT OR REPLACE INTO signals (story_id, points, comments, seen_at) VALUES (?, ?, ?, ?)",
                         (story_id, points, comments, to_iso(now)))
    return conn.execute(
        """SELECT * FROM stories WHERE published_at >= ? AND status != 'dropped' AND score >= ?
           ORDER BY score DESC, id""", (since, rules.min_score)).fetchall()
