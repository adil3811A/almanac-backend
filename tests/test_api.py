from datetime import datetime, timedelta
from unittest.mock import Mock

import pytest
from conftest import NOW
from fastapi.testclient import TestClient

from almanac.api import create_app
from almanac.build import run, save_edition
from almanac.collect import collect


@pytest.fixture
def client(settings):
    with TestClient(create_app(settings)) as c:
        yield c


@pytest.fixture
def edition(conn, fetcher, settings, config):
    run(conn, fetcher, None, settings, config, NOW)


def test_before_the_first_build(client):
    assert client.get("/v1/edition/today").status_code == 404
    assert client.get("/health").json()["status"] == "no_build"


def test_edition(client, edition):
    data = client.get("/v1/edition/today").json()
    assert (data["date"], data["built_at"]) == ("2026-12-25", "2026-12-25T14:00:00Z")
    assert [s["rank"] for s in data["stories"]] == list(range(1, len(data["stories"]) + 1))
    assert set(data["stories"][0]) == {
        "id", "rank", "title", "text", "source", "url", "published_at", "topic",
        "audio_url", "image_url", "tags", "sample"}
    assert data["stories"][0]["sample"] is False and data["stories"][0]["audio_url"] is None


def test_tags(client, edition, conn):
    first, second = conn.execute("SELECT story_id FROM edition_stories ORDER BY rank LIMIT 2").fetchall()
    change = "UPDATE stories SET title = ?, summary = '', canonical_url = 'https://a.test', label = ?, topic = 'models' WHERE id = ?"
    conn.execute(change, ("OpenAI ships a model", "release", first[0]))
    conn.execute(change, ("A quiet day", "industry news", second[0]))
    stories = client.get("/v1/edition/today").json()["stories"]
    assert [s["tags"] for s in stories[:2]] == [["OpenAI", "New models"], []]
    assert client.get(f"/v1/stories/{first[0]}").json()["tags"] == ["OpenAI", "New models"]


def test_falls_back_to_the_latest_edition(client, edition, conn):
    story_id = conn.execute("SELECT story_id FROM edition_stories").fetchone()[0]
    conn.execute("DELETE FROM edition_stories")
    conn.execute("DELETE FROM editions")
    save_edition(conn, "2026-12-19", [story_id], NOW - timedelta(days=6))
    save_edition(conn, "2026-12-20", [story_id], NOW - timedelta(days=5))
    assert client.get("/v1/edition/today").json()["date"] == "2026-12-20"


def test_etag(client, edition, conn, fetcher, settings, config):
    first = client.get("/v1/edition/today")
    tag = {"If-None-Match": first.headers["etag"]}
    again = client.get("/v1/edition/today", headers=tag)
    assert again.status_code == 304 and again.content == b"" and again.headers["etag"] == first.headers["etag"]
    # A rebuild that changes nothing still counts as unchanged.
    conn.execute("UPDATE editions SET built_at = '2026-12-25T17:00:00Z'")
    assert client.get("/v1/edition/today", headers=tag).status_code == 304
    conn.execute("UPDATE stories SET title = 'Changed'")
    assert client.get("/v1/edition/today", headers=tag).status_code == 200


def test_story(client, edition):
    listed = client.get("/v1/edition/today").json()["stories"][0]
    assert client.get(f"/v1/stories/{listed['id']}").json() == {k: v for k, v in listed.items() if k != "rank"}


def test_unknown_story(client, edition):
    assert client.get("/v1/stories/99999").status_code == 404


def test_health(client, conn, fetcher, web, settings, config, monkeypatch):
    now = NOW  # the saved samples are only fresh on their own day
    monkeypatch.setattr("almanac.api.datetime", Mock(wraps=datetime, now=lambda tz=None: now))
    web.broken.add("openai.com")
    conn.execute("INSERT INTO editions VALUES ('2026-12-25', ?)", (now.strftime("%Y-%m-%dT%H:%M:%SZ"),))
    collect(conn, fetcher, config, now)
    health = client.get("/health").json()
    assert health["status"] == "degraded" and health["quiet_sources"] == ["openai"]

    old = (now - timedelta(hours=31)).strftime("%Y-%m-%dT%H:%M:%SZ")
    conn.execute("UPDATE editions SET built_at = ?", (old,))
    assert client.get("/health").json()["status"] == "stale"
