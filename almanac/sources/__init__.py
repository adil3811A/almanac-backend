from . import anthropic, deepmind, google_ai, hackernews, hf_models, hf_papers, huggingface, meta_ai, openai
from .blogs import BLOGS

SOURCES = {m.NAME: m for m in (openai, anthropic, google_ai, deepmind, meta_ai, huggingface, *BLOGS, hackernews, hf_papers,
                              hf_models)}

# Kept longer than other sources: announcements and new models stay news for days.
LONG_LIVED = [name for name, m in SOURCES.items() if m.OFFICIAL or name == "hf_models"]
