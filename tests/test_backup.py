import fcntl
import sqlite3
from pathlib import Path

import pytest
from conftest import NOW
from fastapi.testclient import TestClient

from almanac import db
from almanac.api import create_app
from almanac.backup import BackupError, backup, restore
from almanac.build import run
from almanac.settings import ROOT, Settings


@pytest.fixture
def folder(tmp_path):
    return tmp_path / "backups"


def dump(path: Path) -> list[str]:
    conn = sqlite3.connect(path)
    try:
        return list(conn.iterdump())
    finally:
        conn.close()


def names(folder: Path) -> list[str]:
    return sorted(p.name for p in folder.iterdir())


def test_database_uses_wal(conn):
    assert conn.execute("PRAGMA journal_mode").fetchone()[0] == "wal"


def test_env_file_sets_the_locations(tmp_path):
    env = tmp_path / ".env"
    env.write_text("ALMANAC_DB_PATH=/disk/almanac.db\n")
    s = Settings(_env_file=env)
    assert (s.resolve(s.db_path), s.backup_folder()) == (Path("/disk/almanac.db"), Path("/disk/backups"))
    env.write_text("ALMANAC_DB_PATH=~/almanac.db\nALMANAC_BACKUP_DIR=/other\n")
    s = Settings(_env_file=env)
    assert (s.resolve(s.db_path), s.backup_folder()) == (Path.home() / "almanac.db", Path("/other"))
    assert Settings(_env_file=None).backup_folder() == ROOT / "data/backups"


def test_restored_backup_serves_the_same_edition(conn, fetcher, settings, config, folder):
    run(conn, fetcher, None, settings, config, NOW)
    path = settings.db_path
    # The newest changes are still only in the WAL file, which a plain copy would miss.
    assert path.with_name(path.name + "-wal").stat().st_size > 0
    with TestClient(create_app(settings)) as client:
        before, content = client.get("/v1/edition/today").json(), dump(path)
        saved = backup(path, folder, "2026-12-25", 7)
        assert dump(saved) == content and names(folder) == ["almanac-2026-12-25.db"]

        conn.execute("DELETE FROM edition_stories")
        conn.execute("UPDATE stories SET title = 'Broken'")
        kept = restore(path, saved, folder, NOW)
        # The API was running the whole time.
        assert client.get("/v1/edition/today").json() == before
    assert dump(path) == content
    assert conn.execute("PRAGMA journal_mode").fetchone()[0] == "wal"
    assert "Broken" in "".join(dump(kept))


def test_restore_onto_an_empty_disk(conn, settings, folder, tmp_path):
    saved = backup(settings.db_path, folder, "2026-12-25", 7)
    new = tmp_path / "new-disk/almanac.db"
    assert restore(new, saved, folder, NOW) is None
    assert dump(new) == dump(settings.db_path)


def test_backup_during_an_unfinished_write_has_only_saved_data(conn, settings, folder):
    conn.execute("INSERT INTO editions VALUES ('2026-12-24', 'x')")
    with db.transaction(conn):
        conn.execute("INSERT INTO editions VALUES ('2026-12-25', 'x')")
        saved = backup(settings.db_path, folder, "2026-12-25", 7)
    copy = sqlite3.connect(saved)
    assert copy.execute("SELECT date FROM editions").fetchall() == [("2026-12-24",)]
    copy.close()


def test_last_seven_are_kept_and_other_files_left_alone(conn, settings, folder):
    folder.mkdir()
    (folder / "before-restore-20261201-000000.db").touch()
    for day in range(10, 20):
        backup(settings.db_path, folder, f"2026-12-{day}", 7)
    backup(settings.db_path, folder, "2026-12-19", 7)  # the same day again
    assert names(folder) == [f"almanac-2026-12-{d}.db" for d in range(13, 20)] + ["before-restore-20261201-000000.db"]


def test_failed_backup_removes_nothing(conn, settings, folder, tmp_path):
    for day in range(10, 17):
        backup(settings.db_path, folder, f"2026-12-{day}", 7)
    before = names(folder)
    with pytest.raises(BackupError, match="no database"):
        backup(tmp_path / "wrong.db", folder, "2026-12-17", 7)
    assert names(folder) == before and not (tmp_path / "wrong.db").exists()


def test_damaged_backup_is_refused(conn, settings, folder, tmp_path):
    conn.execute("INSERT INTO editions VALUES ('2026-12-24', 'x')")
    before = dump(settings.db_path)
    bad = tmp_path / "bad.db"
    bad.write_bytes(b"not a database" * 500)
    with pytest.raises(BackupError, match="damaged"):
        restore(settings.db_path, bad, folder, NOW)
    assert dump(settings.db_path) == before


def test_restore_waits_for_a_build(conn, settings, folder):
    saved = backup(settings.db_path, folder, "2026-12-25", 7)
    with open(settings.db_path.with_suffix(".lock"), "w") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        with pytest.raises(BackupError, match="build is running"):
            restore(settings.db_path, saved, folder, NOW)
