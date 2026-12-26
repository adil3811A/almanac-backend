import hashlib
import json
import sqlite3
from collections.abc import Iterator
from contextlib import asynccontextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Annotated

from fastapi import Depends, FastAPI, Header, HTTPException, Request, Response
from fastapi.responses import FileResponse

from . import db
from .models import Edition, EditionStory, Health, SourceHealth, StoryDetail, from_iso, to_iso
from .settings import Settings, load_config
from .tags import story_tags
from .voice import audio_file


def _audio(row: sqlite3.Row, state) -> Path | None:
    path = audio_file(state.audio_folder, row, state.config.voice)
    return path if path and path.exists() else None


def story_fields(row: sqlite3.Row, state) -> dict:
    """What the app is told about a story. Also used by publish.py."""
    audio = _audio(row, state)
    return dict(
        id=row["id"], title=row["title"], summary=row["summary"], source=row["source_name"],
        url=row["canonical_url"], published_at=row["published_at"], topic=row["topic"],
        has_full_story=row["body"] != "[]", sample=bool(row["is_sample"]),
        image_url=row["image_url"] or None, tags=story_tags(row),
        # The end changes with the text, so an app never keeps the audio of an older version.
        audio_url=f"/audio/{row['id']}.mp3?v={audio.stem.partition('-')[2]}" if audio else None,
    )


def _open_db(request: Request) -> Iterator[sqlite3.Connection]:
    conn = db.connect(request.app.state.db_path)
    try:
        yield conn
    finally:
        conn.close()


Db = Annotated[sqlite3.Connection, Depends(_open_db)]


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or Settings()

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        app.state.db_path = settings.resolve(settings.db_path)
        app.state.config = load_config(settings.resolve(settings.ranking_path))
        app.state.audio_folder = settings.audio_folder()
        db.init(app.state.db_path).close()
        yield

    app = FastAPI(title="Almanac", lifespan=lifespan)

    @app.get("/v1/edition/today", response_model=Edition)
    def edition_today(conn: Db, request: Request, response: Response, if_none_match: Annotated[str | None, Header()] = None):
        # One read transaction, so a build finishing right now can't mix two editions.
        conn.execute("BEGIN")
        # The newest edition is today's, or the latest one if today's isn't built yet.
        edition = conn.execute("SELECT * FROM editions ORDER BY date DESC LIMIT 1").fetchone()
        if not edition:
            raise HTTPException(404, "No edition has been built yet")
        rows = conn.execute(
            """SELECT e.rank, s.* FROM edition_stories e JOIN stories s ON s.id = e.story_id
               WHERE e.date = ? ORDER BY e.rank""", (edition["date"],)).fetchall()
        stories = [EditionStory(rank=row["rank"], **story_fields(row, request.app.state)) for row in rows]

        # built_at is left out: a new build with the same list counts as unchanged.
        content = json.dumps([edition["date"], [s.model_dump() for s in stories]])
        tag = hashlib.sha256(content.encode()).hexdigest()[:20]
        headers = {"ETag": f'W/"{tag}"', "Cache-Control": "no-cache"}
        sent = [t.strip().removeprefix("W/").strip('"') for t in (if_none_match or "").split(",")]
        if tag in sent or "*" in sent:
            return Response(status_code=304, headers=headers)
        response.headers.update(headers)
        return Edition(date=edition["date"], built_at=edition["built_at"], stories=stories)

    @app.get("/v1/stories/{story_id}", response_model=StoryDetail)
    def story(story_id: int, conn: Db, request: Request):
        # Any other status means it was never published.
        row = conn.execute("SELECT * FROM stories WHERE id = ? AND status IN ('written', 'summary_only')", (story_id,)).fetchone()
        if not row:
            raise HTTPException(404, "Story not found")
        return StoryDetail(body=json.loads(row["body"]), **story_fields(row, request.app.state))

    @app.get("/audio/{story_id}.mp3", response_class=FileResponse)
    def audio(story_id: int, conn: Db, request: Request):
        row = conn.execute("SELECT * FROM stories WHERE id = ? AND status IN ('written', 'summary_only')", (story_id,)).fetchone()
        path = _audio(row, request.app.state) if row else None
        if not path:
            raise HTTPException(404, "No audio for this story")
        return FileResponse(path, media_type="audio/mpeg", headers={"Cache-Control": "no-cache"})

    @app.get("/health", response_model=Health)
    def health(conn: Db, request: Request):
        config = request.app.state.config
        now = datetime.now(timezone.utc)
        quiet_since = to_iso(now - timedelta(hours=config.health.source_quiet_after_hours))
        sources = []
        for name in config.sources.enabled:
            ok = conn.execute("SELECT MAX(time) FROM source_runs WHERE source = ? AND ok = 1", (name,)).fetchone()[0]
            last = conn.execute("SELECT ok, error FROM source_runs WHERE source = ? ORDER BY id DESC LIMIT 1",
                                (name,)).fetchone()
            sources.append(SourceHealth(source=name, quiet=ok is None or ok < quiet_since, last_ok=ok,
                                        last_error=last["error"] if last else None))
        built = conn.execute("SELECT MAX(built_at) FROM editions").fetchone()[0]
        quiet = [s.source for s in sources if s.quiet]
        if not built:
            status = "no_build"
        elif now - from_iso(built) > timedelta(hours=config.health.stale_after_hours):
            status = "stale"
        else:
            status = "degraded" if quiet else "ok"
        return Health(status=status, last_good_build=built, quiet_sources=quiet, sources=sources)

    return app


app = create_app()
