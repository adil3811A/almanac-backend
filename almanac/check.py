"""Step 6: does the written story say only what the source says, in different words?

Strict on purpose. A false alarm costs one retry; a missed invention costs trust.
"""
import re
import unicodedata
from os.path import commonprefix

_NUMBER = re.compile(
    r"(?<![\w.])(?:[$€£₹]\s?)?(\d+(?:[.,]\d+)*)(?:(?:\s|-)?(thousand|million|billion|trillion)\b|\s?(bn)\b|([KkMBT])\b)?")
_NUMBER_IN_WORD = re.compile(r"\d+(?:[.,]\d+)*")
_SCALE = {"thousand": 1e3, "k": 1e3, "million": 1e6, "m": 1e6, "billion": 1e9, "bn": 1e9, "b": 1e9,
          "trillion": 1e12, "t": 1e12}
_NUMBER_WORDS = {w: float(n) for n, w in enumerate(
    "two three four five six seven eight nine ten eleven twelve thirteen fourteen fifteen sixteen seventeen "
    "eighteen nineteen twenty".split(), start=2)}
_WORD = re.compile(r"\w+(?:['.]\w+)*")
_SENTENCE_START = re.compile(r"(?:^|[.!?:]['\")]?\s+|\n\s*)['\"(]?$")

# Words that often open a sentence and are not names. Anything else that is
# capitalised must be in the source.
_OPENERS = set("""
a about according across additionally after against all almost along already also although among an and another any
anyone are around as at based because before behind being below beneath besides between beyond both but by can
companies compared critics currently customers despite details developers do does due during each earlier early either
engineers even every everyone experts few finally first following for from full further given had has have he help her
here his how however i if in independent initially inside instead into is it its just last later like limited longer
looking many meanwhile more moreover most much nearly neither new newer next no none nor not nothing notably now of
offering official often old older on once one only or organizations other others our out over overall part people
perhaps previous previously rather readers recent recently researchers results scientists second separately several
she similar similarly since so some sometimes still studies such support teams testing tests than that the their them
then there these they third this those though through throughout to today together two under unlike until up upon use
used users using we what when where whether which while who whose why will with within without work workers yet you
your
""".split()) | set(_NUMBER_WORDS)


# Endings of ordinary words that names of this length almost never have, and the names that do.
_ORDINARY_ENDING = re.compile(r"[a-z]{3,}(?:ing|ly|ial|ical)")
_NAMES_WITH_THOSE_ENDINGS = {"boeing", "beijing", "jinping", "chongqing", "liaoning", "nanjing", "wyoming", "sterling", "browning",
                             "grammarly", "calendly"}


def _plain(text: str) -> str:
    text = unicodedata.normalize("NFKC", text)
    return text.replace("’", "'").replace("‘", "'").replace("“", '"').replace("”", '"')


def _value(digits: str, scale: str) -> float | str:
    if re.fullmatch(r"\d{1,3}(?:,\d{2,3})+(?:\.\d+)?", digits):  # 1,000,000 and 10,00,000
        digits = digits.replace(",", "")
    try:
        return round(float(digits) * _SCALE.get(scale.lower(), 1), 6)
    except ValueError:
        return digits  # a version such as 4.1.2


def _numbers(text: str) -> dict[float | str, str]:
    """Each number's value, with the way it was written."""
    found: dict[float | str, str] = {}
    for m in _NUMBER.finditer(text):
        found.setdefault(_value(m[1], m[2] or m[3] or m[4] or ""), m[0].strip())
    # Numbers inside names, such as Qwen4 or GPT-6.3.
    for m in re.finditer(r"[^\W\d_][\w.]*", text):
        for inner in _NUMBER_IN_WORD.findall(m[0]):
            found.setdefault(_value(inner, ""), m[0])
    for m in re.finditer(r"[a-z]+", text.lower()):
        if m[0] in _NUMBER_WORDS:
            found.setdefault(_NUMBER_WORDS[m[0]], m[0])
    return found


def _stem(word: str) -> str:
    word = word.lower().removesuffix("'s").replace("'", "").replace(".", "")
    return word[:-1] if len(word) > 3 and word.endswith("s") else word


def unknown_numbers(text: str, source: str) -> list[str]:
    allowed = _numbers(_plain(source))
    return [shown for value, shown in _numbers(_plain(text)).items() if value not in allowed]


def _ordinary(word: str, source_words: set[str]) -> bool:
    """Is this capitalised only because it opens a sentence? Used for no other position."""
    word = word.lower()
    if word in _OPENERS:
        return True
    if word in _NAMES_WITH_THOSE_ENDINGS:
        return False
    if _ORDINARY_ENDING.fullmatch(word) and len(word) >= 6:
        return True
    # Another form of a word the source uses in lower case: "Fiscal" for "fiscally", "Funding" for "funded".
    for theirs in source_words:
        same = len(commonprefix([word, theirs]))
        if same >= 5 and same >= min(len(word), len(theirs)) - 2:
            return True
    return False


def unknown_names(text: str, source: str) -> list[str]:
    text = _plain(text)
    # "AI" is what Almanac is about, even where a source spells it out.
    allowed = {_stem(w) for w in _WORD.findall(_plain(source))} | {"ai"}
    lower_case = {w for w in _WORD.findall(_plain(source)) if w.islower()}
    unknown = []
    for m in _WORD.finditer(text):
        word = m[0]
        if not any(c.isupper() for c in word) or _stem(word) in allowed:
            continue
        starts_sentence = bool(_SENTENCE_START.search(text[:m.start()]))
        if starts_sentence and word[1:].islower() and _ordinary(word, lower_case):
            continue
        if word in ("I", "A") and starts_sentence:
            continue
        unknown.append(word)
    return list(dict.fromkeys(unknown))


def copied_phrase(text: str, source: str, max_words: int) -> str | None:
    """The first run of more than max_words words that also appears in the source."""
    def words(t: str) -> list[str]:
        return re.findall(r"\w+", _plain(t).lower())

    size = max_words + 1
    theirs, ours = words(source), words(text)
    runs = {tuple(theirs[i:i + size]) for i in range(len(theirs) - size + 1)}
    return next((" ".join(ours[i:i + size]) for i in range(len(ours) - size + 1)
                 if tuple(ours[i:i + size]) in runs), None)


def problems(title: str, summary: str, body: list[str], source: str, max_copied_words: int) -> list[str]:
    """Everything wrong with a story, in words the writer can act on. Empty means it passed."""
    everything = "\n".join([title, summary, *body])
    found = []
    if numbers := unknown_numbers(everything, source):
        found.append("These numbers are not in the source: " + ", ".join(numbers))
    if names := unknown_names(everything, source):
        found.append("These names or capitalised words are not in the source: " + ", ".join(names))
    for part in (summary, *body):
        if phrase := copied_phrase(part, source, max_copied_words):
            found.append(f'This is copied word for word, rephrase it: "{phrase}"')
    return found
