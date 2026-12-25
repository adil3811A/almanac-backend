"""For tests: hands back prepared answers and remembers what it was asked."""
from . import LLMError, Reply


class FakeLLM:
    def __init__(self, *answers: str | LLMError, input_tokens: int = 1000, output_tokens: int = 500):
        self.answers = list(answers)
        self.prompts: list[str] = []
        self.input_tokens = input_tokens
        self.output_tokens = output_tokens

    def complete(self, system: str, prompt: str, max_output_tokens: int) -> Reply:
        self.prompts.append(prompt)
        # The last answer repeats, so one answer can serve many stories.
        answer = self.answers.pop(0) if len(self.answers) > 1 else self.answers[0]
        if isinstance(answer, LLMError):
            raise answer
        return Reply(answer, self.input_tokens, self.output_tokens)
