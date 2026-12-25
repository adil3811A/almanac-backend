import pytest

from almanac.check import copied_phrase, problems, unknown_names, unknown_numbers

SOURCE = """OpenAI
Introducing GPT-6.3 Astra
OpenAI's GPT-6.3 Astra scored 71.5% on SWE-bench and costs $1.5 million to run. Sam Altman said 12 teams tested it in
December. The 26B version supports 1,000,000 tokens, and three partners, among them Hugging Face, already use it."""


@pytest.mark.parametrize("text", [
    "GPT-6.3 scored 71.5 percent.",
    "It costs $1.5M to run.",
    "Twelve teams tried it.",
    "It handles 1 million tokens.",
    "The 26 billion version is out.",
    "3 partners use it.",
])
def test_numbers_in_the_source_pass(text):
    assert unknown_numbers(text, SOURCE) == []


@pytest.mark.parametrize("text, wrong", [
    ("It scored 72% overall.", "72"),
    ("It costs $1.5 billion.", "$1.5 billion"),
    ("GPT-6.4 is here.", "6.4"),
    ("Seven teams tried it.", "seven"),
])
def test_invented_numbers_are_caught(text, wrong):
    assert any(wrong in n for n in unknown_numbers(text, SOURCE))


@pytest.mark.parametrize("text", [
    "OpenAI’s model was tested by teams. The company, says Altman, is pleased.",
    "However, it is already used at Hugging Face.",
    "Partners praised it.",
    "Twelve teams tried the AI model.",
])
def test_names_in_the_source_pass(text):
    assert unknown_names(text, SOURCE) == []


@pytest.mark.parametrize("text, wrong", [
    ("It beats models from Google.", "Google"),
    ("Microsoft invested in it.", "Microsoft"),
    ("It was led by Sam Huang.", "Huang"),
    ("The model runs on iOS.", "iOS"),
])
def test_invented_names_are_caught(text, wrong):
    assert unknown_names(text, SOURCE) == [wrong]


def test_copying():
    copied = "The 26B version supports 1,000,000 tokens, and three partners, among them Hugging Face, already use it."
    assert copied_phrase(copied, SOURCE, 12)
    assert copied_phrase("Three partners are using the 26B version.", SOURCE, 12) is None


def test_problems_explain_themselves():
    found = problems("GPT-6.3 arrives", "Google paid 99 dollars.", [], SOURCE, 12)
    assert len(found) == 2 and "99" in found[0] and "Google" in found[1]
