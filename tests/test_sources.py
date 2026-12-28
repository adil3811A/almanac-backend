import json

import pytest
from conftest import NOW, sample

from almanac.collect import collect
from almanac.sources import SOURCES, hackernews, hf_papers
from almanac.sources.hackernews import is_ai_news


@pytest.mark.parametrize("name, title, url, day", [
    ("openai", "Animating worlds", "https://openai.com/index/animating-worlds", "2026-12-23"),
    ("google_ai", "70 of our most helpful tips and prompts of 2026",
     "https://blog.google/innovation-and-ai/technology/ai/google-ai-tips-2026/", "2026-12-21"),
    ("deepmind", "Bringing real-time security oversight to AI agents",
     "https://deepmind.google/blog/bringing-real-time-security-oversight-to-ai-agents/", "2026-12-22"),
    ("huggingface", "Up to 4.5x faster LFM3 on laptops and phones with DFlash2 drafters",
     "https://huggingface.co/blog/LiquidAI/lfm3-dflash2", "2026-12-21"),
    ("google_research", "Made-up google_research post 3", "https://research.google/blog/made-up-post-3", "2026-12-03"),
    ("mistral", "Made-up mistral post 3", "https://mistral.ai/blog/made-up-post-3", "2026-12-03"),
    ("github_ai", "Made-up github_ai post 3", "https://github.blog/blog/made-up-post-3", "2026-12-03"),
    ("aws_ml", "Made-up aws_ml post 3", "https://aws.amazon.com/blog/made-up-post-3", "2026-12-03"),
])
def test_feeds(name, title, url, day):
    items = SOURCES[name].parse(sample(f"{name}.xml"))
    assert len(items) == 3
    first = items[0]
    assert (first.title, first.url, first.published_at.date().isoformat()) == (title, url, day)
    assert "<" not in first.text


def test_anthropic_page():
    items = {i.url: i for i in SOURCES["anthropic"].parse(sample("anthropic.html").decode())}
    launch = items["https://www.anthropic.com/claude-opus-5-6-and-sonnet-5-6"]
    assert launch.title == "Introducing Claude Opus 5.6 and Claude Sonnet 5.6"
    assert launch.published_at.date().isoformat() == "2026-12-21"
    assert "https://www.anthropic.com/news/policy" not in items  # a category, not a story


def test_meta_page():
    items = SOURCES["meta_ai"].parse(sample("meta_ai.html").decode())
    assert items[0].title == "Introducing Muse Spark 1.1"
    assert items[0].published_at.date().isoformat() == "2026-07-09"
    assert not {"FEATURED", "Learn More"} & {i.title for i in items}


def test_hackernews_keeps_ai_news(config):
    items = {i.title: i for i in hackernews.parse(json.loads(sample("hackernews.json")), config.hackernews)}
    assert items["GLM-5.4 Weights Released"].points == 349
    assert items["A sonnet for another machine"].comments == 477
    assert "Tell HN: Merry Christmas" not in items
    assert "Shellvetica" not in items
    assert not any("twitter.com" in i.url or "reddit.com" in i.url for i in items.values())


@pytest.mark.parametrize("title, url, expected", [
    ("Air Force shoots down drone", "https://yle.fi/a", False),
    ("An AI finds a comet", "https://example.com", True),
    ("How transformers work: a machine learning tour (2021)", "https://example.com", False),
    ("Weights released", "https://huggingface.co/some/model", True),
    ("Ask HN: Which LLM do you use?", "https://example.com", False),
])
def test_ai_filter(config, title, url, expected):
    assert is_ai_news(title, url, config.hackernews, 2026) is expected


def test_papers_need_upvotes():
    data = json.loads(sample("hf_papers.json"))
    everything = hf_papers.parse(data, 0)
    assert everything[0].url == "https://huggingface.co/papers/2612.38130"
    assert everything[0].text.startswith("Determining the optimal")
    assert all(i.points >= 5 for i in hf_papers.parse(data, 5))
    assert len(hf_papers.parse(data, 5)) < len(everything)


def test_one_source_failing_does_not_stop_the_rest(conn, fetcher, web, config):
    web.broken.add("hn.algolia.com")
    assert collect(conn, fetcher, config, NOW) == len(config.sources.enabled) - 1
    runs = {r["source"]: r for r in conn.execute("SELECT * FROM source_runs")}
    assert not runs["hackernews"]["ok"] and "hn.algolia.com" in runs["hackernews"]["error"]
    assert runs["openai"]["ok"] and runs["openai"]["item_count"] == 3
    # The address gets two retries.
    assert web.calls.count("https://hn.algolia.com/robots.txt") == 3


def test_page_that_changed_format_counts_as_failed(conn, fetcher, web, config):
    web.pages["https://www.anthropic.com/news"] = (b"<html>redesigned</html>", "text/html")
    collect(conn, fetcher, config, NOW)
    assert not conn.execute("SELECT ok FROM source_runs WHERE source = 'anthropic'").fetchone()["ok"]


def test_robots_txt_is_respected(conn, fetcher, web, config):
    web.robots["openai.com"] = "User-agent: *\nDisallow: /news/"
    collect(conn, fetcher, config, NOW)
    assert "robots.txt" in conn.execute("SELECT error FROM source_runs WHERE source = 'openai'").fetchone()["error"]
    assert "https://openai.com/news/rss.xml" not in web.calls


def test_known_items_get_new_points_not_new_rows(conn, fetcher, web, config):
    collect(conn, fetcher, config, NOW)
    count = conn.execute("SELECT COUNT(*) FROM raw_items").fetchone()[0]
    url = SOURCES["hackernews"].URL
    web.pages[url] = (web.pages[url][0].replace(b'"points": 349', b'"points": 400'), "application/json")
    collect(conn, fetcher, config, NOW)
    assert conn.execute("SELECT COUNT(*) FROM raw_items").fetchone()[0] == count
    assert conn.execute("SELECT points FROM raw_items WHERE title LIKE 'GLM-5.4%'").fetchone()[0] == 400
