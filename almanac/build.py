"""Builds one edition from start to finish: python -m almanac.build

With --top 20 it stops before saving and prints the list, what was removed, and the cost.
"""
import argparse
import fcntl
import logging
import re
import sqlite3
import sys
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone

from . import db
from .budget import Budget
from .collect import collect
from .fetch import Fetcher
from .label import confirm_claims, label_stories, limit_papers, removal_reason
from .llm import LLM, make_llm
from .merge import merge
from .models import from_iso, to_iso
from .rank import rank
from .settings import Config, Settings, load_config
from .text import article_text, count_paragraphs, on_domain, opening, page_description, preview_image

log = logging.getLogger(__name__)

# The descriptions of these pages are about the website or the whole project, not about the page itself:
# Hugging Face outside its blog, and anything deeper than a project's front page on GitHub.
SITE_SLOGAN = re.compile(r"https?://(www\.)?(huggingface\.co/(?!blog/)|github\.com/[^/]+/[^/]+/[^/?#])")
NO_DESCRIPTION = re.compile(r"Contribute to \S+ development by creating an account")  # GitHub's filler
TOPICS = {"release": "models", "research": "research", "benchmark": "benchmarks"}  # by label; the rest are "tools"
ONLY_AN_ABSTRACT = re.compile(r"https?://(www\.)?huggingface\.co/papers/")  # the rest of the page is comments
SHORTEST_EXCERPT = 40  # shorter descriptions are usually only the name of the site


def _main_text(conn: sqlite3.Connection, story: sqlite3.Row) -> str:
    return conn.execute("SELECT text FROM raw_items WHERE id = ?", (story["main_item_id"],)).fetchone()["text"]


def _read_pages(conn: sqlite3.Connection, fetcher: Fetcher, stories: list[sqlite3.Row], config: Config) -> dict[int, str]:
    """Open each story's own page and save its preview picture's address and description. Returns the text by story."""
    allowed = [s for s in stories if not on_domain(s["canonical_url"], config.collect.never_read_domains)]

    def read(story: sqlite3.Row) -> tuple[str, str, str] | None:
        try:
            page = fetcher.get(story["canonical_url"], timeout=config.collect.article_timeout_seconds,
                               retries=config.collect.article_retries)
            if "html" not in page.headers.get("content-type", ""):
                return "", "", ""
            return (article_text(page.text), preview_image(page.text, str(page.url), config.images.skip_domains),
                    page_description(page.text))
        except Exception as e:  # one unreadable page only makes that story thin
            log.info("could not read %s: %s", story["canonical_url"], e)
            return None

    texts = {}
    with ThreadPoolExecutor(max_workers=8) as pool:
        for story, found in zip(allowed, pool.map(read, allowed)):
            if found:
                texts[story["id"]], image, excerpt = found
                text = texts[story["id"]]
                whole = len(text) >= config.text.min_article_chars and not ONLY_AN_ABSTRACT.match(story["canonical_url"])
                paragraphs = count_paragraphs(text) if whole else 0
                conn.execute("UPDATE stories SET image_url = ?, excerpt = ?, paragraphs = ? WHERE id = ?",
                             (image, excerpt, paragraphs, story["id"]))
    return texts


def _fill_text(conn: sqlite3.Connection, fetcher: Fetcher, stories: list[sqlite3.Row], config: Config,
               enough: int) -> None:
    """Feeds give a line or two and Hacker News gives nothing, so read the article page itself."""
    short = {s["id"]: s for s in stories if len(_main_text(conn, s)) < enough}
    for story_id, text in _read_pages(conn, fetcher, list(short.values()), config).items():
        if len(text) > len(_main_text(conn, short[story_id])):
            conn.execute("UPDATE raw_items SET text = ? WHERE id = ?", (text, short[story_id]["main_item_id"]))


def pick(conn: sqlite3.Connection, fetcher: Fetcher, config: Config, ranked: list[sqlite3.Row]) -> list[int]:
    """The top of the ranking, each story with its publisher's own words. No AI is asked.

    Only stories with a whole article to read, because the app opens it from the publisher's page.
    """
    unread = [s for s in ranked if s["paragraphs"] is None]
    for story_id, text in _read_pages(conn, fetcher, unread, config).items():
        conn.execute("UPDATE raw_items SET text = ? WHERE text = '' AND id = "
                     "(SELECT main_item_id FROM stories WHERE id = ?)", (text, story_id))
    counts = {r["id"]: r["paragraphs"] for r in conn.execute("SELECT id, paragraphs FROM stories")}
    readable = [s for s in ranked if (counts[s["id"]] or 0) >= config.text.min_article_paragraphs]
    log.info("%d stories left out: no article that can be read", len(ranked) - len(readable))
    stories = readable[:config.rank.max_stories]
    for story in stories:
        item = conn.execute("SELECT * FROM raw_items WHERE id = ?", (story["main_item_id"],)).fetchone()
        excerpt = conn.execute("SELECT excerpt FROM stories WHERE id = ?", (story["id"],)).fetchone()["excerpt"]
        own = "" if SITE_SLOGAN.match(story["canonical_url"]) else excerpt or ""
        if len(own) < SHORTEST_EXCERPT:
            own = item["text"] or own
        if NO_DESCRIPTION.match(own):
            own = "" if NO_DESCRIPTION.match(item["text"]) else item["text"]
        conn.execute("UPDATE stories SET title = ?, summary = ?, body = '[]', topic = ?, status = 'summary_only', "
                     "is_sample = 0 WHERE id = ?",
                     (item["title"], opening(own, config.text.max_chars), TOPICS.get(story["label"], "tools"), story["id"]))
    return [s["id"] for s in stories]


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
    budget = Budget(conn, config.ai, day, prices)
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
    w = config.ai
    prices = [w.input_usd_per_million, w.output_usd_per_million]
    if w.new_prices_from:
        prices += [w.new_input_usd_per_million, w.new_output_usd_per_million]
    if config.labels.model:
        prices += [config.labels.input_usd_per_million, config.labels.output_usd_per_million]
    if llm and not all(prices):
        raise ValueError("set the model's prices in ranking.toml first, or the spending cap cannot work")


def run(conn: sqlite3.Connection, fetcher: Fetcher, llm: LLM | None, settings: Settings, config: Config,
        now: datetime) -> int:
    """Returns the number of stories saved. 0 means the previous edition was left alone."""
    require_prices(llm, config)
    day = settings.day(now)
    ranked, _ = ranked_stories(conn, fetcher, llm, config, now, day)
    if llm is None:
        log.warning("no AI key: opinions, tutorials and unconfirmed claims are not sorted out")
    story_ids = pick(conn, fetcher, config, ranked)
    if story_ids:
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
    parser.add_argument("--top", type=int, metavar="N", help="collect, sort and rank, then print the top N without saving an edition")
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
            llm = make_llm(settings, config.labels.model)
            if args.top:
                require_prices(llm, config)
                budget = Budget(conn, config.ai, settings.day(now))
                before = budget.spent()
                ranked, removed = ranked_stories(conn, fetcher, llm, config, now, settings.day(now))
                print_top(conn, ranked, removed, args.top, now)
                print(f"\nAI cost: ${budget.spent() - before:.4f} this run, ${budget.spent():.4f} today.")
                return 0 if ranked else 1
            count = run(conn, fetcher, llm, settings, config, now)
    if not count:
        log.error("no edition saved; the previous one is still being served")
        return 1
    log.info("edition %s saved with %d stories", settings.day(now), count)
    return 0


if __name__ == "__main__":
    sys.exit(main())
