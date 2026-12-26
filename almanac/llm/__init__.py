"""One small interface, so the rest of the server never knows which AI company is used.

To add a company: write a file here with a class that has complete(), and add it to PROVIDERS.
"""
from collections.abc import Callable
from dataclasses import dataclass
from typing import Protocol

from ..settings import Settings


class LLMError(Exception):
    """The call itself failed (network, rate limit, refusal). The story is tried again next run."""


@dataclass
class Reply:
    text: str
    input_tokens: int
    output_tokens: int


class LLM(Protocol):
    def complete(self, system: str, prompt: str, max_output_tokens: int) -> Reply:
        """Send one prompt. Raise LLMError on failure."""


def _gemini(api_key: str, model: str) -> LLM:
    from .gemini import Gemini
    return Gemini(api_key, model)


# name in .env -> function(api_key, model) that returns an LLM
PROVIDERS: dict[str, Callable[[str, str], LLM]] = {"gemini": _gemini}


def make_llm(settings: Settings, model: str = "") -> LLM | None:
    """None means there is no real writer yet, so stories are filled with marked sample text."""
    key = settings.llm_api_key.get_secret_value()
    if settings.llm_provider == "fake" or not key:
        return None
    if settings.llm_provider not in PROVIDERS:
        known = ", ".join(["fake", *PROVIDERS])
        raise ValueError(f"unknown ALMANAC_LLM_PROVIDER '{settings.llm_provider}' (known: {known})")
    return PROVIDERS[settings.llm_provider](key, model or settings.llm_model)
