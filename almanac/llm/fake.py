"""For tests: sorts stories as told and remembers what it was asked."""
import json
import re

from . import Reply


class FakeLLM:
    def __init__(self, labels: dict[str, dict] | None = None, matches: list[tuple[str, str]] = ()):
        self.sorted: list[str] = []  # titles it was asked to label
        self.compared = 0
        self.labels = labels or {}  # title -> changes to the default label
        self.matches = matches  # (title of the claim, title of the report)

    def complete(self, system: str, prompt: str, max_output_tokens: int) -> Reply:
        if prompt.startswith("<stories-"):
            rows = self._rows(prompt, "stories")
            self.sorted += [r["title"] for r in rows]
            return Reply(json.dumps({"stories": [
                {"id": r["id"], "label": "release", "serious_claim": False, "reason": "test"}
                | self.labels.get(r["title"], {}) for r in rows]}), 0, 0)
        if prompt.startswith("<claims-"):
            self.compared += 1
            claims = {r["title"]: r["id"] for r in self._rows(prompt, "claims")}
            reports = {r["title"]: r["id"] for r in self._rows(prompt, "reports")}
            return Reply(json.dumps({"matches": [
                {"claim": claims[c], "report": reports[r]} for c, r in self.matches if c in claims and r in reports]}), 0, 0)
        raise AssertionError("the AI is only asked to sort stories")

    @staticmethod
    def _rows(prompt: str, name: str) -> list[dict]:
        return json.loads(re.search(rf"<{name}-\w+>\n(.*)\n</{name}-", prompt)[1])
