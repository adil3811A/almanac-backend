"""Google Gemini over plain HTTP: https://ai.google.dev/api/generate-content"""
import time

import httpx

from . import LLMError, Reply

URL = "https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"
WAITS = (2, 6, 15)  # seconds before each retry; "high demand" errors are common and short


class Gemini:
    def __init__(self, api_key: str, model: str, transport: httpx.BaseTransport | None = None, waits=WAITS):
        if not model:
            raise ValueError("set ALMANAC_LLM_MODEL in .env")
        self.url = URL.format(model=model)
        self.waits = waits
        # The key goes in a header, never in the address, so it can't end up in a log.
        self.client = httpx.Client(headers={"x-goog-api-key": api_key}, timeout=45, transport=transport)

    def complete(self, system: str, prompt: str, max_output_tokens: int) -> Reply:
        body = {
            "systemInstruction": {"parts": [{"text": system}]},
            "contents": [{"role": "user", "parts": [{"text": prompt}]}],
            "generationConfig": {
                "maxOutputTokens": max_output_tokens,  # thinking counts towards this
                "thinkingConfig": {"thinkingLevel": "LOW"},
                "responseFormat": {"text": {"mimeType": "APPLICATION_JSON"}},
            },
        }
        data = self._post(body)
        usage = data.get("usageMetadata", {})
        parts = [p for c in data.get("candidates", [])[:1] for p in c.get("content", {}).get("parts", [])]
        # A blocked or cut-off answer comes back as empty or broken text. It is still paid for, so it is still counted.
        return Reply(
            text="".join(p.get("text", "") for p in parts if not p.get("thought")),
            input_tokens=usage.get("promptTokenCount", 0),
            output_tokens=usage.get("candidatesTokenCount", 0) + usage.get("thoughtsTokenCount", 0))

    def _post(self, body: dict) -> dict:
        problem = ""
        for wait in (*self.waits, None):
            try:
                response = self.client.post(self.url, json=body)
                if response.status_code == 200:
                    return response.json()
                try:
                    detail = response.json()["error"]["message"][:200]
                except (ValueError, KeyError, TypeError):
                    detail = ""
                problem = f"HTTP {response.status_code} {detail}".strip()
                if response.status_code != 429 and response.status_code < 500:
                    break
            except (httpx.HTTPError, ValueError) as e:
                problem = type(e).__name__
            if wait is not None:
                time.sleep(wait)
        raise LLMError(f"Gemini: {problem}")
