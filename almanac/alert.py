"""Sends at most one breaking news alert a day, through Firebase: python -m almanac.alert

Runs in the morning after the build. Most days nothing is big enough, and then nothing is sent.
"""
import argparse
import logging
import re
import sqlite3
import sys
from collections.abc import Callable
from datetime import datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

import httpx

from . import db
from .models import to_iso
from .settings import AlertsConfig, Settings, load_config

log = logging.getLogger(__name__)

SCOPE = "https://www.googleapis.com/auth/firebase.messaging"
# Phones that run a test version of the app join this group. Readers never do.
TEST_TOPIC = "breaking-test"

Send = Callable[[dict], None]


class NotSent(Exception):
    """Firebase certainly didn't take the message, so it may be tried again."""


def time_left(now: datetime, alerts: AlertsConfig, zone: ZoneInfo) -> timedelta | None:
    """Until the quiet hours start. None during them."""
    local = now.astimezone(zone)
    if not alerts.from_hour <= local.hour < alerts.until_hour:
        return None
    return local.replace(hour=0, minute=0, second=0, microsecond=0) + timedelta(hours=alerts.until_hour) - local


def pick(conn: sqlite3.Connection, alerts: AlertsConfig, day: str) -> sqlite3.Row | None:
    """The biggest story of today's edition, if it is big enough and nobody has been told about it."""
    labels = ", ".join("?" * len(alerts.labels))
    return conn.execute(
        f"""SELECT s.* FROM edition_stories e JOIN stories s ON s.id = e.story_id
            WHERE e.date = ? AND s.is_sample = 0 AND s.summary != '' AND s.score >= ? AND s.label IN ({labels})
              AND s.id NOT IN (SELECT story_id FROM alerts)
            ORDER BY s.score DESC LIMIT 1""", (day, alerts.min_score, *alerts.labels)).fetchone()


def message(story: sqlite3.Row, topic: str, lasts: timedelta) -> dict:
    first_sentence = re.split(r"(?<=[.!?])\s+(?=[A-Z])", story["summary"], maxsplit=1)[0]
    return {
        "topic": topic,
        "notification": {"title": story["title"], "body": first_sentence},
        "data": {"story": str(story["id"])},
        # A phone that is off gets it later, but never in the night.
        "android": {"priority": "HIGH", "ttl": f"{int(lasts.total_seconds())}s",
                    "notification": {"channel_id": "breaking", "tag": "breaking"}},
    }


def alert(conn: sqlite3.Connection, settings: Settings, alerts: AlertsConfig, now: datetime, send: Send) -> str:
    """Returns what happened, for the log."""
    left = time_left(now, alerts, ZoneInfo(settings.timezone))
    if left is None:
        return "nothing sent: quiet hours"
    day = settings.day(now)
    if conn.execute("SELECT 1 FROM alerts WHERE date = ?", (day,)).fetchone():
        return "nothing sent: today's alert has already gone out"
    story = pick(conn, alerts, day)
    if story is None:
        return "nothing sent: no story is big enough"
    # Written down first. If the answer gets lost, silence is better than a second alert.
    conn.execute("INSERT INTO alerts (date, story_id, sent_at) VALUES (?, ?, ?)", (day, story["id"], to_iso(now)))
    try:
        send(message(story, alerts.topic, left))
    except NotSent:
        conn.execute("DELETE FROM alerts WHERE date = ?", (day,))
        raise
    return f"sent to {alerts.topic}: {story['title']}"


def send_test(conn: sqlite3.Connection, send: Send) -> str:
    """The first real story of the newest edition, to test phones only. It doesn't count as the day's alert."""
    story = conn.execute(
        """SELECT s.* FROM edition_stories e JOIN stories s ON s.id = e.story_id
           WHERE e.date = (SELECT MAX(date) FROM editions) AND s.is_sample = 0 AND s.summary != ''
           ORDER BY e.rank LIMIT 1""").fetchone()
    if story is None:
        return "nothing sent: the newest edition has only sample text"
    send(message(story, TEST_TOPIC, timedelta(minutes=10)))
    return f"test sent to {TEST_TOPIC}: {story['title']}"


def firebase(key_file: Path) -> Send:
    from google.auth.exceptions import GoogleAuthError
    from google.auth.transport.requests import Request
    from google.oauth2 import service_account

    try:
        account = service_account.Credentials.from_service_account_file(str(key_file), scopes=[SCOPE])
    except (OSError, ValueError) as e:
        # Never the message itself: it could quote the file.
        raise NotSent(f"the Firebase key in ALMANAC_FIREBASE_KEY_FILE can't be read ({type(e).__name__})") from None

    def send(content: dict) -> None:
        try:
            account.refresh(Request())
        except GoogleAuthError as e:
            raise NotSent(f"Google didn't accept the Firebase key ({type(e).__name__})") from None
        try:
            answer = httpx.post(f"https://fcm.googleapis.com/v1/projects/{account.project_id}/messages:send",
                                headers={"Authorization": f"Bearer {account.token}"}, json={"message": content}, timeout=30)
        except httpx.ConnectError:
            raise NotSent("Firebase can't be reached") from None
        if answer.is_client_error:
            raise NotSent(f"Firebase refused the alert ({answer.status_code}): {answer.text[:300]}")
        answer.raise_for_status()

    return send


def main() -> int:
    parser = argparse.ArgumentParser(prog="python -m almanac.alert", description="Send today's alert, if there is one.")
    parser.add_argument("--test", action="store_true",
                        help="send the newest edition's first story to test phones now, whatever the rules say")
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s", stream=sys.stderr)
    logging.getLogger("httpx").setLevel(logging.WARNING)

    settings = Settings()
    alerts = load_config(settings.resolve(settings.ranking_path)).alerts
    if not alerts.enabled and not args.test:
        log.info("alerts are switched off in ranking.toml")
        return 0
    if settings.firebase_key_file is None:
        log.error("nothing sent: ALMANAC_FIREBASE_KEY_FILE is not set in .env")
        return 1
    conn = db.init(settings.resolve(settings.db_path))
    try:
        send = firebase(settings.resolve(settings.firebase_key_file))
        log.info(send_test(conn, send) if args.test else alert(conn, settings, alerts, datetime.now(timezone.utc), send))
    except (NotSent, httpx.HTTPError) as e:
        log.error("%s", e)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
