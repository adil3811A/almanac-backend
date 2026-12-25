"""Builds one edition from start to finish: python -m almanac.build

With --top 20 it stops after ranking and prints the list with scores.
"""
import argparse
import fcntl
import json
import logging
import sqlite3
import sys
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone

from . import db
from .collect import collect
from .fetch import Fetcher
from .llm import LLM, make_llm
from .merge import merge
from .models import from_iso, to_iso
from .rank import rank
from .settings import Config, Settings, load_config
from .text import article_text
from .write import Budget, Draft, LLMError, SpendingCapReached, sample_story, write_story

log = logging.getLogger(__name__)

GIVE_UP_AFTER = 3  # failed AI calls in a row


def _finished(story: sqlite3.Row, llm: LLM | None) -> bool:
    """Written stories are never paid for twice. Samples are replaced once there is a real writer."""
    return story["status"] in ("written", "summary_only") and not (story["is_sample"] and llm)


def _main_text(conn: sqlite3.Connection, story: sqlite3.Row) -> str:
    return conn.execute("SELECT text FROM raw_items WHERE id = ?", (story["main_item_id"],)).fetchone()["text"]


def _fill_text(conn: sqlite3.Connection, fetcher: Fetcher, stories: list[sqlite3.Row], config: Config) -> None:
    """Feeds give a line or two, so read the article page itself for stories about to be written."""
    short = [s for s in stories if len(_main_text(conn, s)) < config.writing.thin_source_chars]

    def read(story: sqlite3.Row) -> str:
        try:
            page = fetcher.get(story["canonical_url"], timeout=config.collect.article_timeout_seconds,
                               retries=config.collect.article_retries)
            if "html" not in page.headers.get("content-type", ""):
                return ""
            return article_text(page.text)
        except Exception as e:  # one unreadable page only makes that story thin
            log.info("no article text for %s: %s", story["canonical_url"], e)
            return ""

    with ThreadPoolExecutor(max_workers=8) as pool:
        for story, text in zip(short, pool.map(read, short)):
            if len(text) > len(_main_text(conn, story)):
                conn.execute("UPDATE raw_items SET text = ? WHERE id = ?", (text, story["main_item_id"]))


def _store(conn: sqlite3.Connection, story_id: int, draft: Draft, sample: bool) -> None:
    conn.execute(
        "UPDATE stories SET title = ?, summary = ?, body = ?, topic = ?, status = ?, is_sample = ? WHERE id = ?",
        (draft.title, draft.summary, json.dumps(draft.body, ensure_ascii=False), draft.topic,
         "written" if draft.body else "summary_only", sample, story_id))


def pick_and_write(conn: sqlite3.Connection, fetcher: Fetcher, llm: LLM | None, config: Config,
                   ranked: list[sqlite3.Row], day: str) -> list[int]:
    """Walk down the ranking until the edition is full. A dropped story's place goes to the next one."""
    limit = config.rank.max_stories
    budget = Budget(conn, config.writing, day)
    _fill_text(conn, fetcher, [s for s in ranked[:limit] if not _finished(s, llm)], config)

    chosen: list[int] = []
    writing, failures = True, 0
    for position, story in enumerate(ranked):
        if len(chosen) == limit:
            break
        if _finished(story, llm):
            chosen.append(story["id"])
            continue
        if not writing:
            continue
        if position >= limit:
            _fill_text(conn, fetcher, [story], config)
        item = conn.execute("SELECT * FROM raw_items WHERE id = ?", (story["main_item_id"],)).fetchone()
        if llm is None:
            _store(conn, story["id"], sample_story(item["source"], item["title"], item["text"], config.writing), True)
            chosen.append(story["id"])
            continue
        try:
            draft = write_story(llm, budget, config.writing, story["source_name"], item["title"], item["text"])
            failures = 0
        except SpendingCapReached:
            log.warning("daily spending cap of $%.2f reached, no more new stories today", config.writing.daily_cap_usd)
            writing = False
            continue
        except LLMError as e:
            failures += 1
            log.warning("AI call failed for story %d: %s", story["id"], e)
            writing = failures < GIVE_UP_AFTER
            continue
        if draft is None:
            log.warning("story %d dropped after failing its checks twice: %s", story["id"], story["canonical_url"])
            conn.execute("UPDATE stories SET status = 'dropped' WHERE id = ?", (story["id"],))
            continue
        _store(conn, story["id"], draft, False)
        chosen.append(story["id"])
    return chosen


