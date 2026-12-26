"""For tests: hands back prepared answers and remembers what it was asked."""
import json
import re

from . import LLMError, Reply


class FakeLLM:
    def __init__(self, *answers: str | LLMError, input_tokens: int = 1000, output_tokens: int = 500,
                 labels: dict[str, dict] | None = None, matches: list[tuple[str, str]] = (), checks: list[str] = ()):
        self.answers = list(answers)
        self.prompts: list[str] = []
        self.sorted: list[str] = []  # titles it was asked to label
        self.compared = 0
        self.labels = labels or {}  # title -> changes to the default label
        self.checks = list(checks)  # answers of the fact check, in order; then "no problems"
        self.checked: list[str] = []
        self.matches = matches  # (title of the claim, title of the report)
        self.input_tokens = input_tokens
        self.output_tokens = output_tokens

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
        if prompt.startswith("<story-"):
            self.checked.append(prompt)
            numbers = re.findall(r"^<story-(\d+)-", prompt, re.M)
            return Reply(self.checks.pop(0) if self.checks else json.dumps(
                {"stories": [{"story": int(n), "problems": []} for n in numbers]}), 0, 0)
        self.prompts.append(prompt)
        # The last answer repeats, so one answer can serve many stories.
        answer = self.answers.pop(0) if len(self.answers) > 1 else self.answers[0]
        if isinstance(answer, LLMError):
            raise answer
        return Reply(answer, self.input_tokens, self.output_tokens)

    @staticmethod
    def _rows(prompt: str, name: str) -> list[dict]:
        return json.loads(re.search(rf"<{name}-\w+>\n(.*)\n</{name}-", prompt)[1])
