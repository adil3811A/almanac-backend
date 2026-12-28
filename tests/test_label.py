import json
from datetime import timedelta

import httpx
import pytest
from conftest import NOW, sample
from test_merge_rank import add

from almanac.build import ranked_stories
from almanac.label import confirm_claims, label_stories, limit_papers, removal_reason
from almanac.llm import LLMError
from almanac.llm.fake import FakeLLM
from almanac.llm.gemini import Gemini
from almanac.merge import merge
from almanac.rank import rank
from almanac.sources import hf_models
from almanac.budget import Budget

CLAIM = {"label": "industry news", "serious_claim": True}


@pytest.fixture
def budget(conn, config):
    return Budget(conn, config.ai, "2026-12-25")


def sort(conn, llm, budget, config, now=NOW):
    """Label and check claims; returns {title: reason it was removed, or None}."""
    merge(conn, config, now)
    label_stories(conn, llm, budget, config, rank(conn, config, now, minimum=0))
    confirm_claims(conn, llm, budget, config, rank(conn, config, now, minimum=0))
    return {s["title"]: removal_reason(conn, s, config) for s in rank(conn, config, now, minimum=0)}


def test_only_news_is_kept_and_labels_are_paid_for_once(conn, budget, config):
    config.labels.batch_size = 2
    for n, title in enumerate(["New model ships today", "Why I dislike agents", "My year with chatbots"]):
        add(conn, "hackernews", f"https://a.com/{n}", title, points=90)
    llm = FakeLLM(labels={"Why I dislike agents": {"label": "opinion"}, "My year with chatbots": {"label": "nonsense"}})
    assert sort(conn, llm, budget, config) == {
        "New model ships today": None, "Why I dislike agents": "opinion", "My year with chatbots": "no label yet"}
    sort(conn, llm, budget, config)
    assert len(llm.sorted) == 4 and llm.sorted[-1] == "My year with chatbots"  # only the unusable one again


def test_serious_claim_needs_a_trusted_source(conn, budget, config):
    add(conn, "hackernews", "https://blog.example.com/x", "Lab hid a breach says blogger", points=90)
    add(conn, "hackernews", "https://www.reuters.com/y", "Regulator fines a chip maker", points=90)
    add(conn, "openai", "https://openai.com/z", "We found and fixed a breach")
    llm = FakeLLM(labels={t: CLAIM for t in (
        "Lab hid a breach says blogger", "Regulator fines a chip maker", "We found and fixed a breach")})
    reasons = sort(conn, llm, budget, config)
    assert reasons.pop("Lab hid a breach says blogger").startswith("held")
    assert set(reasons.values()) == {None}


def test_held_claim_is_released_by_a_later_report(conn, budget, config):
    add(conn, "hackernews", "https://blog.example.com/x", "Lab hid a breach says blogger", points=90)
    add(conn, "openai", "https://openai.com/z", "Unrelated launch from a company")
    llm = FakeLLM(labels={"Lab hid a breach says blogger": CLAIM},
                  matches=[("Lab hid a breach says blogger", "Lab confirms customer data leak")])
    sort(conn, llm, budget, config)
    sort(conn, llm, budget, config)
    assert llm.compared == 1  # nothing new to compare with the second time
    add(conn, "hackernews", "https://apnews.com/y", "Lab confirms customer data leak", points=20)
    reasons = sort(conn, llm, budget, config)
    # The trusted report leads, and the blog post is folded into it.
    assert reasons == {"Lab confirms customer data leak": None, "Unrelated launch from a company": None}
    assert conn.execute("SELECT COUNT(*) FROM story_items").fetchone()[0] == 3


def test_ai_outage_keeps_stories_unlabelled(conn, budget, config):
    class Down:
        def complete(self, *_):
            raise LLMError("down")
    add(conn, "openai", "https://openai.com/z", "Launch from a company")
    assert sort(conn, Down(), budget, config) == {"Launch from a company": "no label yet"}


def test_labelling_respects_the_cap(conn, budget, config):
    config.ai.daily_cap_usd = 0.001
    add(conn, "openai", "https://openai.com/z", "Launch from a company")
    llm = FakeLLM()
    sort(conn, llm, budget, config)
    assert llm.sorted == []


def test_official_posts_last_72_hours_and_others_48(conn, config):
    config.collect.official_window_hours, config.collect.window_hours = 72, 48
    add(conn, "openai", "https://openai.com/1", "Official announcement of something", 70)
    add(conn, "openai", "https://openai.com/2", "Official but too old by now", 73)
    add(conn, "hackernews", "https://a.com/3", "Popular report from elsewhere", 50, points=5000)
    add(conn, "hackernews", "https://claude.com/blog/x", "Company blog found through links", 60, points=100)
    merge(conn, config, NOW)
    assert {s["canonical_url"] for s in rank(conn, config, NOW)} == {"https://openai.com/1", "https://claude.com/blog/x"}


