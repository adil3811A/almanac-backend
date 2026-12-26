import json
from datetime import datetime, timezone
from pathlib import Path

import httpx
import pytest

from almanac import db
from almanac.fetch import Fetcher
from almanac.settings import ROOT, Settings, load_config
from almanac.sources import SOURCES

SAMPLES = Path(__file__).parent / "samples"
# Shortly after the samples were saved.
NOW = datetime(2026, 12, 25, 14, 0, tzinfo=timezone.utc)

ARTICLE = "<html><body><article>" + "".join(
    f"<p>Paragraph {n} says the lab released its new model to developers this week.</p>" for n in range(1, 15)
) + "</article></body></html>"


def sample(name: str) -> bytes:
    return (SAMPLES / name).read_bytes()


@pytest.fixture
def config():
    config = load_config(ROOT / "config/ranking.toml")
    config.rank.max_stories = 50  # the real file may hold a smaller number for testing
    return config


@pytest.fixture
def settings(tmp_path):
    return Settings(_env_file=None, db_path=tmp_path / "test.db", llm_provider="fake", llm_api_key="")


@pytest.fixture
def conn(settings):
    connection = db.init(settings.db_path)
    yield connection
    connection.close()


class Web:
    """Stands in for the internet: saved samples for sources, one plain article for the rest."""

    def __init__(self):
        self.broken: set[str] = set()  # hosts that answer 500
        self.robots: dict[str, str] = {}
        self.calls: list[str] = []
        self.pages = {}
        for name, source in SOURCES.items():
            path = next(SAMPLES.glob(f"{name}.*"))
            self.pages[source.URL] = (path.read_bytes(), "text/html" if path.suffix == ".html" else "application/json")

    def __call__(self, request: httpx.Request) -> httpx.Response:
        url = str(request.url.copy_with(query=None))
        self.calls.append(url)
        if request.url.host in self.broken:
            return httpx.Response(500)
        if request.url.path == "/robots.txt":
            rules = self.robots.get(request.url.host)
            return httpx.Response(200, text=rules) if rules else httpx.Response(404)
        content, kind = self.pages.get(url, (ARTICLE.encode(), "text/html"))
        return httpx.Response(200, content=content, headers={"content-type": kind})


@pytest.fixture
def web():
    return Web()


@pytest.fixture
def fetcher(web):
    with Fetcher(transport=httpx.MockTransport(web), backoff=0) as f:
        yield f


def answer(**changes) -> str:
    """A story that passes the checks against ARTICLE."""
    story = {
        "title": "New model reaches developers",
        "summary": "A lab has put out a new model. It is meant for developers.",
        "body": ["The model came out this week.", "It is aimed at developers.", "The lab made the release itself."],
        "topic": "models",
    }
    return json.dumps(story | changes)
