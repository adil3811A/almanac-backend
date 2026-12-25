"""Off by default: Meta's robots.txt says automated collection needs written permission."""
from ..fetch import Fetcher
from ..models import RawItem
from ..settings import Config
from ._page import dated_links

NAME = "meta_ai"
LABEL = "Meta AI"
OFFICIAL = True
URL = "https://ai.meta.com/blog/"


def parse(html: str) -> list[RawItem]:
    return dated_links(NAME, html, URL, r"https://ai\.meta\.com/blog/[\w-]+/", need_heading=False)


def collect(fetcher: Fetcher, config: Config, now) -> list[RawItem]:
    return parse(fetcher.get(URL).text)
