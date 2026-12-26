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

Until a company is chosen, every story has the source's title, filler text and `"sample": true`.
To add the real writer:

1. Add a file in `almanac/llm/` with a class that has `complete()`, and list it in `PROVIDERS` in `almanac/llm/__init__.py`.
2. Put the model's prices in `ranking.toml`. The build refuses to run without them, because the spending cap depends on them.
3. Fill in the three `ALMANAC_LLM_` lines in `.env`.

The next build replaces the samples.

## Every 3 hours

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
