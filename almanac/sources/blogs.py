"""Official company blogs with an ordinary feed. To add one: a line here, its name under `enabled` and
`[rank.official_boost]` in ranking.toml, and a sample in tests/samples/.

Read the site's terms first. Left out because their terms forbid it or allow only non-commercial use (checked
29 December 2026): The Verge, Ars Technica, MIT Technology Review, NVIDIA, Apple.
"""
from dataclasses import dataclass
from datetime import datetime

from ..fetch import Fetcher
from ..models import RawItem
from ..settings import Config
from ._rss import parse_feed


@dataclass(frozen=True)
class Blog:
    """Looks the same as the source modules beside it."""

    NAME: str
    LABEL: str
    URL: str
    OFFICIAL: bool = True

    def parse(self, content: bytes) -> list[RawItem]:
        return parse_feed(self.NAME, content)

    def collect(self, fetcher: Fetcher, config: Config, now: datetime) -> list[RawItem]:
        return self.parse(fetcher.get(self.URL).content)


BLOGS = (
    Blog("google_research", "Google Research", "https://research.google/blog/rss/"),
    Blog("mistral", "Mistral AI", "https://mistral.ai/rss.xml"),
    Blog("github_ai", "GitHub", "https://github.blog/ai-and-ml/feed/"),
    Blog("aws_ml", "AWS Machine Learning", "https://aws.amazon.com/blogs/machine-learning/feed/"),
)
