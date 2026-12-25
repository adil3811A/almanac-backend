from ..fetch import Fetcher
from ..models import RawItem
from ..settings import Config
from ._page import dated_links

NAME = "anthropic"
LABEL = "Anthropic"
OFFICIAL = True
URL = "https://www.anthropic.com/news"


def parse(html: str) -> list[RawItem]:
    # Big launches are listed here but live outside /news/. Category links
    # ("/news/policy") carry no heading, which is what tells them apart.
    return dated_links(NAME, html, URL, r"https://www\.anthropic\.com/(?:[a-z]+/)?[\w-]+", need_heading=True)


def collect(fetcher: Fetcher, config: Config, now) -> list[RawItem]:
    return parse(fetcher.get(URL).text)
