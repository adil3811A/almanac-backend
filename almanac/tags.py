"""Which companies and topics a story is about, for the app's "For you" tab. Worked out by rules, without the AI.

A story is about what its headline or the first sentence of its summary names. The rest of the text isn't used:
that is where companies are mentioned in passing. A company's own site also counts as being about that company.

The names in COMPANIES and TOPICS are what the app compares with, letter for letter. They must stay equal to
InterestGroups in the app's shared/src/commonMain/kotlin/com/adil/almanac/data/Interests.kt.
"""
import re
import sqlite3

from .text import on_domain

# Capital letters matter here: "Meta" but not "meta", "xAI" but not "XAI" (explainable AI).
# (?!...) lists what makes a word mean something else.
COMPANIES = {
    "OpenAI": r"OpenAI(?![ -](?:API[ -])?[Cc]ompatible)|ChatGPT|GPT[ -]?\d\w*|gpt-oss|Sora \d|DALL[-·]E"
              r"|Codex(?! (?:Sinaiticus|Vaticanus|Leicester|Gigas))",
    "Anthropic": r"Anthropic(?! [Pp]rinciple)|(?<!Jean )Claude(?! (?:Shannon|Monet|Debussy|L[eé]vi|Van Damme))"
                 r"|(?:Opus|Sonnet|Haiku|Fable) [3-9]",
    "Google": r"Google|DeepMind|Gemma|Veo \d|NotebookLM"
              r"|(?<!Project )Gemini(?! (?:[Ee]xchange|[Cc]rypto|[Oo]bservatory|[Tt]elescope|[Ss]pacecraft|North|South))",
    "Meta": r"Meta(?:(?=-(?:owned|backed|led|funded|built))|(?!-| (?:[Aa]nalys[ei]s|[Ll]earn(?:ing|er)|[Pp]rompting|[Rr]easoning|[Cc]ogniti"
            r"|[Rr]einforcement|RL|[Aa]gent|[Ee]valuation|[Oo]ptimiz(?:ation|er)|[Hh]arness|[Kk]nowledge|[Dd]escription|[Dd]ata(?! cent))))"
            r"|Facebook|Instagram|WhatsApp|Llama(?!\.cpp)",
    "Microsoft": r"Microsoft|GitHub Copilot|Copilot(?! for)|Azure|Windows 1[01]|Phi-\d",
    "Hugging Face": r"(?<!on )Hugging ?Face",
    "NVIDIA": r"NVIDIA|Nvidia|Nemotron|CUDA",
    "Mistral": r"Mistral(?!-class| [Ww]inds?)|Le Chat(?! Noir)",
    "DeepSeek": r"Deep[Ss]eek(?! [Mm]oment)",
    "xAI": r"xAI|(?<![Tt]o )Grok",
    "Apple": r"(?<!Big )Apple(?! (?:[Ss]ilicon|[Pp]ie|[Jj]uice|[Tt]ree|[Oo]rchard|[Cc]ider|Records|Valley))|Siri|iPhone",
    "Amazon": r"(?<![Tt]he )Amazon(?! (?:[Rr]ainforest|[Rr]iver|[Bb]asin|[Jj]ungle|[Ff]orest|[Rr]egion|[Dd]eforestation))|AWS|Alexa",
}

# Only addresses where the company itself writes. Hugging Face is missing because anyone can post there.
OWN_SITES = {
    "OpenAI": ["openai.com"],
    "Anthropic": ["anthropic.com", "claude.com"],
    "Google": ["blog.google", "deepmind.google", "research.google", "googleblog.com", "cloud.google.com", "ai.google.dev"],
    "Meta": ["ai.meta.com", "about.fb.com"],
    "Microsoft": ["microsoft.com", "microsoft.ai"],
    "NVIDIA": ["nvidia.com"],
    "Mistral": ["mistral.ai"],
    "DeepSeek": ["deepseek.com"],
    "xAI": ["x.ai"],
    "Apple": ["machinelearning.apple.com", "developer.apple.com"],
    "Amazon": ["aws.amazon.com", "aboutamazon.com", "amazon.science"],
}

