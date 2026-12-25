from datetime import datetime

from ..fetch import Fetcher
from ..models import RawItem
from ..settings import Config
from ..text import squash

NAME = "hf_papers"
LABEL = "Hugging Face Papers"
OFFICIAL = False
URL = "https://huggingface.co/api/daily_papers"


def parse(data: list[dict], min_points: int) -> list[RawItem]:
    items = []
    for entry in data:
        paper = entry["paper"]
        if (paper.get("upvotes") or 0) < min_points:
            continue
        items.append(RawItem(
            source=NAME,
            url=f"https://huggingface.co/papers/{paper['id']}",
            title=squash(paper["title"]),
            # The day it was featured, not the day the paper was first uploaded.
            published_at=datetime.fromisoformat(paper.get("submittedOnDailyAt") or entry["publishedAt"]),
            text=squash(paper.get("summary") or ""),
            points=paper.get("upvotes") or 0,
            comments=entry.get("numComments") or 0,
        ))
    return items


def collect(fetcher: Fetcher, config: Config, now) -> list[RawItem]:
    return parse(fetcher.get(URL, params={"limit": 100}).json(), config.hf_papers.min_points)
