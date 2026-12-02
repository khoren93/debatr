"""Service calls whose model left OpenRouter or whose free model failed (media/llm)."""

from collections.abc import AsyncIterator
from typing import Any

import pytest

from app.services.media import llm
from app.services.openrouter_client import OpenRouterClient, OpenRouterError, StreamChunk

GONE = OpenRouterError("no longer available", status_code=404)
LIMITED = OpenRouterError("rate limited", status_code=429)
ASK = [{"role": "user", "content": "hi"}]


@pytest.fixture
def asked(monkeypatch: pytest.MonkeyPatch) -> list[tuple[str, str | None]]:
    """(model, api key) per request; models by name: gone / limited / empty, others answer."""
    calls: list[tuple[str, str | None]] = []

    def check(model: str, key: str | None) -> None:
        calls.append((model, key))
        if "gone" in model:
            raise GONE
        if "limited" in model:
            raise LIMITED

    async def stream(
        self: OpenRouterClient, model: str, *args: Any, api_key: str | None = None, **kw: Any
    ) -> AsyncIterator[StreamChunk]:
        check(model, api_key)
        yield StreamChunk(delta="" if "empty" in model else "ok", model=model)

    async def whole(
        self: OpenRouterClient, model: str, *args: Any, api_key: str | None = None, **kw: Any
    ) -> dict[str, Any]:
        check(model, api_key)
        return {"model": model, "choices": [{"message": {"content": "ok"}}]}

    monkeypatch.setattr(OpenRouterClient, "stream_chat_completion", stream)
    monkeypatch.setattr(OpenRouterClient, "chat_completion", whole)
    monkeypatch.setattr(llm.settings, "SERVICE_FALLBACK_MODELS", "s/one, s/two")
    return calls


def test_a_gone_model_gives_way_and_both_tries_are_booked(asked, usage_rows) -> None:
    text, _ = llm.complete("a/gone", ASK, purpose="director", api_key="own")
    assert text == "ok" and asked == [("a/gone", "own"), ("s/one", "own")]
    assert [(r.model, r.ok) for r in usage_rows] == [("a/gone", False), ("s/one", True)]


def test_whole_messages_too(asked) -> None:
    assert llm.complete_message("a/gone", ASK, purpose="trending_review")[0] == "ok"
    assert [m for m, _ in asked] == ["a/gone", "s/one"]


def test_the_stand_in_is_another_model(asked) -> None:
    assert llm.fallback_model("director", "s/one", GONE) == "s/two"


@pytest.mark.parametrize("model", ["a/limited:free", "a/empty:free", "a/gone:free"])
def test_any_failure_of_a_free_model_gives_way_on_the_system_key(asked, model: str) -> None:
    text, _ = llm.complete(model, ASK, purpose="moderation", api_key="own")
    assert text == "ok" and asked == [(model, "own"), ("s/one", None)]


def test_passing_failures_of_paid_models_and_other_purposes_stand(asked) -> None:
    with pytest.raises(OpenRouterError):
        llm.complete("a/limited", ASK, purpose="director")
    for purpose in ("factcheck", "highlights"):
        with pytest.raises(OpenRouterError):
            llm.complete_message("a/gone", ASK, purpose=purpose)
    assert len(asked) == 3


def test_no_fallback_configured(asked, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(llm.settings, "SERVICE_FALLBACK_MODELS", "")
    with pytest.raises(OpenRouterError):
        llm.complete("a/gone", ASK, purpose="director")
