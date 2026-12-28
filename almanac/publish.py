"""Puts the finished edition on Firebase Hosting as plain files: python -m almanac.publish

The files have the same addresses as in the API, so the app can't tell the difference. Everything here becomes
public. The folder is built from nothing each time and holds only what write_site() puts in it: never the
database, a key or sample text.
"""
import argparse
import json
import logging
import shutil
import sqlite3
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

from pydantic import BaseModel

from . import db
from .api import story_fields
from .models import Edition, EditionStory, StoryOut
from .settings import Config, Settings, load_config
from .voice import audio_file

log = logging.getLogger(__name__)

HOSTING = {
    "hosting": {
        "public": "public",
        "ignore": ["**/.*"],
        "headers": [
            # The files have no ending, so their type must be named.
            {"source": "/v1/**", "headers": [
                {"key": "Content-Type", "value": "application/json; charset=utf-8"},
                {"key": "Cache-Control", "value": "no-cache"}]},
            # The name changes with the sound, so a file never changes.
            {"source": "/audio/**", "headers": [
                {"key": "Content-Type", "value": "audio/mpeg"},
                {"key": "Cache-Control", "value": "public, max-age=604800, immutable"}]},
            {"source": "/**", "headers": [{"key": "X-Robots-Tag", "value": "noindex"}]},
        ],
    }
}


class NothingToPublish(Exception):
    pass


def _file(answer: BaseModel) -> str:
    """The API's answer, plus the text under its old name.

    App versions up to 1.0.2 look for "summary". Remove this once nobody uses them any more.
    """
    data = answer.model_dump()
    for story in data.get("stories", [data]):
        story["summary"] = story["text"]
    return json.dumps(data, ensure_ascii=False, separators=(",", ":"))


def write_site(conn: sqlite3.Connection, audio: Path, config: Config, folder: Path) -> tuple[str, int, int]:
    """Returns the edition's day, and how many stories it has and how many of them can be heard."""
    edition = conn.execute("SELECT * FROM editions ORDER BY date DESC LIMIT 1").fetchone()
    if not edition:
        raise NothingToPublish("no edition has been built yet")
    # Stories of the last few editions stay, for a phone that hasn't fetched the new list yet.
    rows = conn.execute(
        """SELECT e.date, e.rank, s.* FROM edition_stories e JOIN stories s ON s.id = e.story_id
           WHERE s.is_sample = 0 AND s.status IN ('written', 'summary_only')
             AND e.date IN (SELECT date FROM editions ORDER BY date DESC LIMIT ?)
           ORDER BY e.date DESC, e.rank""", (config.voice.editions_kept,)).fetchall()
    if not any(row["date"] == edition["date"] for row in rows):
        raise NothingToPublish("the newest edition has only sample text")

    shutil.rmtree(folder, ignore_errors=True)
    public = folder / "public"
    for name in ("v1/edition", "v1/stories", "audio"):
        (public / name).mkdir(parents=True)
    state = SimpleNamespace(audio_folder=audio, config=config)
    today = []
    done = set()
    for row in rows:
        fields = story_fields(row, state)
        if fields["audio_url"]:
            sound = audio_file(audio, row, config.voice)
            fields["audio_url"] = f"/audio/{sound.name}"
            shutil.copyfile(sound, public / "audio" / sound.name)
        if row["date"] == edition["date"]:
            # Counted again, so a left out sample leaves no gap.
            today.append(EditionStory(rank=len(today) + 1, **fields))
        if row["id"] not in done:
            done.add(row["id"])
            detail = StoryOut(**fields)
            (public / "v1/stories" / str(row["id"])).write_text(_file(detail), encoding="utf-8")
    whole = Edition(date=edition["date"], built_at=edition["built_at"], stories=today)
    (public / "v1/edition/today").write_text(_file(whole), encoding="utf-8")
    (folder / "firebase.json").write_text(json.dumps(HOSTING, indent=2), encoding="utf-8")
    return edition["date"], len(today), sum(1 for story in today if story.audio_url)


def upload(folder: Path, project: str) -> None:
    """With the Firebase tool, signed in as Adil. All files change at the same moment, or none do."""
    subprocess.run(["firebase", "deploy", "--only", "hosting", "--project", project, "--non-interactive"],
                   cwd=folder, check=True, capture_output=True, text=True, stdin=subprocess.DEVNULL, timeout=600)


def main() -> int:
    parser = argparse.ArgumentParser(prog="python -m almanac.publish", description="Upload the newest edition.")
    parser.add_argument("--dry-run", action="store_true", help="only write the files, to look at them first")
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s", stream=sys.stderr)

    settings = Settings()
    config = load_config(settings.resolve(settings.ranking_path))
    path = settings.resolve(settings.db_path)
    folder = path.parent / "hosting"
    try:
        day, stories, heard = write_site(db.init(path), settings.audio_folder(), config, folder)
        if args.dry_run:
            log.info("edition %s: %d stories, %d with audio, in %s", day, stories, heard, folder / "public")
            return 0
        upload(folder, settings.firebase_project)
    except NothingToPublish as e:
        log.error("nothing published: %s", e)
        return 1
    except FileNotFoundError as e:
        log.error("nothing published: %s is missing", e.filename)
        return 1
    except subprocess.CalledProcessError as e:
        log.error("nothing published. The Firebase tool said: %s", (e.stderr or e.stdout or "").strip()[-600:])
        return 1
    except subprocess.TimeoutExpired:
        log.error("nothing published: the upload took too long")
        return 1
    log.info("edition %s is online: %d stories, %d with audio", day, stories, heard)
    return 0


if __name__ == "__main__":
    sys.exit(main())