def save_edition(conn: sqlite3.Connection, day: str, story_ids: list[int], now: datetime) -> None:
    with db.transaction(conn):
        conn.execute("INSERT INTO editions (date, built_at) VALUES (?, ?) "
                     "ON CONFLICT (date) DO UPDATE SET built_at = excluded.built_at", (day, to_iso(now)))
        conn.execute("DELETE FROM edition_stories WHERE date = ?", (day,))
        conn.executemany("INSERT INTO edition_stories (date, rank, story_id) VALUES (?, ?, ?)",
                         [(day, n, story_id) for n, story_id in enumerate(story_ids, start=1)])


def ranked_stories(conn: sqlite3.Connection, fetcher: Fetcher, config: Config, now: datetime) -> list[sqlite3.Row]:
    if collect(conn, fetcher, config, now) == 0:
        return []  # nothing answered: keep the last edition instead of re-saving old news as fresh
    merge(conn, config, now)
    return rank(conn, config, now)


def run(conn: sqlite3.Connection, fetcher: Fetcher, llm: LLM | None, settings: Settings, config: Config,
        now: datetime) -> int:
    """Returns the number of stories saved. 0 means the previous edition was left alone."""
    writing = config.writing
    if llm and not (writing.input_usd_per_million and writing.output_usd_per_million):
        raise ValueError("set the model's prices in ranking.toml first, or the spending cap cannot work")
    day = settings.day(now)
    ranked = ranked_stories(conn, fetcher, config, now)
    story_ids = pick_and_write(conn, fetcher, llm, config, ranked, day)
    if story_ids:
        save_edition(conn, day, story_ids, now)
    return len(story_ids)


def print_top(conn: sqlite3.Connection, ranked: list[sqlite3.Row], count: int, now: datetime) -> None:
    for n, story in enumerate(ranked[:count], start=1):
        items = conn.execute(
            """SELECT r.source, r.points, r.comments FROM raw_items r
               JOIN story_items si ON si.raw_item_id = r.id WHERE si.story_id = ?""", (story["id"],)).fetchall()
        age = (now - from_iso(story["published_at"])).total_seconds() / 3600
        seen = ", ".join(f"{i['source']} {i['points']}p {i['comments']}c" if i["points"] else i["source"] for i in items)
        print(f"{n:>2}. {story['score']:5.2f}  {story['title']}\n"
              f"           {story['source_name']} · {age:.0f}h old · {seen}\n           {story['canonical_url']}")
    print(f"\n{len(ranked)} stories above the minimum score.")


def main() -> int:
    parser = argparse.ArgumentParser(prog="python -m almanac.build", description="Build today's edition.")
    parser.add_argument("--top", type=int, metavar="N", help="only collect and rank, then print the top N with scores")
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s", stream=sys.stderr)
    logging.getLogger("httpx").setLevel(logging.WARNING)

    settings = Settings()
    config = load_config(settings.resolve(settings.ranking_path))
    path = settings.resolve(settings.db_path)
    conn = db.init(path)
    now = datetime.now(timezone.utc).replace(microsecond=0)

    with open(path.with_suffix(".lock"), "w") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            log.error("another build is still running")
            return 1
        with Fetcher(config.collect.request_timeout_seconds, config.collect.retries) as fetcher:
            if args.top:
                ranked = ranked_stories(conn, fetcher, config, now)
                print_top(conn, ranked, args.top, now)
                return 0 if ranked else 1
            count = run(conn, fetcher, make_llm(settings), settings, config, now)
    if not count:
        log.error("no edition saved; the previous one is still being served")
        return 1
    log.info("edition %s saved with %d stories", settings.day(now), count)
    return 0


if __name__ == "__main__":
    sys.exit(main())
