from datetime import timedelta

import pytest
from conftest import NOW

from almanac.budget import Budget, SpendingCapReached
from almanac.build import run
from almanac.llm import LLMError, make_llm
from almanac.llm.fake import FakeLLM
from almanac.settings import Settings


@pytest.fixture
def budget(conn, config):
    config.ai.input_usd_per_million, config.ai.output_usd_per_million = 1.0, 5.0
    return Budget(conn, config.ai, "2026-12-25")


def test_cap_is_never_passed(budget):
    budget.config.daily_cap_usd = 0.06
    calls = 0
    with pytest.raises(SpendingCapReached):
        while True:
            budget.require_room("x" * 2000, 2000)
            budget.record(1000, 2000)
            calls += 1
    assert calls and budget.spent() == pytest.approx(calls * 0.011) and budget.spent() <= 0.06


def test_price_rise_is_used_from_its_day(conn, config):
    cost = [Budget(conn, config.ai, day)._cost(1_000_000, 1_000_000) for day in ("2026-12-31", "2027-01-01")]
    assert cost == [4.5, 9.0]


def test_the_ai_needs_prices(conn, fetcher, settings, config):
    config.ai.input_usd_per_million = 0
    with pytest.raises(ValueError, match="prices"):
        run(conn, fetcher, FakeLLM(), settings, config, NOW)


def test_the_cap_stops_the_sorting(conn, fetcher, settings, config):
    config.ai.daily_cap_usd = 0
    llm = FakeLLM()
    assert run(conn, fetcher, llm, settings, config, NOW) == 0  # what isn't sorted isn't shown
    assert llm.sorted == []


def test_ai_outage_leaves_stories_for_next_time(conn, fetcher, settings, config):
    class Down(FakeLLM):
        def complete(self, *args):
            raise LLMError("down")
    assert run(conn, fetcher, Down(), settings, config, NOW) == 0
    assert conn.execute("SELECT COUNT(*) FROM editions").fetchone()[0] == 0
    assert run(conn, fetcher, FakeLLM(), settings, config, NOW) > 5


def test_nothing_is_sorted_twice(conn, fetcher, settings, config):
    llm = FakeLLM()
    run(conn, fetcher, llm, settings, config, NOW)
    asked = len(llm.sorted)
    run(conn, fetcher, llm, settings, config, NOW + timedelta(minutes=10))
    assert asked == len(llm.sorted) > 5


def test_everything_down_keeps_the_last_edition(conn, fetcher, web, settings, config):
    run(conn, fetcher, None, settings, config, NOW)
    web.broken = {"openai.com", "www.anthropic.com", "blog.google", "deepmind.google", "huggingface.co",
                  "hn.algolia.com", "research.google", "mistral.ai", "github.blog", "aws.amazon.com"}
    fetcher._robots.clear()
    assert run(conn, fetcher, None, settings, config, NOW + timedelta(hours=3)) == 0
    [edition] = conn.execute("SELECT * FROM editions").fetchall()
    assert edition["built_at"] == "2026-12-25T14:00:00Z"


def test_edition_day_follows_india(settings):
    assert settings.day(NOW.replace(hour=18, minute=29)) == "2026-12-25"
    assert settings.day(NOW.replace(hour=18, minute=31)) == "2026-12-26"


def test_no_key_means_no_ai_and_unknown_company_is_an_error():
    assert make_llm(Settings(_env_file=None, llm_provider="someone", llm_api_key="")) is None
    with pytest.raises(ValueError, match="someone") as e:
        make_llm(Settings(_env_file=None, llm_provider="someone", llm_api_key="secret-key"))
    assert "secret-key" not in str(e.value)


def test_max_stories_limits_the_edition_and_keeps_the_ranking(conn, fetcher, settings, config):
    config.rank.max_stories = 3
    assert run(conn, fetcher, FakeLLM(), settings, config, NOW) == 3
    scores = [r["score"] for r in conn.execute(
        "SELECT s.score FROM edition_stories e JOIN stories s ON s.id = e.story_id ORDER BY e.rank")]
    assert scores == sorted(scores, reverse=True)
