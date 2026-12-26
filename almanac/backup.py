"""Daily copy of the database: python -m almanac.backup

Uses SQLite's own backup command, so it is safe while the API and a build are running.
A plain file copy is not: in WAL mode the newest changes sit in a second file.

To go back to a backup: python -m almanac.backup --restore <file>
"""
import argparse
import fcntl
import logging
import re
import sqlite3
import sys
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path

from . import db
from .settings import Settings

log = logging.getLogger(__name__)

_NAME = re.compile(r"almanac-\d{4}-\d\d-\d\d\.db")


class BackupError(Exception):
    pass


def _open_existing(path: Path) -> sqlite3.Connection:
    """connect() alone would quietly create an empty database when the path is wrong."""
    if not path.is_file():
        raise BackupError(f"no database at {path}")
    return sqlite3.connect(path, timeout=15)


def _check(path: Path) -> None:
    try:
        with closing(_open_existing(path)) as conn:
            result = conn.execute("PRAGMA integrity_check").fetchone()[0]
            conn.execute("SELECT COUNT(*) FROM stories").fetchone()
    except sqlite3.DatabaseError as e:
        raise BackupError(f"{path} is damaged or not an Almanac database: {e}") from e
    if result != "ok":
        raise BackupError(f"{path} is damaged: {result}")


def _copy(source: Path, target: Path) -> None:
    """Copy, check, and only then give it its name, so a half-made backup never looks like a good one."""
    unfinished = target.with_name(target.name + ".part")
    unfinished.unlink(missing_ok=True)
    try:
        with closing(_open_existing(source)) as live, closing(sqlite3.connect(unfinished)) as copy:
            live.backup(copy)
            copy.execute("PRAGMA journal_mode = DELETE")  # one file, complete on its own
        _check(unfinished)
        unfinished.replace(target)
    finally:
        unfinished.unlink(missing_ok=True)


def backup(database: Path, folder: Path, day: str, keep: int) -> Path:
    """A second run on the same day replaces that day's backup. Old ones go only after the new one is checked."""
    folder.mkdir(parents=True, exist_ok=True)
    target = folder / f"almanac-{day}.db"
    _copy(database, target)
    ours = sorted(p for p in folder.iterdir() if _NAME.fullmatch(p.name))
    for old in ours[:-keep]:
        old.unlink()
        log.info("removed old backup %s", old.name)
    return target


def restore(database: Path, source: Path, folder: Path, now: datetime) -> Path | None:
    """Put a backup in place of the database. Returns a copy of what was there before, if anything was."""
    _check(source)
    database.parent.mkdir(parents=True, exist_ok=True)
    with open(database.with_suffix(".lock"), "w") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise BackupError("a build is running, try again when it has finished") from None
        before = None
        if database.is_file():
            folder.mkdir(parents=True, exist_ok=True)
            before = folder / f"before-restore-{now:%Y%m%d-%H%M%S}.db"
            _copy(database, before)
        with closing(_open_existing(source)) as saved, closing(sqlite3.connect(database, timeout=15)) as live:
            saved.backup(live)
        db.init(database).close()  # WAL again, and any columns added since the backup
        _check(database)
    return before


def main() -> int:
    parser = argparse.ArgumentParser(prog="python -m almanac.backup", description="Back up the database.")
    parser.add_argument("--restore", type=Path, metavar="FILE", help="replace the database with this backup")
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s", stream=sys.stderr)

    settings = Settings()
    database, folder = settings.resolve(settings.db_path), settings.backup_folder()
    now = datetime.now(timezone.utc)
    try:
        if args.restore:
            before = restore(database, args.restore, folder, now)
            log.info("restored %s to %s; the database from before is in %s", args.restore, database, before)
        else:
            target = backup(database, folder, settings.day(now), settings.backups_kept)
            log.info("backup saved and checked: %s (%.1f MB)", target, target.stat().st_size / 1e6)
    except (BackupError, sqlite3.Error, OSError) as e:
        log.error("failed: %s", e)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
