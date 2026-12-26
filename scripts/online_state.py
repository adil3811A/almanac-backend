"""Used only by .github/workflows/daily.yml, where every run starts on an empty computer.

It brings back the database that the last run saved, decides what this run may do, and prepares the database for
saving. The saved copies are GitHub "artifacts" of the private repository.

  restore          get the newest saved database, or stop. Never quietly starts with an empty one.
  plan             may this run ask Gemini, and is there something to publish?
  check-edition    stop unless today's edition has enough real stories
  published        note that today's edition is online
  plan-alert       may an alert go out now?
  pack             copy and check the database, ready for saving
  voice-files      delete voice files that don't have the expected checksum
"""
import argparse
import hashlib
import json
import os
import sqlite3
import subprocess
import sys
import time
import zipfile
from contextlib import closing
from datetime import datetime, time as clock, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from almanac import db  # noqa: E402
from almanac.settings import Settings  # noqa: E402

STATE, CLAIM = "state-", "alert-"  # how the names of the artifacts start
ALERT_FROM, ALERT_UNTIL = clock(8, 5), clock(22, 0)
# Longer than any story stays in the ranking (official_window_hours), so an alert that was forgotten can't come again.
QUIET_AFTER_LOSS = timedelta(hours=96)
BUILDS_A_DAY = 3
BIG_COPY = 6_000_000  # about 60 copies are kept, and the free plan stores 500 MB
PACIFIC = ZoneInfo("America/Los_Angeles")  # Google's daily limit starts again at midnight there


class Stop(Exception):
    pass


def say(text: str) -> None:
    print(text, file=sys.stderr)


def output(**values) -> None:
    lines = "".join(f"{k}={str(v).lower() if isinstance(v, bool) else v}\n" for k, v in values.items())
    if os.environ.get("GITHUB_OUTPUT"):
        with open(os.environ["GITHUB_OUTPUT"], "a", encoding="utf-8") as f:
            f.write(lines)
    say(lines.strip())


class Online:
    """The database, and a small file beside it with what the database has no place for."""

    def __init__(self, settings: Settings, now: datetime):
        self.settings, self.now = settings, now
        self.db = settings.resolve(settings.db_path)
        self.file = self.db.with_name("online.json")
        self.packed = self.db.with_name("packed")
        self.today = settings.day(now)
        self.local = now.astimezone(ZoneInfo(settings.timezone))

    def notes(self) -> dict:
        return json.loads(self.file.read_text()) if self.file.exists() else {}

    def note(self, **changes) -> None:
        self.file.write_text(json.dumps(self.notes() | changes))

    def quota_day(self) -> str:
        return self.now.astimezone(PACIFIC).date().isoformat()

    def morning_quota_is_over(self) -> bool:
        """After about 1:30 PM in India (12:30 in the American summer), requests count for tomorrow's build."""
        morning = self.local.replace(hour=6, minute=0, second=0, microsecond=0)
        return self.now.astimezone(PACIFIC).date() > morning.astimezone(PACIFIC).date()

    def written(self) -> int:
        """Real stories with text in today's edition. Samples and bare headlines don't count."""
        with closing(db.init(self.db)) as conn:
            return conn.execute(
                """SELECT COUNT(*) FROM edition_stories e JOIN stories s ON s.id = e.story_id
                   WHERE e.date = ? AND s.is_sample = 0 AND s.summary != ''""", (self.today,)).fetchone()[0]


# --- the saved copies on GitHub ---

def gh(*args: str) -> bytes:
    done = subprocess.run(["gh", "api", *args], capture_output=True, timeout=300)
    if done.returncode:
        raise Stop(f"GitHub didn't answer: {done.stderr.decode(errors='replace').strip()[:300]}")
    return done.stdout


def saved_copies() -> list[dict]:
    """Newest first. Only from the branch this run is on, so a test branch can't replace the real database."""
    lines = gh("--paginate", f"repos/{os.environ['GITHUB_REPOSITORY']}/actions/artifacts?per_page=100",
               "--jq", ".artifacts[] | {id, name, digest, created_at, expired, branch: .workflow_run.head_branch}")
    found = [json.loads(line) for line in lines.splitlines() if line.strip()]
    ours = [a for a in found if not a["expired"] and a["branch"] == os.environ["GITHUB_REF_NAME"]]
    return sorted(ours, key=lambda a: (a["created_at"], a["id"]), reverse=True)


