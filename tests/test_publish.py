import json

import pytest
from fastapi.testclient import TestClient
from test_voice import BEEP, add_story

from almanac.api import create_app
from almanac.build import save_edition
from almanac.publish import NothingToPublish, write_site
from almanac.voice import make_audio
from conftest import NOW


def read(folder, address):
    return json.loads((folder / "public" / address.lstrip("/")).read_text())


def test_the_same_answers_as_the_api_without_samples(conn, config, settings, tmp_path):
    save_edition(conn, "2026-12-24", [add_story(conn, 9)], NOW)
    save_edition(conn, "2026-12-25", [add_story(conn, 1, sample=1), add_story(conn, 2, title="Claude on Android"), add_story(conn, 3, body="[]")], NOW)
    make_audio(conn, settings.audio_folder(), config.voice, lambda: lambda text: BEEP)
    site = tmp_path / "hosting"
    (site / "public").mkdir(parents=True)
    (site / "public" / "left over").write_text("old")
    assert write_site(conn, settings.audio_folder(), config, site) == ("2026-12-25", 2, 2)

    def plain(story):
        return {k: v for k, v in story.items() if k not in ("rank", "audio_url", "summary")}

    today = read(site, "/v1/edition/today")
    with TestClient(create_app(settings)) as api:
        served = api.get("/v1/edition/today").json()
        assert [plain(s) for s in today["stories"]] == [plain(s) for s in served["stories"] if not s["sample"]]
        for story_id in (2, 3, 9):
            assert plain(read(site, f"/v1/stories/{story_id}")) == plain(api.get(f"/v1/stories/{story_id}").json())
    # Older versions of the app read the text under this name.
    assert all(s["summary"] == s["text"] for s in [*today["stories"], read(site, "/v1/stories/9")])
    assert [(s["id"], s["rank"]) for s in today["stories"]] == [(2, 1), (3, 2)]
    assert [s["tags"] for s in today["stories"]] == [["Anthropic", "On your phone"], []]
    assert read(site, "/v1/stories/2")["tags"] == ["Anthropic", "On your phone"]
    for story in today["stories"]:
        assert (site / "public" / story["audio_url"].lstrip("/")).stat().st_size > 1000

    # Nothing else goes public.
    files = sorted(str(p.relative_to(site / "public")) for p in (site / "public").rglob("*") if p.is_file())
    assert [f for f in files if not f.startswith("audio/")] == ["v1/edition/today", "v1/stories/2", "v1/stories/3", "v1/stories/9"]
    assert len(files) == 6 and all(f.endswith(".mp3") for f in files if f.startswith("audio/"))


def test_sample_text_never_replaces_a_real_edition(conn, config, settings, tmp_path):
    with pytest.raises(NothingToPublish):
        write_site(conn, settings.audio_folder(), config, tmp_path / "hosting")
    save_edition(conn, "2026-12-24", [add_story(conn, 1)], NOW)
    write_site(conn, settings.audio_folder(), config, tmp_path / "hosting")
    save_edition(conn, "2026-12-25", [add_story(conn, 2, sample=1)], NOW)
    with pytest.raises(NothingToPublish):
        write_site(conn, settings.audio_folder(), config, tmp_path / "hosting")
    assert read(tmp_path / "hosting", "/v1/edition/today")["date"] == "2026-12-24"
