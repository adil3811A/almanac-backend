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

## What a story says

A story is the publisher's own headline and its own short text, word for word, with a link to the original. The text is the
description the page offers for link previews. If it has none, the first whole sentences of the page are used, up to `max_chars`
(400) in `ranking.toml`. The whole article is never shown, because it belongs to its publisher. Nothing is written by an AI.

The app shows the whole article in its own design. The reader's phone gets it straight from the publisher when the story is opened, so no article passes
through this server or Firebase. For that, the list has only stories with a whole article to read: at least `min_article_paragraphs` (3)
and `min_article_chars` (1000). Pages behind a paywall, and pages that refuse us, are left out and nothing is done to get around that.
If a publisher objects, add its domain to `never_read_domains`.

## The AI only sorts

Google Gemini (`almanac/llm/gemini.py`), with the model named in `.env`, labels the stories, so opinions and tutorials can be left out,
and looks for serious claims that nobody else reports. Without a key nothing is sorted out.

That takes 1 request for every 20 new stories, plus 1 for claims. On 26 December 2026 Google's error message gave the free tier's limit as
20 requests a day and 5 a minute for `gemini-3.6-flash`. When the daily limit is reached, the build stops asking and the log names the limit.

To use another company:

1. Add a file in `almanac/llm/` with a class that has `complete()`, and list it in `PROVIDERS` in `almanac/llm/__init__.py`.
2. Put the model's prices in `ranking.toml`. The build refuses to run without them, because the spending cap depends on them.
3. Fill in the three `ALMANAC_LLM_` lines in `.env`.

## Pictures

`image_url` is the `https` address of the preview picture a story's own page offers, or null. Only the address is saved:
the app loads the picture from the publisher's site. Pages that can't be read have none, and `[images]` in
`ranking.toml` lists picture sites to leave out.

## Tags

`tags` lists the companies and topics a story is about, such as `["OpenAI", "Coding"]`, or is empty. The app's "For you"
tab shows the stories whose tags the reader chose. The rules are in `almanac/tags.py` and cost no Gemini requests:

- A company or topic counts if the headline or the first sentence of the text names it. The rest of the text is ignored,
  because companies are often only mentioned there.
- A company doesn't count right after words like "than", "such as" or "built on". Its own site always counts.
- New models, Research and Benchmarks come from the story's label and topic.

Tags are worked out each time a story is served, so a new rule also applies to old stories. The names must be exactly those in
the app's `Interests.kt`: change both together.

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

## Online

Readers get the stories from Firebase Hosting, at `https://almanac-ai-news.web.app`. This computer makes the edition
and uploads finished files, so it only has to be on once a day. If it isn't, readers keep the previous edition.

```
uv run python -m almanac.publish --dry-run   # only write the files, in hosting/public/ next to the database
uv run python -m almanac.publish             # upload them
```

It needs the Firebase tool (`firebase login`). Everything it uploads is public: the stories and MP3s of the last
7 editions, at the same addresses as in the API. Sample text is never uploaded.

The free plan has 10 GB of storage and 10 GB of downloads a month. Ten stories with audio are about 5 MB, so that is
about 2,000 complete listens a month. Over the limit, Hosting stops until the next month.

## Alerts

`python -m almanac.alert` sends the biggest story of today's edition to phones through Firebase, if it is big enough.
One a day at most, and only from 8 AM to 10 PM. The rules are under `[alerts]` in `ranking.toml`.

It needs a key from the Firebase project `almanac-ai-news`. In the Firebase console open Project settings, Service accounts,
Generate new private key. Save the file outside this folder and put its path in `.env` as `ALMANAC_FIREBASE_KEY_FILE`.
Whoever has this file can send alerts to every reader, so never share or commit it.

```
uv run python -m almanac.alert --test        # one alert now, to test versions of the app only
```

`topic` is `breaking-test` for the first two weeks, so readers get nothing yet.

To send at 08:05 every day, after the build:

```
cp deploy/almanac-alert.* ~/.config/systemd/user/
systemctl --user daemon-reload
systemctl --user enable --now almanac-alert.timer
```

## Once a day

The build runs at 06:05 India time, then the audio is made and both are put online.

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
- **Extra fields:** `sample` and `tags` in the API, `is_sample` and `main_item_id` in the database.
