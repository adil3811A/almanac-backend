"""Builds one edition from start to finish: python -m almanac.build

With --top 20 it stops before writing and prints the list, what was removed, and the cost.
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
from .label import confirm_claims, label_stories, limit_papers, removal_reason
from .llm import LLM, make_llm
from .merge import merge
from .models import from_iso, to_iso
from .rank import rank
from .settings import Config, Settings, load_config
from .text import article_text, on_domain, preview_image
from .write import Budget, Draft, Job, Outcome, Writer, headline_only, sample_story

log = logging.getLogger(__name__)


def _finished(story: sqlite3.Row, llm: LLM | None) -> bool:
    """Written stories are never paid for twice. Samples are replaced once there is a real writer.

    A headline-only story is not finished: its page is tried again on every run.
    """
    return story["status"] in ("written", "summary_only") and story["summary"] != "" and not (story["is_sample"] and llm)


def _main_text(conn: sqlite3.Connection, story: sqlite3.Row) -> str:
    return conn.execute("SELECT text FROM raw_items WHERE id = ?", (story["main_item_id"],)).fetchone()["text"]


def _read_pages(conn: sqlite3.Connection, fetcher: Fetcher, stories: list[sqlite3.Row], config: Config) -> dict[int, str]:
    """Open each story's own page and save the address of its preview picture. Returns the text by story."""
    allowed = [s for s in stories if not on_domain(s["canonical_url"], config.collect.never_read_domains)]

    def read(story: sqlite3.Row) -> tuple[str, str] | None:
        try:
            page = fetcher.get(story["canonical_url"], timeout=config.collect.article_timeout_seconds,
                               retries=config.collect.article_retries)
            if "html" not in page.headers.get("content-type", ""):
                return "", ""
            return article_text(page.text), preview_image(page.text, str(page.url), config.images.skip_domains)
        except Exception as e:  # one unreadable page only makes that story thin
            log.info("could not read %s: %s", story["canonical_url"], e)
            return None

    texts = {}
    with ThreadPoolExecutor(max_workers=8) as pool:
        for story, found in zip(allowed, pool.map(read, allowed)):
            if found:
                texts[story["id"]], image = found
                conn.execute("UPDATE stories SET image_url = ? WHERE id = ?", (image, story["id"]))
    return texts


def _fill_text(conn: sqlite3.Connection, fetcher: Fetcher, stories: list[sqlite3.Row], config: Config,
               enough: int) -> None:
    """Feeds give a line or two and Hacker News gives nothing, so read the article page itself."""
    short = {s["id"]: s for s in stories if len(_main_text(conn, s)) < enough}
    for story_id, text in _read_pages(conn, fetcher, list(short.values()), config).items():
        if len(text) > len(_main_text(conn, short[story_id])):
            conn.execute("UPDATE raw_items SET text = ? WHERE id = ?", (text, short[story_id]["main_item_id"]))


def _fill_images(conn: sqlite3.Connection, fetcher: Fetcher, story_ids: list[int], config: Config) -> None:
    """Stories whose feed had enough text never had their page opened, so look there for a picture."""
    stories = [conn.execute("SELECT * FROM stories WHERE id = ?", (i,)).fetchone() for i in story_ids]
    _read_pages(conn, fetcher, [s for s in stories if s["image_url"] is None], config)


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
    _fill_text(conn, fetcher, [s for s in ranked[:limit] if not _finished(s, llm)], config,
               config.writing.thin_source_chars)

    chosen: dict[int, int] = {}  # place in the ranking -> story
    waiting: list[tuple[int, sqlite3.Row, Job]] = []  # written together, so one request can check them all
    writer = Writer(llm, budget, config.writing) if llm else None

    def write_waiting() -> None:
        results = writer.write([job for _, _, job in waiting])
        for (position, story, _), result in zip(waiting, results):
            if isinstance(result, Draft):
                _store(conn, story["id"], result, False)
                chosen[position] = story["id"]
            elif result is Outcome.DROPPED:
                log.warning("story %d dropped after failing its checks: %s", story["id"], story["canonical_url"])
                conn.execute("UPDATE stories SET status = 'dropped' WHERE id = ?", (story["id"],))
        waiting.clear()

    for position, story in enumerate(ranked):
        # Never more than there are places for. Places left empty by a failed story go to the next ones.
        if len(waiting) == config.writing.check_batch_size or (waiting and len(chosen) + len(waiting) == limit):
            write_waiting()
        if len(chosen) == limit:
            break
        if _finished(story, llm):
            chosen[position] = story["id"]
            continue
        if position >= limit:
            _fill_text(conn, fetcher, [story], config, config.writing.thin_source_chars)
        item = conn.execute("SELECT * FROM raw_items WHERE id = ?", (story["main_item_id"],)).fetchone()
        if writer is None:
            _store(conn, story["id"], sample_story(item["source"], item["title"], item["text"], config.writing), True)
            chosen[position] = story["id"]
        elif len(item["text"]) < config.writing.min_source_chars:
            _store(conn, story["id"], headline_only(item["title"], story["label"]), False)
            chosen[position] = story["id"]
        elif writer.working:
            waiting.append((position, story, Job(story["source_name"], item["title"], item["text"])))
    if waiting:
        write_waiting()
    in_order = [chosen[position] for position in sorted(chosen)]
    return limit_papers(conn, in_order, config, key=lambda story_id: story_id)[0]


