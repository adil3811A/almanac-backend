from datetime import datetime, timedelta, timezone

import httpx
import pytest
from test_voice import add_story

from almanac.alert import NotSent, alert, firebase, send_test
from almanac.build import save_edition

MORNING = datetime(2026, 12, 25, 3, 0, tzinfo=timezone.utc)  # 8:30 in India
DAY = "2026-12-25"


@pytest.fixture
def sent():
    return []


@pytest.fixture
def stories(conn):
    """1 is big, 2 is bigger, 3 is only an opinion, 4 is sample text, 5 is small."""
    for i, (score, label) in enumerate([(6, "release"), (7, "release"), (9, "opinion"), (9, "release"), (2, "release")], 1):
        add_story(conn, i, title=f"Story {i}", summary="It runs on GPT-5.6 now. It is free.", sample=int(i == 4))
        conn.execute("UPDATE stories SET score = ?, label = ? WHERE id = ?", (score, label, i))
    save_edition(conn, DAY, [1, 2, 3, 4, 5], MORNING)


def test_the_biggest_story_goes_out_once(conn, settings, config, stories, sent):
    assert "sent to breaking-test" in alert(conn, settings, config.alerts, MORNING, sent.append)
    [message] = sent
    assert message["notification"] == {"title": "Story 2", "body": "It runs on GPT-5.6 now."}
    assert message["data"] == {"story": "2"} and message["topic"] == "breaking-test"
    assert message["android"]["ttl"] == f"{int(13.5 * 3600)}s"  # gone by 10 PM
    assert "already" in alert(conn, settings, config.alerts, MORNING + timedelta(hours=5), sent.append)
    # The next day, the same edition's biggest story is old news.
    save_edition(conn, "2026-12-26", [2, 1], MORNING)
    alert(conn, settings, config.alerts, MORNING + timedelta(days=1), sent.append)
    assert [m["data"]["story"] for m in sent] == ["2", "1"]


@pytest.mark.parametrize("hour_in_india, allowed", [(0, False), (7, False), (8, True), (21, True), (22, False)])
def test_never_at_night(conn, settings, config, stories, sent, hour_in_india, allowed):
    now = datetime(2026, 12, 25, hour_in_india, 59, tzinfo=timezone(timedelta(hours=5, minutes=30)))
    alert(conn, settings, config.alerts, now, sent.append)
    assert bool(sent) is allowed


def test_a_quiet_day_and_an_old_edition_send_nothing(conn, settings, config, stories, sent):
    assert "big enough" in alert(conn, settings, config.alerts, MORNING + timedelta(days=1), sent.append)
    config.alerts.min_score = 8
    assert "big enough" in alert(conn, settings, config.alerts, MORNING, sent.append)
    assert not sent


def test_only_a_sure_failure_is_tried_again(conn, settings, config, stories, sent):
    def fails(error):
        def send(_):
            raise error
        return send

    with pytest.raises(NotSent):
        alert(conn, settings, config.alerts, MORNING, fails(NotSent("refused")))
    with pytest.raises(httpx.ReadTimeout):
        alert(conn, settings, config.alerts, MORNING, fails(httpx.ReadTimeout("no answer")))
    assert "already" in alert(conn, settings, config.alerts, MORNING, sent.append)


def test_a_test_goes_only_to_test_phones_and_is_not_counted(conn, settings, config, stories, sent):
    config.alerts.topic = "breaking"
    assert "Story 1" in send_test(conn, sent.append)
    assert sent[0]["topic"] == "breaking-test"
    assert "sent to breaking:" in alert(conn, settings, config.alerts, MORNING, sent.append)


def test_a_bad_key_file_is_never_quoted(tmp_path):
    key = tmp_path / "key.json"
    key.write_text('{"private_key": "SECRET"}')
    for path in (key, tmp_path / "missing.json"):
        with pytest.raises(NotSent) as error:
            firebase(path)
        assert "SECRET" not in str(error.value)
