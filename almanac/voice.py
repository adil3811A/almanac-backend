"""Reads the newest edition's stories aloud and saves them as MP3: python -m almanac.voice

Runs after the build, so a story can be read before it can be heard. The voice is Kokoro. It runs on this
computer's processor, without internet or cost. Get its files once with --download.
"""
import argparse
import fcntl
import hashlib
import json
import logging
import re
import sqlite3
import subprocess
import sys
import tempfile
from collections.abc import Callable
from pathlib import Path

import httpx

from . import db
from .settings import Settings, VoiceConfig, load_config

log = logging.getLogger(__name__)

RATE = 24_000  # samples a second, fixed by Kokoro
FILES_AT = "https://github.com/thewh1teagle/kokoro-onnx/releases/download/model-files-v1.1/"
# The full-size model. The smaller int8 one took almost twice as long on Adil's laptop.
MODEL, VOICES = "kokoro-v1.0.onnx", "voices-v1.0.bin"
SHA256 = {
    MODEL: "beb0d1848dee9a49da392cc3df26958d46cfa35d321edf434f52949153f0df3a",
    VOICES: "bca610b8308e8d99f32e6fe4197e7ec01679264efed0cac9140fe9c29f1fbf7d",
}

# Text in, 32-bit float samples out.
Speak = Callable[[str], bytes]

CURRENCIES = {"$": "dollar", "€": "euro", "£": "pound", "₹": "rupee"}
SIZES = {"k": "thousand", "m": "million", "b": "billion", "bn": "billion", "t": "trillion"}
NUMBER = r"\d+(?:,\d{3})*(?:\.\d+)?"
MONEY = re.compile(rf"([$€£₹])({NUMBER})(?:\s?(thousand|million|billion|trillion|[kmbt]|bn)\b)?", re.IGNORECASE)


def _money(match: re.Match) -> str:
    sign, number, size = match.groups()
    size = SIZES.get(size.lower(), size.lower()) if size else ""
    name = CURRENCIES[sign] + ("" if number == "1" and not size else "s")
    return " ".join(part for part in (number, size, name) if part)


def spoken(text: str, say: dict[str, str]) -> str:
    """Writes out what the voice reads wrongly. It says "$1.2B" as "dollar one point two bee"."""
    text = re.sub(r"https?://\S*[^\s.,;:!?)]", "a link", text)
    text = MONEY.sub(_money, text)
    text = re.sub(rf"\b({NUMBER})([KMBT])\b", lambda m: f"{m[1]} {SIZES[m[2].lower()]}", text)
    text = re.sub(rf"\b({NUMBER})x\b", r"\1 times", text)
    text = re.sub(r"~\s?(?=\d)", "about ", text)
    for word, sounds_like in say.items():
        text = re.sub(rf"(?<!\w){re.escape(word)}(?!\w)", lambda _: sounds_like, text)
    return text


def script(story: sqlite3.Row, say: dict[str, str]) -> str:
    """The whole story as it is read out. Each part ends like a sentence, so the voice pauses there."""
    parts = [story["title"], story["summary"], *json.loads(story["body"])]
    parts = [part.strip() for part in parts if part.strip()]
    return "\n".join(spoken(part if part[-1] in ".!?…\"”" else part + ".", say) for part in parts)


def audio_file(folder: Path, story: sqlite3.Row, voice: VoiceConfig) -> Path | None:
    """Where a story's audio belongs. None for sample text and bare headlines, which aren't worth hearing.

    The name changes with the text and the voice, so old audio is never played over a rewritten story.
    """
    if story["is_sample"] or not story["summary"]:
        return None
    made_from = json.dumps([script(story, voice.say), voice.name, voice.speed])
    return folder / f"{story['id']}-{hashlib.sha256(made_from.encode()).hexdigest()[:12]}.mp3"


def save_mp3(samples: bytes, path: Path, voice: VoiceConfig) -> None:
    """At an even loudness, as podcasts have. The file appears only once it is whole."""
    part = path.with_suffix(".part")
    try:
        subprocess.run(
            ["ffmpeg", "-hide_banner", "-loglevel", "error", "-y", "-f", "f32le", "-ar", str(RATE), "-ac", "1", "-i", "-",
             "-af", "loudnorm=I=-16:TP=-1.5", "-ar", str(RATE), "-c:a", "libmp3lame", "-b:a", f"{voice.kbps}k",
             "-f", "mp3", str(part)],
            input=samples, check=True, capture_output=True)
        part.replace(path)
    finally:
        part.unlink(missing_ok=True)


