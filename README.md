# Almanac backend

Builds a ranked daily list of AI news and serves it to the Android app. The full design is in [PLAN.md](PLAN.md).

## Set up

Needs [uv](https://docs.astral.sh/uv/).

```
uv sync
cp .env.example .env
```

## Use

```
uv run python -m almanac.build --top 20      # collect and rank, print the list with scores
uv run python -m almanac.build               # build and save today's edition
uv run uvicorn almanac.api:app --host 0.0.0.0 --port 8000
uv run pytest
```

With `--host 0.0.0.0`, a phone on the same Wi-Fi can load `http://<laptop address>:8000/v1/edition/today`.
Android blocks plain `http` by default, so the debug app needs a network security exception.
The API has no login, so don't put it on the open internet like this.

## Tune the list

Every weight and limit is in `config/ranking.toml`. Edit it and run `--top 20` again.

## The AI writer

Google Gemini writes and sorts the stories (`almanac/llm/gemini.py`), with the model named in `.env`.
Without a key, every story has the source's title, filler text and `"sample": true`.

Google's free tier has a daily request limit for each project and model. On 26 December 2026 Google's error message
gave it as 20 a day for `gemini-3.6-flash`. Writing takes 1 request a story, the fact check 1 for
up to 5 stories, and sorting 1 for every 20 new stories. A rejected story is written and checked again. When a daily limit is reached, the build stops asking and the log names the limit.

`max_stories` in `ranking.toml` is 3 for testing. The goal for version 1 is 10.

To use another company:

1. Add a file in `almanac/llm/` with a class that has `complete()`, and list it in `PROVIDERS` in `almanac/llm/__init__.py`.
2. Put the model's prices in `ranking.toml`. The build refuses to run without them, because the spending cap depends on them.
3. Fill in the three `ALMANAC_LLM_` lines in `.env`.

The next build replaces the samples.

A story whose page can't be read (some news sites don't allow it) keeps its own headline, with an empty `summary`
and `has_full_story: false`. The AI is not asked about it, and the page is tried again on the next build.

## Pictures

`image_url` is the `https` address of the preview picture a story's own page offers, or null. Only the address is saved:
the app loads the picture from the publisher's site. Pages that can't be read have none, and `[images]` in
`ranking.toml` lists picture sites to leave out.

## Audio

[Kokoro](https://github.com/hexgrad/kokoro) reads the stories aloud on this computer, without internet or cost.
Needs `ffmpeg`. Set it up once:

```
uv sync --extra voice
uv run python -m almanac.voice --download    # the voice's files, about 350 MB, in data/voice/
```

Then, after each build:

```
uv run python -m almanac.voice
```

It makes an MP3 for each story of the newest edition that has none yet, in `audio/` next to the database or in
`ALMANAC_AUDIO_DIR`. On Adil's laptop a one-minute story takes about 45 seconds and 1 GB of memory, so 10 stories take
about 10 minutes. The stories can be read as soon as the build is done, and `audio_url` appears when each one can be heard.

- Sample text and bare headlines get no audio.
- A rewritten story gets new audio. Until then its `audio_url` is null.
- `[voice]` in `ranking.toml` has the voice, the speed, and words the voice gets wrong. Restart the API after a change there.
- `uv sync` without `--extra voice` removes the voice again.

## Once a day

The build runs at 06:05 India time, then the audio is made.

The timer files in `deploy/` expect this folder at `~/Devlopment/almanac-backend`.

```
mkdir -p ~/.config/systemd/user
cp deploy/almanac-build.* ~/.config/systemd/user/
systemctl --user daemon-reload
systemctl --user enable --now almanac-build.timer
journalctl --user -u almanac-build           # the log
```

It runs while you are logged in, and catches up on a missed run at the next login.

## The database and its backups

One SQLite file, in WAL mode. Set `ALMANAC_DB_PATH` in `.env` to choose where it lives.
The API and the build both read that setting, so restart the API after changing it.

```
uv run python -m almanac.backup                      # back up now
uv run python -m almanac.backup --restore <file>     # go back to a backup
```

Backups are named by day in `backups/` next to the database, or in `ALMANAC_BACKUP_DIR`. The last 7 are kept.
Each one is checked before older ones are removed. A restore first saves the current database as
`before-restore-...db`; those are never removed automatically.

To run it every day at 02:30:

```
cp deploy/almanac-backup.* ~/.config/systemd/user/
systemctl --user daemon-reload
systemctl --user enable --now almanac-backup.timer
```

Backups on the same disk don't help if the disk itself fails, so copy them somewhere else too.

## Where it differs from the plan

- **Meta is off.** Its robots.txt says automated collection needs written permission. The parser is there; add `"meta_ai"` in `ranking.toml` to turn it on.
- **`raw_items.url` is unique per source,** not overall. Hacker News often links to the same address as an official feed, and the story needs both.
- **Hacker News is filtered here,** not by searching for "AI", which misses posts like "GLM-5.4 Weights Released".
- **Sources that give only a day** count as published when first seen, or at the end of that day if seen later.
- **Extra fields:** `sample` in the API, `is_sample` and `main_item_id` in the database.
