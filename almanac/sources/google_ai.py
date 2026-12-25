from ..fetch import Fetcher
from ..models import RawItem
from ..settings import Config
from ._rss import parse_feed

NAME = "google_ai"
LABEL = "Google AI"
OFFICIAL = True
URL = "https://blog.google/technology/ai/rss/"


def parse(content: bytes) -> list[RawItem]:
    return parse_feed(NAME, content)


def collect(fetcher: Fetcher, config: Config, now) -> list[RawItem]:
    return parse(fetcher.get(URL).content)
