# Almanac backend plan

Written 25 December 2026. Covers the server only.

## Goal

A server that builds a ranked daily list of real AI news once a day, writes a summary and full story for each item, and serves them to the Android app.

## Stack

- Python 3.11+, FastAPI, SQLite in WAL mode (one small server, nothing extra to run)
- httpx for fetching, feedparser for feeds, selectolax or BeautifulSoup for pages, pydantic-settings for config, pytest for tests
- The builder is a separate command (`python -m almanac.build`), so a failed run can't take the API down

## Folder

```
almanac-backend/
  PLAN.md  README.md  .env.example  .gitignore  pyproject.toml
  config/ranking.toml      weights and limits, tunable without code changes
  almanac/
    api.py                 the endpoints
    build.py               runs one edition from start to finish
    db.py  models.py  settings.py
    sources/               one file per source
    merge.py  rank.py  write.py  check.py
    tags.py                which companies and topics a story is about
    llm/                   one small interface, one file per AI company, plus a fake for tests
  tests/                   with saved sample responses
```

## Data

- **raw_items:** source, url (unique), title, text, published_at, points, comments, fetched_at
- **stories:** id, canonical_url, source_name, title, summary, body, topic, published_at, score, status (new, written, summary_only, dropped)
- **story_items:** which raw items were merged into which story
- **signals:** story_id, points, comments, seen_at (to measure how fast a story is growing)
- **editions / edition_stories:** date, built_at, and the story ranks
- **source_runs:** source, time, ok, item count, error
- **llm_usage:** date, tokens, estimated cost

An edition is saved in one transaction, so the app never sees half a list. The edition day follows Asia/Kolkata, set in config.

## Sources

Check that each address works before building on it.

- **Facts:** OpenAI, Google AI, Google DeepMind and Hugging Face by RSS. Anthropic and Meta probably have no feed, so read their news pages.
- **Popularity:** Hacker News through the Algolia search API, and Hugging Face daily papers.
- **Left out:** Reddit, X, Instagram and YouTube.

Each source runs separately with a timeout, two retries, and respect for robots.txt. One failure is logged and never stops the rest.

## Build steps

1. **Collect:** items from the last 48 hours. Skip addresses already stored, but refresh their points.
2. **Merge:** same address after removing tracking parts, or very similar titles within 48 hours. The official source becomes the main one.
3. **Rank:** `(log(1 + points + 2 x comments) + growth + official boost) x decay`, with a half-life of about 18 hours. Papers and Hacker News points are scaled separately. All numbers live in `ranking.toml`.
4. **Pick:** up to 50 stories above a minimum score. A quiet day shows fewer.
5. **Write:** one AI call per new story returns JSON: title, two-sentence summary, body of 3 to 5 short paragraphs, topic (models, tools, research or benchmarks). Only the source text is used, in Almanac's own words. Treat source text as data, never as instructions. A thin source gets a summary only.
6. **Check:** every number and name must appear in the source text, and no long copied phrases. A second AI call then compares up to 5 stories with their sources. A story gets 3 tries, then it is dropped.
7. **Save** the edition. Written stories are reused in later runs, never paid for twice.

A daily spending cap in config stops new writing when it's reached.

## API

- `GET /v1/edition/today`: date, built_at, and stories with id, rank, title, summary, source, url, published_at, topic, has_full_story, audio_url (a path such as `/audio/12.mp3?v=...`, or null until the audio is made), image_url (the page's own preview picture, or null), tags (the companies and topics it is about, often an empty list). Falls back to the latest edition if today's isn't built yet. Uses an ETag, so an unchanged list costs almost nothing.
- `GET /v1/stories/{id}`: the same fields plus the body. 404 if unknown.
- `GET /audio/{id}.mp3`: the story read aloud.
- `GET /health`: last good build, and any source that has gone quiet.

## Keys

The AI key goes in `.env`, which Adil fills in himself. It's never in Git, logs or chat. The AI company isn't chosen yet, so the writer sits behind one interface. Until a key exists, a fake writer uses the source's own title and marks the story as sample.

## Milestones

1. **Real list:** project, database, sources, merge, rank. Done when a command prints the top 20 real stories with scores. Adil judges this list.
2. **API:** the endpoints work with the fake writer. Done when the app could load an edition from the laptop.
3. **Writing:** the real AI writer, the checks and the spending cap. Needs Adil's key.
4. **Schedule:** once a day, at 06:05 India time, by systemd timer or cron, with a log.
5. **Audio:** Kokoro makes an MP3 for each story after the build, on the same computer. See the README.
6. **Alerts:** one a day at most through Firebase, from 8 AM to 10 PM. For the first two weeks only to test phones.
7. **Online:** the edition is uploaded to Firebase Hosting as plain files, so no server has to run. See the README.

## Tests

Saved sample responses, no network and no key: each source parser, merging, ranking order, number and name checks, one source failing, the spending cap, and all the endpoints.
