from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Literal

from pydantic import BaseModel

Topic = Literal["models", "tools", "research", "benchmarks"]


@dataclass
class RawItem:
    """One entry as a source gave it to us."""

    source: str
    url: str
    title: str
    published_at: datetime
    text: str = ""
    points: int = 0
    comments: int = 0


def to_iso(when: datetime) -> str:
    """One fixed UTC format, so times also compare correctly as text in SQLite."""
    return when.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def from_iso(text: str) -> datetime:
    return datetime.strptime(text, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)


# What the API returns.


class StoryOut(BaseModel):
    id: int
    title: str
    summary: str
    source: str
    url: str
    published_at: str
    topic: Topic
    has_full_story: bool
    audio_url: str | None = None
    image_url: str | None = None
    tags: list[str]
    sample: bool


class EditionStory(StoryOut):
    rank: int


class StoryDetail(StoryOut):
    body: list[str]


class Edition(BaseModel):
    date: str
    built_at: str
    stories: list[EditionStory]


class SourceHealth(BaseModel):
    source: str
    quiet: bool
    last_ok: str | None
    last_error: str | None


class Health(BaseModel):
    status: Literal["ok", "degraded", "stale", "no_build"]
    last_good_build: str | None
    quiet_sources: list[str]
    sources: list[SourceHealth]
