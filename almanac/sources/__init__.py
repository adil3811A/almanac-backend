from . import anthropic, deepmind, google_ai, hackernews, hf_papers, huggingface, meta_ai, openai

SOURCES = {m.NAME: m for m in (openai, anthropic, google_ai, deepmind, meta_ai, huggingface, hackernews, hf_papers)}