# Capital letters don't matter here. "New models", "Research" and "Benchmarks" come from the label and topic instead.
# Common words need company: "AI agents" but not "agents", "voice mode" but not "voice".
TOPICS = {
    "New models": None,
    "Open models": r"open[ -]weights?|open(?:[ -]source)? (?:AI |language )?(?:models?|LLMs?)|open[ -]source AI|weights released",
    "On your phone": r"(?:smart)?phones?(?! (?:numbers?|calls?|scams?))|iPhones?|Android|on[ -]device",
    "Voice": r"voice[ -](?:mode|assistants?|agents?|models?|clon(?:e|es|ing)|recognition|chat|AI)|AI voices?"
             r"|text[ -]to[ -]speech|speech[ -]to[ -]text|speech (?:recognition|models?|synthesis|generation|translation)"
             r"|audio (?:models?|generation)|TTS",
    "Coding": r"(?<!predictive )(?<!sparse )(?<!video )(?<!neural )coding(?! (?:theory|task(?!s)))|programmers?|programming"
              r"|software (?:engineer(?:s|ing)?|develop(?:ers?|ment))|Claude Code|Codex(?! (?:Sinaiticus|Vaticanus|Leicester|Gigas))|GitHub Copilot|pull requests?"
              r"|code (?:generation|reviews?|editors?|editing|assistants?|completion|flaws|bugs|quality)",
    "Assistants": r"(?:AI|autonomous|personal|browser|coding|LLM)[ -](?:agents?|assistants?)|(?:voice|digital) assistants?"
                  r"|chatbots?|AI chat|ChatGPT|Siri|Alexa",
    "Office work": r"office work(?:ers?)?|office jobs|white[ -]collar|workplaces?|productivity|knowledge work(?:ers?)?"
                   r"|spreadsheets?|slide decks?|Microsoft (?:365|Office|Excel|Word|Teams)|Google (?:Docs|Sheets|Workspace)|Gmail",
    "Prices": r"(?<!stock )(?<!share )(?<!power )(?<!energy )(?<!electricity )(?<!oil )prices|price (?:cuts?|drops?|hikes?|rises?)"
              r"|pricing|cheaper|(?:AI|API|token|inference) costs?|costs (?:soar|rise|fall|drop)|subscriptions?|free tier",
    "Research": None,
    "Benchmarks": None,
    "Robots": r"robots?(?!\.txt)|robotics?|humanoids?|embodied",
}

NAMES = [*COMPANIES, *TOPICS]


def _whole_words(patterns: dict[str, str | None], flags: int = 0) -> dict[str, re.Pattern]:
    # No hyphen in front either: "Jean-Claude" and "ex-OpenAI" are not about the company.
    return {name: re.compile(rf"(?<![\w-])(?:{words})(?!\w)", flags) for name, words in patterns.items() if words}


_COMPANIES = _whole_words(COMPANIES)
_TOPICS = _whole_words(TOPICS, re.I)

# A company right after one of these is only a comparison, a part or someone's past.
_PASSING = re.compile(r"\b(?:than|like|unlike|such as|compared (?:to|with)|competitive with|similar to|alternatives? to"
                      r"|(?:based|built|trained|runs?|running) on|former)\s+$", re.I)


def _about(pattern: re.Pattern, text: str) -> bool:
    return any(not _PASSING.search(text[:match.start()]) for match in pattern.finditer(text))


def story_tags(row: sqlite3.Row) -> list[str]:
    """In the order of the app's list. Empty if nothing fits."""
    first_sentence = re.split(r"(?<=[.!?])\s", row["summary"].strip(), maxsplit=1)[0]
    text = f"{row['title']}\n{first_sentence}"
    found = {name for name, pattern in _COMPANIES.items() if _about(pattern, text)}
    found |= {name for name, sites in OWN_SITES.items() if on_domain(row["canonical_url"], sites)}
    found |= {name for name, pattern in _TOPICS.items() if pattern.search(text)}
    if row["label"] == "release" and row["topic"] == "models":
        found.add("New models")
    if row["source_name"] == "Hugging Face Models":  # only models anyone can download
        found.add("Open models")
    if "research" in (row["label"], row["topic"]):
        found.add("Research")
    if row["label"] == "benchmark" or row["topic"] == "benchmarks":
        found.add("Benchmarks")
    return [name for name in NAMES if name in found]
