from datetime import timedelta

import pytest
from conftest import NOW

from almanac.merge import merge, same_title
from almanac.models import to_iso
from almanac.rank import rank, score
from almanac.text import clean_url, url_key


def add(conn, source, url, title, hours_old=1.0, points=0, comments=0):
    conn.execute(
        "INSERT INTO raw_items (source, url, title, published_at, points, comments, fetched_at) VALUES (?,?,?,?,?,?,?)",
        (source, url, title, to_iso(NOW - timedelta(hours=hours_old)), points, comments, to_iso(NOW)))


def stories(conn):
    return conn.execute("SELECT * FROM stories ORDER BY id").fetchall()


def test_tracking_parts_are_removed():
    assert clean_url("https://Example.com/a?utm_source=x&id=7&fbclid=1#top") == "https://example.com/a?id=7"
    assert url_key("http://www.example.com/a/") == url_key("https://example.com/a?utm_medium=rss")


@pytest.mark.parametrize("a, b, same", [
    ("Lab launches Orion 2 for coding agents", "Lab launches Orion 2, for coding agents", True),
    ("Lab launches Orion 2 for coding agents", "Lab launches Orion 3 for coding agents", False),
    ("Lab launches Orion 2 for coding agents", "Court fines lab over training data", False),
    ("Our plan", "Our plan for safety", False),
])
def test_similar_titles(config, a, b, same):
    assert same_title(a, b, config.merge) is same


def test_same_address_merges_and_official_source_leads(conn, config):
    add(conn, "hackernews", "https://openai.com/index/x/", "Look at this", points=90)
    add(conn, "openai", "https://openai.com/index/x", "Introducing X")
    merge(conn, config, NOW)
    [story] = stories(conn)
    assert (story["title"], story["source_name"]) == ("Introducing X", "OpenAI")
    assert conn.execute("SELECT COUNT(*) FROM story_items").fetchone()[0] == 2


def test_official_source_arriving_later_takes_over(conn, config):
    add(conn, "hackernews", "https://news.example.com/x", "Lab launches Orion 2 for coding", points=90)
    merge(conn, config, NOW)
    assert stories(conn)[0]["source_name"] == "news.example.com"
    add(conn, "openai", "https://openai.com/orion", "Lab launches Orion 2 for coding")
    merge(conn, config, NOW)
    [story] = stories(conn)
    assert (story["source_name"], story["canonical_url"]) == ("OpenAI", "https://openai.com/orion")


def test_written_story_keeps_the_source_it_was_checked_against(conn, config):
    add(conn, "hackernews", "https://news.example.com/x", "Lab launches Orion 2 for coding")
    merge(conn, config, NOW)
    conn.execute("UPDATE stories SET status = 'written', summary = 'Done.'")
    add(conn, "openai", "https://openai.com/orion", "Lab launches Orion 2 for coding")
    merge(conn, config, NOW)
    [story] = stories(conn)
    assert (story["source_name"], story["status"]) == ("news.example.com", "written")


def test_ranking_order(conn, config):
    add(conn, "hackernews", "https://a.com/1", "Popular and fresh news today", 2, points=500, comments=200)
    add(conn, "hackernews", "https://a.com/2", "Popular yet older report here", 40, points=500, comments=200)
    add(conn, "openai", "https://openai.com/3", "Official post nobody discussed", 2)
    add(conn, "hackernews", "https://a.com/4", "Small discussion about something", 2, points=12)
    add(conn, "hf_papers", "https://huggingface.co/papers/5", "Paper with matching upvote count", 2, points=500, comments=200)
    merge(conn, config, NOW)
    order = [r["canonical_url"] for r in rank(conn, config, NOW)]
    assert order == ["https://a.com/1", "https://openai.com/3", "https://huggingface.co/papers/5",
                     "https://a.com/4", "https://a.com/2"]


def test_minimum_score_and_window(conn, config):
    config.collect.window_hours, config.rank.min_score = 48, 1.0
    add(conn, "hackernews", "https://a.com/1", "Too old to be shown here", 60, points=900)
    add(conn, "hackernews", "https://a.com/2", "Too quiet to be shown", 40, points=1)
    merge(conn, config, NOW)
    assert rank(conn, config, NOW) == []


def test_half_life(config):
    fresh = score(100, 50, 0, 0, 0, config.rank)
    assert score(100, 50, 0, 0, config.rank.half_life_hours, config.rank) == pytest.approx(fresh / 2)


def test_growing_story_scores_higher(conn, config):
    add(conn, "hackernews", "https://a.com/1", "Steady story about one lab", points=100)
    add(conn, "hackernews", "https://a.com/2", "Rising report on another company", points=20)
    merge(conn, config, NOW)
    rank(conn, config, NOW)
    conn.execute("UPDATE raw_items SET points = 100")
    ranked = rank(conn, config, NOW + timedelta(hours=3))
    assert [r["canonical_url"] for r in ranked] == ["https://a.com/2", "https://a.com/1"]