def save_edition(conn: sqlite3.Connection, day: str, story_ids: list[int], now: datetime) -> None:
    with db.transaction(conn):
        conn.execute("INSERT INTO editions (date, built_at) VALUES (?, ?) "
                     "ON CONFLICT (date) DO UPDATE SET built_at = excluded.built_at", (day, to_iso(now)))
        conn.execute("DELETE FROM edition_stories WHERE date = ?", (day,))
        conn.executemany("INSERT INTO edition_stories (date, rank, story_id) VALUES (?, ?, ?)",
                         [(day, n, story_id) for n, story_id in enumerate(story_ids, start=1)])


Removed = list[tuple[sqlite3.Row, str]]


def ranked_stories(conn: sqlite3.Connection, fetcher: Fetcher, llm: LLM | None, config: Config, now: datetime,
                   day: str) -> tuple[list[sqlite3.Row], Removed]:
    """The list in order, and what was left out with the reason. Without an AI key nothing can be sorted out."""
    if collect(conn, fetcher, config, now) == 0:
        return [], []  # nothing answered: keep the last edition instead of re-saving old news as fresh
    merge(conn, config, now)
    if llm is None:
        return limit_papers(conn, rank(conn, config, now), config)

    count = config.labels.candidates
    labels = config.labels
    prices = (labels.input_usd_per_million, labels.output_usd_per_million) if labels.model else None
    budget = Budget(conn, config.writing, day, prices)
    candidates = rank(conn, config, now, minimum=0)[:count]
    _fill_text(conn, fetcher, [s for s in candidates if s["label"] is None], config, config.labels.extract_chars)
    label_stories(conn, llm, budget, config, candidates)
    candidates = rank(conn, config, now, minimum=0)[:count]
    if confirm_claims(conn, llm, budget, config, candidates):
        candidates = rank(conn, config, now, minimum=0)[:count]

    reasons = [(s, removal_reason(conn, s, config)) for s in candidates]
    ranked, extra = limit_papers(conn, [s for s, why in reasons if why is None], config)
    limit = f"over the limit of {config.rank.max_papers_in_top} papers in the top {config.rank.papers_top}"
    return ranked, [(s, why) for s, why in reasons if why] + [(s, limit) for s in extra]


def require_prices(llm: LLM | None, config: Config) -> None:
    w = config.writing
    prices = [w.input_usd_per_million, w.output_usd_per_million]
    if w.new_prices_from:
        prices += [w.new_input_usd_per_million, w.new_output_usd_per_million]
    if config.labels.model:
        prices += [config.labels.input_usd_per_million, config.labels.output_usd_per_million]
    if llm and not all(prices):
        raise ValueError("set the model's prices in ranking.toml first, or the spending cap cannot work")


def run(conn: sqlite3.Connection, fetcher: Fetcher, llm: LLM | None, settings: Settings, config: Config,
        now: datetime, sorter: LLM | None = None) -> int:
    """Returns the number of stories saved. 0 means the previous edition was left alone.

    llm writes the stories. sorter labels them; without one, llm does both.
    """
    require_prices(llm, config)
    day = settings.day(now)
    ranked, _ = ranked_stories(conn, fetcher, sorter or llm, config, now, day)
    story_ids = pick_and_write(conn, fetcher, llm, config, ranked, day)
    if story_ids:
        _fill_images(conn, fetcher, story_ids, config)
        save_edition(conn, day, story_ids, now)
    return len(story_ids)


def print_top(conn: sqlite3.Connection, ranked: list[sqlite3.Row], removed: Removed, count: int, now: datetime) -> None:
    for n, story in enumerate(ranked[:count], start=1):
        items = conn.execute(
            """SELECT r.source, r.points, r.comments FROM raw_items r
               JOIN story_items si ON si.raw_item_id = r.id WHERE si.story_id = ?""", (story["id"],)).fetchall()
        age = (now - from_iso(story["published_at"])).total_seconds() / 3600
        seen = ", ".join(f"{i['source']} {i['points']}p {i['comments']}c" if i["points"] else i["source"] for i in items)
        claim = " · serious claim, trusted source" if story["serious_claim"] else ""
        print(f"{n:>2}. {story['score']:5.2f}  [{story['label'] or 'no label'}] {story['title']}\n"
              f"           {story['source_name']} · {age:.0f}h old · {seen}{claim}\n           {story['canonical_url']}")
    print(f"\n{len(ranked)} stories on the list.")
    if removed:
        print(f"\nRemoved: {len(removed)}")
    for story, why in sorted(removed, key=lambda r: r[1]):
        print(f"  [{why}] {story['title']} ({story['source_name']}, {story['score']:.2f}, {story['label']}): "
              f"{story['label_reason']}")


def main() -> int:
    parser = argparse.ArgumentParser(prog="python -m almanac.build", description="Build today's edition.")
    parser.add_argument("--top", type=int, metavar="N", help="collect, sort and rank, then print the top N without writing any story")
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
            llm = make_llm(settings)
            # The same object when the model is the same, so a daily limit found while sorting also stops the writing.
            sorter = make_llm(settings, config.labels.model) if config.labels.model else llm
            if args.top:
                require_prices(llm, config)
                budget = Budget(conn, config.writing, settings.day(now))
                before = budget.spent()
                ranked, removed = ranked_stories(conn, fetcher, sorter, config, now, settings.day(now))
                print_top(conn, ranked, removed, args.top, now)
                print(f"\nAI cost: ${budget.spent() - before:.4f} this run, ${budget.spent():.4f} today.")
                return 0 if ranked else 1
            count = run(conn, fetcher, llm, settings, config, now, sorter)
    if not count:
        log.error("no edition saved; the previous one is still being served")
        return 1
    log.info("edition %s saved with %d stories", settings.day(now), count)
    return 0


if __name__ == "__main__":
    sys.exit(main())
