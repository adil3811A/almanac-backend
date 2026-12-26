"""Secrets and paths come from .env; tunable numbers come from config/ranking.toml."""
import tomllib
from datetime import date, datetime
from pathlib import Path
from zoneinfo import ZoneInfo

from pydantic import BaseModel, ConfigDict, Field, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict

ROOT = Path(__file__).resolve().parent.parent


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="ALMANAC_", env_file=ROOT / ".env", extra="ignore")

    db_path: Path = Path("data/almanac.db")
    backup_dir: Path | None = None  # empty means a "backups" folder next to the database
    backups_kept: int = Field(default=7, gt=0)
    audio_dir: Path | None = None  # empty means an "audio" folder next to the database
    voice_dir: Path = Path("data/voice")  # the voice's own files, 350 MB
    ranking_path: Path = Path("config/ranking.toml")
    timezone: str = "Asia/Kolkata"
    firebase_project: str = "almanac-ai-news"
    firebase_key_file: Path | None = None  # only the path is kept here, never the key
    llm_provider: str = "fake"
    llm_model: str = ""
    llm_api_key: SecretStr = SecretStr("")

    def resolve(self, path: Path) -> Path:
        path = path.expanduser()
        return path if path.is_absolute() else ROOT / path

    def backup_folder(self) -> Path:
        return self.resolve(self.backup_dir or self.db_path.parent / "backups")

    def audio_folder(self) -> Path:
        return self.resolve(self.audio_dir or self.db_path.parent / "audio")

    def voice_folder(self) -> Path:
        return self.resolve(self.voice_dir)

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
    official_window_hours: float = Field(gt=0)
    never_read_domains: list[str]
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


class ModelsConfig(Section):
    min_likes: int
    skip_words: list[str]


class LabelsConfig(Section):
    model: str
    input_usd_per_million: float = Field(ge=0)
    output_usd_per_million: float = Field(ge=0)
    candidates: int = Field(gt=0)
    batch_size: int = Field(gt=0)
    extract_chars: int = Field(gt=0)
    max_output_tokens: int = Field(gt=0)
    keep: list[str]
    trusted_news: list[str]


class MergeConfig(Section):
    window_hours: float
    title_similarity: float = Field(gt=0, le=1)
    min_title_words: int


class RankConfig(Section):
    comment_weight: float
    half_life_hours: float = Field(gt=0)
    official_half_life_hours: float = Field(gt=0)
    growth_weight: float
    growth_window_hours: float
    max_stories: int = Field(gt=0)
    min_score: float
    papers_top: int
    max_papers_in_top: int
    point_scale: dict[str, float]
    official_boost: dict[str, float]
    official_domains: list[str]
    official_domain_boost: float


class WritingConfig(Section):
    daily_cap_usd: float = Field(ge=0)
    input_usd_per_million: float = Field(ge=0)
    output_usd_per_million: float = Field(ge=0)
    new_prices_from: date | None = None
    new_input_usd_per_million: float = Field(default=0, ge=0)
    new_output_usd_per_million: float = Field(default=0, ge=0)
    max_output_tokens: int
    max_source_chars: int
    thin_source_chars: int
    min_source_chars: int
    max_copied_words: int
    max_attempts: int = Field(gt=0)
    check_batch_size: int = Field(gt=0)
    check_max_output_tokens: int = Field(gt=0)


class ImagesConfig(Section):
    skip_domains: list[str]


class VoiceConfig(Section):
    enabled: bool
    name: str
    language: str
    speed: float = Field(ge=0.5, le=2)
    kbps: int = Field(ge=32, le=192)
    editions_kept: int = Field(gt=0)
    say: dict[str, str]


class AlertsConfig(Section):
    enabled: bool
    topic: str
    min_score: float
    labels: list[str] = Field(min_length=1)
    from_hour: int = Field(ge=0, le=23)
    until_hour: int = Field(ge=1, le=24)


class HealthConfig(Section):
    stale_after_hours: float
    source_quiet_after_hours: float


class Config(Section):
    sources: SourcesConfig
    collect: CollectConfig
    hackernews: HackerNewsConfig
    hf_papers: PapersConfig
    hf_models: ModelsConfig
    labels: LabelsConfig
    merge: MergeConfig
    rank: RankConfig
    writing: WritingConfig
    images: ImagesConfig
    voice: VoiceConfig
    alerts: AlertsConfig
    health: HealthConfig


def load_config(path: Path) -> Config:
    with open(path, "rb") as f:
        return Config.model_validate(tomllib.load(f))
