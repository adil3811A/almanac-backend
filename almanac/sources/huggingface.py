from ..fetch import Fetcher
from ..models import RawItem
from ..settings import Config
from ._rss import parse_feed

NAME = "huggingface"
LABEL = "Hugging Face"
OFFICIAL = True
URL = "https://huggingface.co/blog/feed.xml"


def parse(content: bytes) -> list[RawItem]:
    return parse_feed(NAME, content)


def collect(fetcher: Fetcher, config: Config, now) -> list[RawItem]:
    return parse(fetcher.get(URL).content)