def check_db(path: Path) -> None:
    try:
        with closing(sqlite3.connect(path)) as conn:
            result = conn.execute("PRAGMA integrity_check").fetchone()[0]
            conn.execute("SELECT COUNT(*) FROM stories").fetchone()
    except sqlite3.DatabaseError as e:
        raise Stop(f"the saved database is damaged: {e}") from e
    if result != "ok":
        raise Stop(f"the saved database is damaged: {result[:300]}")


def unpack(blob: bytes, digest: str | None, online: Online) -> None:
    if digest and digest != "sha256:" + hashlib.sha256(blob).hexdigest():
        raise Stop("the saved copy didn't arrive whole. Run this again")
    online.db.parent.mkdir(parents=True, exist_ok=True)
    archive = online.db.with_name("saved.zip")
    archive.write_bytes(blob)
    with zipfile.ZipFile(archive) as z:
        # Only these two, by name: nothing else in the archive is ever written to disk.
        online.db.write_bytes(z.read("almanac.db"))
        online.file.write_bytes(z.read("online.json"))
    archive.unlink()
    check_db(online.db)


def fresh_start(online: Online) -> None:
    """An empty database whose story numbers begin above any used before.

    The app and the website know a story by its number, so number 1 must not come back as another story.
    """
    first = int(online.local.strftime("%y%m%d")) * 1000
    with closing(db.init(online.db)) as conn, db.transaction(conn):
        old = "2000-01-01T00:00:00Z"
        conn.execute("INSERT INTO raw_items (id, source, url, title, published_at, fetched_at) "
                     "VALUES (?, 'none', 'none', 'Placeholder', ?, ?)", (first, old, old))
        conn.execute("INSERT INTO stories (id, main_item_id, canonical_url, source_name, title, published_at, status) "
                     "VALUES (?, ?, 'none', 'none', 'Placeholder', ?, 'dropped')", (first, first, old))
    online.note(no_alerts_before=(online.now + QUIET_AFTER_LOSS).isoformat())


def restore(online: Online, args) -> None:
    if online.db.exists():
        raise Stop(f"{online.db} already exists. This command is only for GitHub's empty computers")
    copies = saved_copies()
    # The list can lag behind a moment, so wait for the copy that the job before this one has just made.
    for _ in range(6):
        if not args.at_least or any(str(a["id"]) == args.at_least for a in copies):
            break
        time.sleep(10)
        copies = saved_copies()
    else:
        raise Stop("the copy that was saved a moment ago isn't in GitHub's list yet")
    states = [a for a in copies if a["name"].startswith(STATE)]
    if not states:
        if not args.start_fresh:
            raise Stop("no saved database was found. If this is the first run, or it is really lost, run the workflow "
                       "by hand with 'start_fresh' ticked. No alerts go out for 4 days after that")
        fresh_start(online)
        say("started with an empty database")
        return
    newest = states[0]
    unpack(gh(f"repos/{os.environ['GITHUB_REPOSITORY']}/actions/artifacts/{newest['id']}/zip"), newest["digest"], online)
    say(f"restored {newest['name']} from {newest['created_at']}")
    claims = [a for a in copies if a["name"].startswith(CLAIM)]
    if claims and claims[0]["created_at"] > newest["created_at"]:
        # An alert may have gone out, but the database that knows about it was never saved.
        until = datetime.fromisoformat(claims[0]["created_at"]) + QUIET_AFTER_LOSS
        online.note(no_alerts_before=until.isoformat())
        say(f"it isn't certain what the last alert was, so none go out before {until}")


