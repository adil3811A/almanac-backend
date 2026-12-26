import array
import subprocess

import pytest
from fastapi.testclient import TestClient

from almanac.api import create_app
from almanac.build import save_edition
from almanac.models import to_iso
from almanac.voice import audio_file, make_audio, script, spoken

from conftest import NOW

BEEP = array.array("f", [0.2, -0.2] * 12_000).tobytes()  # one second


def add_story(conn, story_id: int, title="A lab ships a model", summary="It is small.", body='["It runs on a phone."]',
              sample=0) -> int:
    now = to_iso(NOW)
    columns = {c["name"]: c for c in conn.execute("PRAGMA table_info(stories)")}
    row = dict(id=story_id, title=title, summary=summary, body=body, is_sample=sample, status="written", topic="models",
               canonical_url=f"https://a.test/{story_id}", source_name="A", published_at=now)
    for name, column in columns.items():  # whatever else must be there
        if name not in row and column["notnull"] and column["dflt_value"] is None:
            row[name] = now if "TEXT" in column["type"] else 0
    conn.execute("PRAGMA foreign_keys = OFF")
    conn.execute(f"INSERT INTO stories ({', '.join(row)}) VALUES ({', '.join('?' * len(row))})", list(row.values()))
    return story_id


def get(conn, story_id):
    return conn.execute("SELECT * FROM stories WHERE id = ?", (story_id,)).fetchone()


@pytest.mark.parametrize("text, said", [
    ("It raised $1.2 billion.", "It raised 1.2 billion dollars."),
    ("a $500M round", "a 500 million dollars round"),
    ("$0.75 per million tokens", "0.75 dollars per million tokens"),
    ("$1 or $20 a month", "1 dollar or 20 dollars a month"),
    ("costs $1,500.", "costs 1,500 dollars."),
    ("€30 million, ₹5", "30 million euros, 5 rupees"),
    ("$5 bikes", "5 dollars bikes"),
    ("70B parameters and 128K tokens", "70 billion parameters and 128 thousand tokens"),
    ("3.5x faster, ~40% less", "3.5 times faster, about 40% less"),
    ("GPT-5.6, H100, 2026 and 4K", "GPT-5.6, H100, 2026 and 4 thousand"),
    ("see https://x.ai/news.", "see a link."),
    ("Qwen4 and Qwen", "Qwen4 and Kwen"),
])
def test_what_the_voice_is_given(text, said):
    assert spoken(text, {"Qwen": "Kwen"}) == said


def test_every_part_ends_like_a_sentence(conn):
    add_story(conn, 1, title="Is it fast?", body='["He said \\"yes.\\"", " ", "The end"]')
    assert script(get(conn, 1), {}) == 'Is it fast?\nIt is small.\nHe said "yes."\nThe end.'


def test_only_real_new_stories_are_read_and_one_failure_is_not_the_end(conn, config, tmp_path):
    ids = [add_story(conn, 1), add_story(conn, 2, sample=1), add_story(conn, 3, summary="", body="[]"),
           add_story(conn, 4, title="Broken"), add_story(conn, 5)]
    save_edition(conn, "2026-12-25", ids, NOW)
    loads = []

    def speak(text):
        if "Broken" in text:
            raise ValueError("no")
        return BEEP

    def load():
        loads.append(1)
        return speak

    assert make_audio(conn, tmp_path / "audio", config.voice, load) == (2, 1)
    assert sorted(p.name.split("-")[0] for p in (tmp_path / "audio").iterdir()) == ["1", "5"]
    assert make_audio(conn, tmp_path / "audio", config.voice, load) == (0, 1)  # only the broken one is tried again
    conn.execute("UPDATE stories SET title = 'Fixed' WHERE id = 4")
    assert make_audio(conn, tmp_path / "audio", config.voice, load) == (1, 0)
    assert make_audio(conn, tmp_path / "audio", config.voice, lambda: pytest.fail("nothing to do, nothing to load")) == (0, 0)


def test_a_real_mp3_and_old_ones_go(conn, config, tmp_path):
    config.voice.editions_kept = 1
    save_edition(conn, "2026-12-24", [add_story(conn, 1)], NOW)
    make_audio(conn, tmp_path / "audio", config.voice, lambda: lambda text: BEEP)
    old = audio_file(tmp_path / "audio", get(conn, 1), config.voice)
    kind = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "stream=codec_name,sample_rate,channels", "-of", "csv=p=0",
                           str(old)], capture_output=True, text=True).stdout.strip()
    assert kind == "mp3,24000,1"
    save_edition(conn, "2026-12-25", [add_story(conn, 2)], NOW)
    make_audio(conn, tmp_path / "audio", config.voice, lambda: lambda text: BEEP)
    assert not old.exists() and len(list((tmp_path / "audio").iterdir())) == 1


def test_the_api_offers_audio_only_while_it_fits_the_text(conn, config, settings):
    save_edition(conn, "2026-12-25", [add_story(conn, 1), add_story(conn, 2, sample=1)], NOW)
    with TestClient(create_app(settings)) as api:
        before = api.get("/v1/edition/today")
        assert [s["audio_url"] for s in before.json()["stories"]] == [None, None]
        assert api.get("/audio/1.mp3").status_code == 404

        make_audio(conn, settings.audio_folder(), config.voice, lambda: lambda text: BEEP)
        # The app is told, though the text is the same.
        after = api.get("/v1/edition/today", headers={"If-None-Match": before.headers["etag"]})
        assert after.status_code == 200
        url = after.json()["stories"][0]["audio_url"]
        assert url.startswith("/audio/1.mp3?v=") and after.json()["stories"][1]["audio_url"] is None
        assert api.get("/v1/stories/1").json()["audio_url"] == url
        sent = api.get(url)
        assert sent.headers["content-type"] == "audio/mpeg" and len(sent.content) > 1000
        part = api.get(url, headers={"Range": "bytes=100-199"})  # players skip ahead like this
        assert part.status_code == 206 and part.content == sent.content[100:200]

        conn.execute("UPDATE stories SET summary = 'Rewritten.' WHERE id = 1")
        assert api.get("/v1/stories/1").json()["audio_url"] is None
        assert api.get(url).status_code == 404
        assert api.get("/audio/99.mp3").status_code == 404
