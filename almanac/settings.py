"""Secrets and paths come from .env; tunable numbers come from config/ranking.toml."""
import tomllib
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

from pydantic import BaseModel, ConfigDict, Field, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict

ROOT = Path(__file__).resolve().parent.parent


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="ALMANAC_", env_file=ROOT / ".env", extra="ignore")

    db_path: Path = Path("data/almanac.db")
    ranking_path: Path = Path("config/ranking.toml")
    timezone: str = "Asia/Kolkata"
    llm_provider: str = "fake"
    llm_model: str = ""
    llm_api_key: SecretStr = SecretStr("")

    def resolve(self, path: Path) -> Path:
        return path if path.is_absolute() else ROOT / path

    def day(self, now: datetime) -> str:
        """The edition day, in the configured time zone."""
        return now.astimezone(ZoneInfo(self.timezone)).date().isoformat()


class Section(BaseModel):
    # A misspelled setting should fail loudly instead of being ignored.
    model_config = ConfigDict(extra="forbid")


class SourcesConfig(Section):
    enabled: list[str]


class CollectConfig(Section):
    window_hours: float = Field(gt=0)
    request_timeout_seconds: float = Field(gt=0)
    retries: int = Field(ge=0)
    article_timeout_seconds: float = Field(gt=0)
    article_retries: int = Field(ge=0)


class HackerNewsConfig(Section):
    min_points: int
    skip_title_prefixes: list[str]
    skip_domains: list[str]
    keywords_exact: list[str]
    keywords: list[str]
    ai_domains: list[str]


class PapersConfig(Section):
    min_points: int


class MergeConfig(Section):
    window_hours: float
    title_similarity: float = Field(gt=0, le=1)
    min_title_words: int


class RankConfig(Section):
    comment_weight: float
    half_life_hours: float = Field(gt=0)
    growth_weight: float
    growth_window_hours: float
    max_stories: int = Field(gt=0)
    min_score: float
    point_scale: dict[str, float]
    official_boost: dict[str, float]


class WritingConfig(Section):
    daily_cap_usd: float = Field(ge=0)
    input_usd_per_million: float = Field(ge=0)
    output_usd_per_million: float = Field(ge=0)
    max_output_tokens: int
    max_source_chars: int
    thin_source_chars: int
    max_copied_words: int


class HealthConfig(Section):
    stale_after_hours: float
    source_quiet_after_hours: float


class Config(Section):
    sources: SourcesConfig
    collect: CollectConfig
    hackernews: HackerNewsConfig
    hf_papers: PapersConfig
    merge: MergeConfig
    rank: RankConfig
    writing: WritingConfig
    health: HealthConfig


def load_config(path: Path) -> Config:
    with open(path, "rb") as f:
        return Config.model_validate(tomllib.load(f))