def pack(online: Online, args) -> None:
    online.packed.mkdir(exist_ok=True)
    target = online.packed / "almanac.db"
    target.unlink(missing_ok=True)
    with closing(sqlite3.connect(online.db)) as live, closing(sqlite3.connect(target)) as copy:
        live.backup(copy)
        copy.execute("PRAGMA journal_mode = DELETE")  # one file, complete on its own
        copy.execute("VACUUM")
    check_db(target)
    (online.packed / "online.json").write_text(json.dumps(online.notes()))
    with zipfile.ZipFile(online.db.with_name("size.zip"), "w", zipfile.ZIP_DEFLATED) as z:
        z.write(target)
    size = online.db.with_name("size.zip").stat().st_size
    if size > BIG_COPY:
        print(f"::warning::The database is {size / 1e6:.1f} MB when saved. Old items should be removed from it "
              "before the free 500 MB are full.")


# --- what this run may do ---

def plan(online: Online, args) -> None:
    ready = online.written() >= args.min_stories
    if ready:
        done = online.notes().get("published") == online.today
        output(build=False, finish=not done or args.mode == "finish")
        return
    if args.mode == "finish":
        raise Stop("there is no edition for today yet, so there is nothing to finish")
    if online.morning_quota_is_over() and not args.use_tomorrows_requests:
        raise Stop("today's edition is missing, but a build now would use the Gemini requests that tomorrow morning's "
                   "build needs. Readers keep the last edition. To build anyway, tick 'use_tomorrows_requests'")
    builds = online.notes().get("builds", {})
    count = builds.get(online.quota_day(), 0)
    if count >= BUILDS_A_DAY:
        raise Stop(f"{count} builds have already used today's Gemini requests")
    online.note(builds={online.quota_day(): count + 1})
    output(build=True, finish=True)


def check_edition(online: Online, args) -> None:
    count = online.written()
    if count < args.min_stories:
        raise Stop(f"today's edition has {count} written stories and needs {args.min_stories}. Nothing is published")
    say(f"{count} written stories")


def published(online: Online, args) -> None:
    online.note(published=online.today)


def plan_alert(online: Online, args) -> None:
    notes = online.notes()
    if not ALERT_FROM <= online.local.time() < ALERT_UNTIL:
        why = "it is too early or too late"
    elif notes.get("published") != online.today:
        # This is also how a build that GitHub never started gets noticed.
        raise Stop("today's edition isn't online, so there is no alert")
    elif online.now < datetime.fromisoformat(notes.get("no_alerts_before", "2000-01-01T00:00:00+00:00")):
        why = f"alerts are paused until {notes['no_alerts_before']}"
    elif any(a["name"] == CLAIM + online.today for a in saved_copies()):
        why = "today's alert was already looked at"
    else:
        output(send=True, claim=CLAIM + online.today)
        return
    say(f"no alert: {why}")
    output(send=False)


def voice_files(online: Online, args) -> None:
    from almanac.voice import SHA256
    for name, expected in SHA256.items():
        path = online.settings.voice_folder() / name
        if not path.exists():
            continue
        with open(path, "rb") as f:
            good = hashlib.file_digest(f, "sha256").hexdigest() == expected
        say(f"{name}: {'as expected' if good else 'not the expected file, deleted'}")
        if not good:
            path.unlink()


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    commands = parser.add_subparsers(required=True)

    def add(name: str, run) -> argparse.ArgumentParser:
        command = commands.add_parser(name)
        command.set_defaults(run=run)
        return command

    command = add("restore", restore)
    command.add_argument("--start-fresh", action="store_true")
    command.add_argument("--at-least", default="", metavar="ID", help="the artifact that must be in the list")
    command = add("plan", plan)
    command.add_argument("--mode", choices=["build", "finish"], default="build")
    command.add_argument("--use-tomorrows-requests", action="store_true")
    command.add_argument("--min-stories", type=int, default=1)
    add("check-edition", check_edition).add_argument("--min-stories", type=int, default=1)
    add("published", published)
    add("plan-alert", plan_alert)
    add("pack", pack)
    add("voice-files", voice_files)
    args = parser.parse_args()
    try:
        args.run(Online(Settings(), datetime.now(timezone.utc)), args)
    except Stop as e:
        print(f"::error::{e}")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
