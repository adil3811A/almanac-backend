import pytest

from almanac.tags import COMPANIES, NAMES, OWN_SITES, story_tags


def tags(title="", summary="", label=None, topic="tools", url="https://a.test/1", source="A"):
    return story_tags(dict(title=title, summary=summary, label=label, topic=topic, canonical_url=url, source_name=source))


def test_the_names_are_the_ones_in_the_app():
    # Copied from InterestGroups in the app's Interests.kt. The app compares letter for letter, so a name that
    # changes there must change here and in almanac/tags.py, or its stories silently leave "For you".
    assert NAMES == [
        "OpenAI", "Anthropic", "Google", "Meta", "Microsoft", "Hugging Face", "NVIDIA", "Mistral", "DeepSeek", "xAI",
        "Apple", "Amazon",
        "New models", "Open models", "On your phone", "Voice",
        "Coding", "Assistants", "Office work", "Prices",
        "Research", "Benchmarks", "Robots"]
    assert set(OWN_SITES) <= set(COMPANIES)


@pytest.mark.parametrize("title, expected", [
    ("OpenAI's next plan", ["OpenAI"]),
    ("GPT-6.3 is out", ["OpenAI"]),
    ("Opus 5.6 is out", ["Anthropic"]),
    ("What Claude 3D Builds produces", ["Anthropic"]),
    ("DeepMind and Gemini 4", ["Google"]),
    ("Meta-owned WhatsApp adds AI", ["Meta"]),
    ("Meta data centers grow", ["Meta"]),
    ("Meta learned of the leak in May", ["Meta"]),
    ("Llama 5 arrives", ["Meta"]),
    ("Azure outage", ["Microsoft"]),
    ("HuggingFace hires", ["Hugging Face"]),
    ("Nvidia and NVIDIA", ["NVIDIA"]),
    ("Le Chat gets a memory", ["Mistral"]),
    ("Grok answers wrongly", ["xAI"]),
    ("Apple delays Siri", ["Apple", "Assistants"]),
    ("Amazon hires for AWS", ["Amazon"]),
    ("US senator warns Meta, Google, OpenAI, SpaceX", ["OpenAI", "Google", "Meta"]),
    ("GLM-5.4 Weights Released", ["Open models"]),
    ("A small model for phones", ["On your phone"]),
    ("A new voice mode", ["Voice"]),
    ("Vibe coding at school", ["Coding"]),
    ("AI agents and chatbots", ["Assistants"]),
    ("AI in the workplace", ["Office work"]),
    ("API prices fall", ["Prices"]),
    ("Humanoid robots at work", ["Robots"]),
])
def test_names_and_other_names(title, expected):
    assert tags(title) == expected


@pytest.mark.parametrize("title", [
    "A meta-analysis of studies", "Meta-Learning for vision", "Meta Learning for vision", "Metadata rules",
    "An apple a day", "Apple Pie with AI", "Running on Apple Silicon", "The Amazon loses trees", "Amazon rainforest seen by AI",
    "Jean-Claude paints", "Claude Shannon and information", "The Anthropic Principle", "The Opus 1.5 audio format",
    "XAI: explaining decisions", "How to Grok attention", "Groq raises money", "Ollama and llama.cpp", "Longer Context Windows",
    "Mistral winds", "Gemini Observatory finds a star", "Codex Sinaiticus read again", "An OpenAI-compatible server",
    "Real estate agents worry", "A professor and three assistants", "Voices of concern", "Free speech online",
    "Opening an office in Canada", "Models excel at chess", "Stock prices fall", "What robots.txt can't do",
    "Advances in coding theory", "A phone call from the past", "Mobile manipulation",
])
def test_false_friends(title):
    assert tags(title) == []


@pytest.mark.parametrize("title", [
    "A lab's model is faster than Gemini", "A tool built on Claude", "A rival to apps such as ChatGPT",
    "Former Google engineer starts a company", "Ex-OpenAI researcher starts a company", "A model lands on Hugging Face",
])
def test_a_company_in_passing(title):
    assert not set(tags(title)) & set(COMPANIES)


def test_only_the_title_and_first_sentence_count():
    assert tags("A new lab", "It was started by Anthropic. Google is a customer.") == ["Anthropic"]
    # A name in passing doesn't hide the same name used properly.
    assert tags("Faster than Gemini", "Google answers with a new plan.") == ["Google"]
    assert tags("A quiet day") == []


def test_a_companys_own_site():
    assert tags("Animating worlds", url="https://openai.com/index/animating-worlds") == ["OpenAI"]
    assert tags("A post", url="https://www.anthropic.com/news/a") == ["Anthropic"]
    # Anyone can post on these.
    assert tags("A post", url="https://huggingface.co/someone/model") == []
    assert tags("A post", url="https://notopenai.com/a") == []


def test_topics_from_the_label_and_topic():
    assert tags("Hy4.1", label="release", topic="models") == ["New models"]
    assert tags("An app", label="release", topic="tools") == []
    assert tags("X", label="feature", topic="models") == []
    assert tags("X", label="benchmark", topic="research") == ["Research", "Benchmarks"]
    assert tags("X", label="research", topic="tools") == ["Research"]
    assert tags("X", topic="benchmarks") == ["Benchmarks"]
    assert tags("X", label="release", topic="models", source="Hugging Face Models") == ["New models", "Open models"]