@pytest.mark.parametrize("news, on_list, left_out", [(30, 35, 0), (10, 12, 3)])
def test_at_most_two_papers_in_the_top(conn, config, news, on_list, left_out):
    for n in range(5):
        add(conn, "hf_papers", f"https://huggingface.co/papers/{n}", f"Paper {n}", 1, points=90000)
    for n in range(news):
        add(conn, "hackernews", f"https://a.com/{n}", f"News {n}", 5, points=50)
    merge(conn, config, NOW)
    ranked, extra = limit_papers(conn, rank(conn, config, NOW), config)
    assert (len(ranked), len(extra)) == (on_list, left_out)
    assert sum("papers" in s["canonical_url"] for s in ranked[:20]) == 2


def test_new_models(config):
    data = json.loads(sample("hf_models.json"))
    items = {i.title: i for i in hf_models.parse(data, config.hf_models)}
    assert set(items) == {
        "zai-org releases GLM-5.4, a model for text generation",
        "inclusionAI releases Ling-3.3-flash, a model for image text to text",
        "tencent releases Hy4.1-flash, a model for image text to text",
        "nvidia releases NVIDIA-Nemotron-Labs-Dory2.0-4B, a model for text generation"}
    recent = hf_models.parse(data, config.hf_models, NOW - timedelta(hours=72))
    assert {i.url for i in recent} == {"https://huggingface.co/inclusionAI/Ling-3.3-flash",
                                      "https://huggingface.co/nvidia/NVIDIA-Nemotron-Labs-Dory2.0-4B-GGUF"}


def test_meta_pages_are_never_opened(conn, fetcher, web, config, budget):
    data = json.loads(sample("hackernews.json"))
    data["hits"][0] |= {"url": "https://ai.meta.com/blog/x", "title": "New AI model", "points": 900,
                        "created_at_i": int(NOW.timestamp()) - 3600}
    from almanac.sources import SOURCES
    web.pages[SOURCES["hackernews"].URL] = (json.dumps(data).encode(), "application/json")
    ranked, _ = ranked_stories(conn, fetcher, FakeLLM(), config, NOW, "2026-12-25")
    assert "https://ai.meta.com/blog/x" in {s["canonical_url"] for s in ranked}
    assert not any("meta.com" in call for call in web.calls)


def gemini(*responses):
    answers, seen = list(responses), []

    def handle(request):
        seen.append(request)
        return answers.pop(0)
    return Gemini("secret-key", "m", httpx.MockTransport(handle), waits=(0, 0)), seen


def test_gemini_counts_thinking_and_retries_when_busy():
    good = httpx.Response(200, json={
        "candidates": [{"content": {"parts": [{"text": "hm", "thought": True}, {"text": "{}"}]}}],
        "usageMetadata": {"promptTokenCount": 10, "candidatesTokenCount": 5, "thoughtsTokenCount": 7}})
    llm, seen = gemini(httpx.Response(503), good)
    reply = llm.complete("s", "p", 100)
    assert (reply.text, reply.input_tokens, reply.output_tokens) == ("{}", 10, 12)
    assert len(seen) == 2 and "secret-key" not in str(seen[0].url)


def test_gemini_error_is_clear_and_hides_the_key():
    llm, seen = gemini(httpx.Response(400, json={"error": {"message": "bad model"}}))
    with pytest.raises(LLMError, match="bad model") as e:
        llm.complete("s", "p", 100)
    assert len(seen) == 1 and "secret-key" not in str(e.value)


def test_gemini_waits_as_long_as_google_asks(monkeypatch):
    slept = []
    monkeypatch.setattr("almanac.llm.gemini.time.sleep", slept.append)

    def limit(delay):
        return httpx.Response(429, json={"error": {"message": "quota", "details": [{"retryDelay": delay}]}})
    llm, _ = gemini(limit("34s"), httpx.Response(200, json={}))
    llm.complete("s", "p", 100)
    assert slept == [35]
    llm, seen = gemini(limit("85906s"))  # a daily limit: trying again is pointless
    with pytest.raises(LLMError, match="quota"):
        llm.complete("s", "p", 100)
    assert len(seen) == 1 and slept == [35]


def quota(name, value, delay):
    return httpx.Response(429, json={"error": {"message": "quota", "details": [
        {"violations": [{"quotaId": name, "quotaValue": value}]}, {"retryDelay": delay}]}})


def test_gemini_daily_limit_is_named_and_nothing_more_is_sent():
    llm, seen = gemini(quota("GenerateRequestsPerDayPerProjectPerModel-FreeTier", "20", "3s"))
    for _ in range(2):
        with pytest.raises(LLMError, match="PerDayPerProjectPerModel-FreeTier = 20"):
            llm.complete("s", "p", 100)
    assert len(seen) == 1


def test_gemini_per_minute_limit_is_retried_only_once(monkeypatch):
    monkeypatch.setattr("almanac.llm.gemini.time.sleep", lambda seconds: None)
    llm, seen = gemini(*[quota("GenerateRequestsPerMinute", "5", "3s")] * 3)
    with pytest.raises(LLMError, match="PerMinute = 5"):
        llm.complete("s", "p", 100)
    assert len(seen) == 2
