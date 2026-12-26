"""Google Gemini over plain HTTP: https://ai.google.dev/api/generate-content"""
import time

import httpx

from . import LLMError, Reply

URL = "https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"
WAITS = (2, 6, 15)  # seconds before each retry; "high demand" errors are common and short


MAX_WAIT = 65  # a per-minute limit is worth waiting for once, a daily one is not


def _asked_to_wait(response: httpx.Response) -> float:
    """How long Google says to wait when a limit is reached, for example "34s". 0 if it doesn't say."""
    try:
        delays = [d["retryDelay"] for d in response.json()["error"]["details"] if "retryDelay" in d]
        return float(delays[0].removesuffix("s")) + 1
    except (ValueError, KeyError, TypeError, IndexError, AttributeError):
        return 0.0


def _limits(response: httpx.Response) -> str:
    """The limits Google names in a 429, for example "GenerateRequestsPerDayPerProjectPerModel-FreeTier = 20"."""
    try:
        violations = [v for d in response.json()["error"]["details"] for v in d.get("violations", [])]
        return ", ".join(dict.fromkeys(
            f"{v['quotaId']} = {v.get('quotaValue', '?')}" for v in violations if v.get("quotaId")))
    except (ValueError, KeyError, TypeError, AttributeError):
        return ""


class Gemini:
    def __init__(self, api_key: str, model: str, transport: httpx.BaseTransport | None = None, waits=WAITS):
        if not model:
            raise ValueError("set ALMANAC_LLM_MODEL in .env")
        self.url = URL.format(model=model)
        self.waits = waits
        self.used_up = ""  # the daily limit that was reached; nothing more is sent after that
        # The key goes in a header, never in the address, so it can't end up in a log.
        self.client = httpx.Client(headers={"x-goog-api-key": api_key}, timeout=90, transport=transport)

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
        if self.used_up:
            raise LLMError(self.used_up)
        problem, limited = "", False
        for wait in (*self.waits, None):
            asked = 0.0
            try:
                response = self.client.post(self.url, json=body)
                if response.status_code == 200:
                    return response.json()
                try:
                    detail = response.json()["error"]["message"][:200]
                except (ValueError, KeyError, TypeError):
                    detail = ""
                asked = _asked_to_wait(response)
                problem = f"HTTP {response.status_code} {detail}".strip()
                if response.status_code == 429:
                    names = _limits(response)
                    if names:
                        problem = f"HTTP 429 limit reached: {names}"
                    # Google may suggest a short wait for a daily limit too, so its name counts as well.
                    if "PerDay" in names or asked > MAX_WAIT:
                        self.used_up = f"Gemini: {problem}"
                        break
                    if limited:
                        break
                    limited = True
                elif response.status_code < 500:
                    break
            except (httpx.HTTPError, ValueError) as e:
                problem = type(e).__name__
            if wait is not None:
                time.sleep(max(wait, asked))
        raise LLMError(f"Gemini: {problem}")
