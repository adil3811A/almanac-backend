"""New models that are trending on Hugging Face, from its public API.

Models made from another model (quantized, adapters, merges, fine-tunes) are skipped: they trend a lot but are not news.
"""
import re
from datetime import datetime, timedelta

from ..fetch import Fetcher
from ..models import RawItem
from ..settings import Config, ModelsConfig

NAME = "hf_models"
LABEL = "Hugging Face Models"
OFFICIAL = False
URL = "https://huggingface.co/api/models"

_COPY = re.compile(r"base_model:(quantized|adapter|merge|finetune):")
_FORMAT = re.compile(r"[-_](gguf|awq|gptq|mlx|bf16|fp16|fp8|nvfp4|int4|int8|bnb|[48]bit|comfy)$", re.I)


def parse(data: list[dict], config: ModelsConfig, since: datetime | None = None) -> list[RawItem]:
    found: dict[str, RawItem] = {}
    for model in data:
        author, _, name = model["id"].partition("/")
        created = datetime.fromisoformat(model["createdAt"])
        likes = model.get("likes") or 0
        if (not name or likes < config.min_likes or (since and created < since)
                or any(_COPY.match(t) for t in model.get("tags") or [])
                or any(w in name.lower() for w in config.skip_words)):
            continue
        # The same model in several file formats is one story.
        base = _FORMAT.sub("", name)
        key = f"{author}/{base}".lower()
        if key in found and found[key].points >= likes:
            continue
        kind = (model.get("pipeline_tag") or "").replace("-", " ")
        found[key] = RawItem(
            source=NAME, url=f"https://huggingface.co/{model['id']}",
            title=f"{author} releases {base}" + (f", a model for {kind}" if kind else ""),
            published_at=created, points=likes)
    return list(found.values())


def collect(fetcher: Fetcher, config: Config, now: datetime) -> list[RawItem]:
    data = fetcher.get(URL, params={"sort": "trendingScore", "direction": -1, "limit": 100, "full": "true"}).json()
    if not data:
        raise ValueError("no models listed")
    return parse(data, config.hf_models, now - timedelta(hours=config.collect.official_window_hours))
