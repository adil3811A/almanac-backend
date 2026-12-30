"""A story is the publisher's own words."""
import httpx
import pytest
from conftest import ARTICLE, NOW
from fastapi.testclient import TestClient

from almanac.api import create_app
from almanac.build import SITE_SLOGAN, run
from almanac.fetch import Fetcher
from almanac.llm.fake import FakeLLM
from almanac.text import opening, page_description

OWN = "The lab’s own description of its news, word for word."
SITE = "We are on a journey to advance and democratize artificial intelligence."


@pytest.mark.parametrize("head, expected", [
    (f'<meta property="og:description" content="{OWN}">', OWN),
    ('<meta name="description" content="Second"><meta property="og:description" content="First">', "First"),
    ('<meta property="og:description" content=""><meta name="description" content="Plain">', "Plain"),
    ('<meta property="og:description" content="AT&amp;amp;T &lt;b&gt;grows&lt;/b&gt;">', "AT&T grows"),
    ("", ""),
])
def test_page_description(head, expected):
    assert page_description(f"<html><head>{head}</head><body><p>Text</p></body></html>") == expected


@pytest.mark.parametrize("url, slogan", [
    ("https://huggingface.co/org/model", True), ("https://huggingface.co/blog/news", False),
    ("https://github.com/org/tool", False), ("https://github.com/org/tool/", False),
    ("https://github.com/org/tool/issues/4", True), ("https://openai.com/index/news", False),
])
def test_pages_whose_description_is_about_something_else(url, slogan):
    assert bool(SITE_SLOGAN.match(url)) is slogan


def test_opening_keeps_whole_sentences_and_changes_nothing():
    text = "One sentence is here. Version 3.5 is out now! " + "A third one goes on " * 20
    assert opening(text, 100) == "One sentence is here. Version 3.5 is out now!"
    assert opening("Short text", 100) == "Short text"
    cut = opening("word " * 100, 100)
    assert len(cut) <= 100 and cut.endswith("word…")
    assert opening("Dr. " + "Who went on and on " * 20, 100).endswith("…")


@pytest.fixture
def quoted_edition(conn, web, settings, config):
    def build(llm=None, page=None):
        def site(request):
            response = web(request)
            if response.content != ARTICLE.encode():
                return response
            if page:
                return page
            own_page = request.url.host != "huggingface.co" or request.url.path.startswith("/blog")
            words = OWN if own_page else SITE
            html = ARTICLE.replace("<body>", f'<head><meta property="og:description" content="{words}"></head><body>')
            return httpx.Response(200, text=html, headers={"content-type": "text/html"})
        with Fetcher(transport=httpx.MockTransport(site), backoff=0) as fetcher:
            assert run(conn, fetcher, llm, settings, config, NOW)
        with TestClient(create_app(settings)) as client:
            return client.get("/v1/edition/today").json()["stories"]
    return build


def test_publishers_words(quoted_edition, conn, config):
    stories = quoted_edition(FakeLLM())
    assert OWN in {s["text"] for s in stories}
    for s in stories:
        assert not s["sample"] and "summary" not in s
        assert SITE not in s["text"] and len(s["text"]) <= config.text.max_chars
    titles = {r["title"] for r in conn.execute("SELECT title FROM raw_items")}
    assert {s["title"] for s in stories} <= titles


def test_a_story_the_ai_wrote_before_gets_its_own_words_back(quoted_edition, conn):
    story = quoted_edition()[0]
    conn.execute("UPDATE stories SET title = 'AI title', summary = 'AI text', body = '[\"AI\"]', status = 'written' WHERE id = ?",
                 (story["id"],))
    assert quoted_edition()[0] == story


def test_githubs_filler_is_not_shown(quoted_edition):
    filler = "Contribute to org/tool development by creating an account on GitHub."
    html = f'<html><head><meta property="og:description" content="{filler}"></head><body>{ARTICLE}</body></html>'
    stories = quoted_edition(page=httpx.Response(200, text=html, headers={"content-type": "text/html"}))
    assert stories and not any("creating an account" in s["text"] for s in stories)


@pytest.mark.parametrize("page", [
    httpx.Response(403),
    httpx.Response(200, text="<html><body><p>Subscribe to read this.</p></body></html>", headers={"content-type": "text/html"}),
])
def test_a_story_without_a_whole_article_is_left_out_and_tried_again(quoted_edition, conn, page):
    with pytest.raises(AssertionError):
        quoted_edition(page=page)  # no edition at all: every page is like this
    assert conn.execute("SELECT COUNT(*) FROM editions").fetchone()[0] == 0
    conn.execute("UPDATE stories SET paragraphs = NULL")
    assert quoted_edition()
