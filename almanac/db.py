import sqlite3
from contextlib import contextmanager
from pathlib import Path

SCHEMA = """
CREATE TABLE IF NOT EXISTS raw_items (
    id INTEGER PRIMARY KEY,
    source TEXT NOT NULL,
    url TEXT NOT NULL,
    title TEXT NOT NULL,
    text TEXT NOT NULL DEFAULT '',
    published_at TEXT NOT NULL,
    points INTEGER NOT NULL DEFAULT 0,
    comments INTEGER NOT NULL DEFAULT 0,
    fetched_at TEXT NOT NULL,
    -- Per source, not global: Hacker News often links to the same address an
    -- official feed lists, and that story needs both items.
    UNIQUE (source, url)
);
CREATE INDEX IF NOT EXISTS raw_items_published ON raw_items (published_at);

CREATE TABLE IF NOT EXISTS stories (
    id INTEGER PRIMARY KEY,
    main_item_id INTEGER NOT NULL REFERENCES raw_items (id),
    canonical_url TEXT NOT NULL,
    source_name TEXT NOT NULL,
    title TEXT NOT NULL,
    summary TEXT NOT NULL DEFAULT '',  -- the publisher's own text; "text" in the API
    body TEXT NOT NULL DEFAULT '[]',  -- not used any more
    topic TEXT NOT NULL DEFAULT 'tools',
    published_at TEXT NOT NULL,
    score REAL NOT NULL DEFAULT 0,
    status TEXT NOT NULL DEFAULT 'new'
        CHECK (status IN ('new', 'written', 'summary_only', 'dropped')),
    is_sample INTEGER NOT NULL DEFAULT 0,
    image_url TEXT,  -- the page's preview picture; '' if it offers none, NULL if the page has not been read
    excerpt TEXT,  -- the page's own short description; '' if it has none, NULL if the page has not been read
    paragraphs INTEGER,  -- of the article on the page; 0 if there is too little to read, NULL if not read yet
    label TEXT,  -- what kind of story it is; empty until the AI has sorted it (see label.py)
    label_reason TEXT NOT NULL DEFAULT '',
    serious_claim INTEGER NOT NULL DEFAULT 0,
    claim_checked_to INTEGER NOT NULL DEFAULT 0  -- newest trusted story this claim was compared with
);
CREATE INDEX IF NOT EXISTS stories_published ON stories (published_at);

CREATE TABLE IF NOT EXISTS story_items (
    raw_item_id INTEGER PRIMARY KEY REFERENCES raw_items (id),
    story_id INTEGER NOT NULL REFERENCES stories (id)
);
CREATE INDEX IF NOT EXISTS story_items_story ON story_items (story_id);

-- Points and comments here are already scaled per source (see rank.py).
CREATE TABLE IF NOT EXISTS signals (
    story_id INTEGER NOT NULL REFERENCES stories (id),
    points REAL NOT NULL,
    comments REAL NOT NULL,
    seen_at TEXT NOT NULL,
    PRIMARY KEY (story_id, seen_at)
);

CREATE TABLE IF NOT EXISTS editions (
    date TEXT PRIMARY KEY,
    built_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS edition_stories (
    date TEXT NOT NULL REFERENCES editions (date),
    rank INTEGER NOT NULL,
    story_id INTEGER NOT NULL REFERENCES stories (id),
    PRIMARY KEY (date, rank),
    UNIQUE (date, story_id)
);

-- One breaking news alert a day at most, and never twice about one story.
CREATE TABLE IF NOT EXISTS alerts (
    date TEXT PRIMARY KEY,
    story_id INTEGER NOT NULL UNIQUE REFERENCES stories (id),
    sent_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS source_runs (
    id INTEGER PRIMARY KEY,
    source TEXT NOT NULL,
    time TEXT NOT NULL,
    ok INTEGER NOT NULL,
    item_count INTEGER NOT NULL DEFAULT 0,
    error TEXT
);
CREATE INDEX IF NOT EXISTS source_runs_source ON source_runs (source, time);

CREATE TABLE IF NOT EXISTS llm_usage (
    date TEXT PRIMARY KEY,
    input_tokens INTEGER NOT NULL DEFAULT 0,
    output_tokens INTEGER NOT NULL DEFAULT 0,
    cost_usd REAL NOT NULL DEFAULT 0
);
"""


# Columns added after the first version, for databases that already exist.
ADDED = {
    "image_url": "TEXT",
    "excerpt": "TEXT",
    "paragraphs": "INTEGER",
    "label": "TEXT",
    "label_reason": "TEXT NOT NULL DEFAULT ''",
    "serious_claim": "INTEGER NOT NULL DEFAULT 0",
    "claim_checked_to": "INTEGER NOT NULL DEFAULT 0",
}


def connect(path: Path) -> sqlite3.Connection:
    # Autocommit; anything that must be all-or-nothing uses transaction() below.
    conn = sqlite3.connect(path, isolation_level=None, timeout=15, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    return conn


def init(path: Path) -> sqlite3.Connection:
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = connect(path)
    conn.execute("PRAGMA journal_mode = WAL")
    conn.executescript(SCHEMA)
    have = {row["name"] for row in conn.execute("PRAGMA table_info(stories)")}
    for name, kind in ADDED.items():
        if name not in have:
            conn.execute(f"ALTER TABLE stories ADD COLUMN {name} {kind}")
    return conn


@contextmanager
def transaction(conn: sqlite3.Connection):
    conn.execute("BEGIN IMMEDIATE")
    try:
        yield conn
    except BaseException:
        conn.execute("ROLLBACK")
        raise
    conn.execute("COMMIT")
