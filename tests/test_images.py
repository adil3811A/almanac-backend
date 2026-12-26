import sqlite3

import httpx
import pytest
from conftest import ARTICLE, NOW, answer
from fastapi.testclient import TestClient

from almanac import db
from almanac.api import create_app
from almanac.build import run
from almanac.fetch import Fetcher
from almanac.llm.fake import FakeLLM
from almanac.text import preview_image

PAGE = "https://a.com/news/story"
SKIP = ["cdn-thumbnails.huggingface.co"]


def meta(content, name="og:image", key="property"):
    return f'<meta {key}="{name}" content="{content}">'


@pytest.mark.parametrize("head, expected", [
    (meta("https://b.com/p.jpg?w=1200&amp;h=630"), "https://b.com/p.jpg?w=1200&h=630"),
    (meta("/p.jpg"), "https://a.com/p.jpg"),
    (meta("//b.com/p.jpg"), "https://b.com/p.jpg"),
    (meta("https://b.com/p.jpg", "twitter:image", "name"), "https://b.com/p.jpg"),
    (meta("http://b.com/p.jpg"), ""),
    (meta("http://b.com/p.jpg") + meta("https://b.com/s.jpg", "og:image:secure_url"), "https://b.com/s.jpg"),
    (meta(""), ""), (meta("data:image/png;base64,AAAA"), ""), (meta("javascript:alert(1)"), ""),
    (meta("https://[bad"), ""), (meta("https://user:pw@b.com/p.jpg"), ""), ("", ""),
    (meta("https://cdn-thumbnails.huggingface.co/social-thumbnails/papers/1/gradient.png"), ""),
])
def test_preview_image(head, expected):
    assert preview_image(f"<html><head>{head}</head><body></body></html>", PAGE, SKIP) == expected


@pytest.fixture
def built(conn, web, settings, config):
    """Builds with pages that offer a picture, and returns (stories from the API, addresses that were asked for)."""
    config.writing.input_usd_per_million = config.writing.output_usd_per_million = 1.0
    config.rank.max_stories = 5

    def build(llm, page, now=NOW):
        def site(request):
            response = web(request)
            return page(request) if response.content == ARTICLE.encode() else response
        with Fetcher(transport=httpx.MockTransport(site), backoff=0) as fetcher:
            assert run(conn, fetcher, llm, settings, config, now)
        with TestClient(create_app(settings)) as client:
            return client.get("/v1/edition/today").json()["stories"]
    return build


def with_picture(request):
    return httpx.Response(200, headers={"content-type": "text/html"},
                          content=ARTICLE.replace("<body>", f"<head>{meta('https://pics.com/a.jpg')}</head><body>"))


@pytest.mark.parametrize("llm", [None, FakeLLM(answer())])
def test_edition_returns_the_address_and_never_opens_the_picture(built, web, llm):
    assert {s["image_url"] for s in built(llm, with_picture)} == {"https://pics.com/a.jpg"}
    assert not any("pics.com" in call for call in web.calls)


def test_no_picture_is_null_and_the_page_is_not_opened_again(built, web):
    assert {s["image_url"] for s in built(FakeLLM(answer()), web)} == {None}
    # The pages offer one now, but they were already read.
    assert {s["image_url"] for s in built(FakeLLM(answer()), with_picture)} == {None}


def test_blocked_page_is_null_and_tried_again_next_time(built):
    llm = FakeLLM(answer())
    first = built(llm, lambda request: httpx.Response(403))
    assert first and {s["image_url"] for s in first} == {None}
    assert "https://pics.com/a.jpg" in {s["image_url"] for s in built(llm, with_picture)}


def test_older_database_gets_the_column(tmp_path):
    path = tmp_path / "old.db"
    db.init(path).close()
    old = sqlite3.connect(path)
    old.execute("ALTER TABLE stories DROP COLUMN image_url")
    old.commit()
    old.close()
    conn = db.init(path)
    assert "image_url" in {r["name"] for r in conn.execute("PRAGMA table_info(stories)")}
    conn.close()