def make_audio(conn: sqlite3.Connection, folder: Path, voice: VoiceConfig, load: Callable[[], Speak]) -> tuple[int, int]:
    """Returns how many files were made and how many failed. load is only called when there is something to read."""
    folder.mkdir(parents=True, exist_ok=True)
    stories = conn.execute(
        """SELECT s.* FROM edition_stories e JOIN stories s ON s.id = e.story_id
           WHERE e.date = (SELECT MAX(date) FROM editions) ORDER BY e.rank""").fetchall()
    speak = None
    made = failed = 0
    for story in stories:
        path = audio_file(folder, story, voice)
        if path is None or path.exists():
            continue
        speak = speak or load()
        try:
            save_mp3(speak(script(story, voice.say)), path, voice)
            made += 1
            log.info("story %d can be heard: %s", story["id"], path.name)
        except Exception as e:  # one story the voice can't read must not silence the others
            failed += 1
            detail = e.stderr.decode(errors="replace").strip() if isinstance(e, subprocess.CalledProcessError) else e
            log.warning("no audio for story %d: %s", story["id"], detail)
    if stories:
        _remove_old(conn, folder, voice)
    return made, failed


def _remove_old(conn: sqlite3.Connection, folder: Path, voice: VoiceConfig) -> None:
    kept = conn.execute(
        """SELECT DISTINCT s.* FROM edition_stories e JOIN stories s ON s.id = e.story_id
           WHERE e.date IN (SELECT date FROM editions ORDER BY date DESC LIMIT ?)""", (voice.editions_kept,))
    wanted = {audio_file(folder, story, voice) for story in kept}
    for path in folder.glob("*.mp3"):
        if path not in wanted:
            path.unlink()


def load_kokoro(folder: Path, voice: VoiceConfig) -> Speak:
    try:
        from kokoro_onnx import Kokoro
    except ImportError as e:
        raise RuntimeError("the voice isn't installed. Run: uv sync --extra voice") from e
    if not all((folder / name).exists() for name in SHA256):
        raise RuntimeError("the voice's files are missing. Run: python -m almanac.voice --download")
    kokoro = Kokoro(str(folder / MODEL), str(folder / VOICES))

    def speak(text: str) -> bytes:
        samples, rate = kokoro.create(text, voice=voice.name, speed=voice.speed, lang=voice.language)
        assert rate == RATE
        return samples.astype("<f4").tobytes()

    return speak


def download(folder: Path) -> None:
    """About 350 MB, once. A file that isn't exactly the expected one is thrown away."""
    folder.mkdir(parents=True, exist_ok=True)
    for name, expected in SHA256.items():
        path = folder / name
        if path.exists():
            continue
        found = hashlib.sha256()
        with tempfile.NamedTemporaryFile(dir=folder, delete=False) as file:
            part = Path(file.name)
            try:
                with httpx.stream("GET", FILES_AT + name, follow_redirects=True, timeout=60) as response:
                    response.raise_for_status()
                    for chunk in response.iter_bytes():
                        file.write(chunk)
                        found.update(chunk)
                file.flush()
                if found.hexdigest() != expected:
                    raise RuntimeError(f"{name} is not the expected file")
                part.replace(path)
            finally:
                part.unlink(missing_ok=True)
        log.info("saved %s", path)


def main() -> int:
    parser = argparse.ArgumentParser(prog="python -m almanac.voice", description="Make audio for the newest edition.")
    parser.add_argument("--download", action="store_true", help="get the voice's files, about 350 MB, then stop")
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s", stream=sys.stderr)
    logging.getLogger("httpx").setLevel(logging.WARNING)
    logging.getLogger("phonemizer").setLevel(logging.ERROR)

    settings = Settings()
    if args.download:
        download(settings.voice_folder())
        return 0
    voice = load_config(settings.resolve(settings.ranking_path)).voice
    if not voice.enabled:
        log.info("audio is switched off in ranking.toml")
        return 0
    folder = settings.audio_folder()
    folder.mkdir(parents=True, exist_ok=True)
    conn = db.init(settings.resolve(settings.db_path))
    with open(folder / "voice.lock", "w") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            log.error("audio is already being made")
            return 1
        try:
            made, failed = make_audio(conn, folder, voice, lambda: load_kokoro(settings.voice_folder(), voice))
        except RuntimeError as e:
            log.error("no audio: %s", e)
            return 1
    log.info("%d audio files made, %d failed", made, failed)
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
