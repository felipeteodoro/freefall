"""Gemini can report a token cutoff with the last part or on its own.

A cut-off reply never ends like a complete one: after its last text the
stream raises ReplyCutOff (a ProviderError), so EOF never completes an
unfinished last line. The planner loop keeps the lines the reply finished
and drops the unfinished one (test_reply_cut_off); any other caller sees a
ProviderError, as before.
"""

import asyncio
import json

import httpx
import pytest

from freefall.providers import _http
from freefall.providers.base import Message, ProviderError, ReplyCutOff
from freefall.providers.gemini import GeminiProvider


class SplitStream(httpx.AsyncByteStream):
    def __init__(self, *events):
        self.events = events

    async def __aiter__(self):
        for event in self.events:
            data = f"data: {json.dumps(event, ensure_ascii=False)}\r\n\r\n".encode()
            for i in range(len(data)):  # split even inside UTF-8 and CRLF
                yield data[i : i + 1]


@pytest.mark.parametrize("with_text", [False, True], ids=["marker", "last-part"])
@pytest.mark.parametrize("fallback", [False, True], ids=["direct", "after-400"])
def test_gemini_token_limit_is_not_a_completed_reply(monkeypatch, with_text, fallback):
    prefix = {"candidates": [{"content": {"parts": [{"text": "café "}]}}]}
    last = {"finishReason": "MAX_TOKENS"}
    if with_text:
        last["content"] = {"parts": [{"text": "partial"}]}
    usage = {"promptTokenCount": 12, "candidatesTokenCount": 32}
    cutoff = {"candidates": [last], "usageMetadata": usage}
    complete = {"candidates": [{"finishReason": "STOP", "content": {"parts": [{"text": "ready"}]}}]}
    requests = []
    attempts = 2 if fallback else 1

    def respond(request):
        requests.append(request)
        if fallback and len(requests) == 1:
            return httpx.Response(400)
        stream = SplitStream(prefix, cutoff) if len(requests) == attempts else SplitStream(complete)
        return httpx.Response(200, stream=stream, headers={"content-type": "text/event-stream"})

    async def run():
        provider = GeminiProvider("gemini-3.1-flash-lite", "test", "https://example.invalid")
        messages = [Message("user", "test")]
        async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as client:
            monkeypatch.setattr(_http, "client", lambda _: client)
            stream = provider.stream(messages, max_tokens=32)
            assert await anext(stream) == "café "
            if with_text:
                # The cutoff's own text is part of the reply; only the
                # reader knows whether it ends a line.
                assert await anext(stream) == "partial"
            with pytest.raises(ReplyCutOff, match="MAX_TOKENS") as cut:
                await anext(stream)
            # Callers that only know ProviderError still see a failed call.
            assert isinstance(cut.value, ProviderError)
            assert provider.timing.done_at is None
            assert (provider.timing.input_tokens, provider.timing.output_tokens) == (12, 32)
            assert len(requests) == attempts
            assert [part async for part in provider.stream(messages, max_tokens=32)] == ["ready"]
            assert len(requests) == attempts + 1
            assert provider.timing.done_at is not None
            # A failed fallback must not disable thinking on the next request.
            assert requests[-1].content == requests[0].content

    asyncio.run(run())


@pytest.mark.parametrize(
    "finish, reason",
    [("SAFETY", "SAFETY"), ("RECITATION", "RECITATION"), ("OTHER", "OTHER"), ("x-y<z", "unknown"), (None, None)],
)
def test_only_stop_ends_a_gemini_reply(monkeypatch, finish, reason):
    """Any other finish reason, or a stream that ends without one, is a reply
    that stopped early: its text, then ReplyCutOff with the reason."""
    last = {"content": {"parts": [{"text": "press cmd"}]}}
    if finish:
        last["finishReason"] = finish
    events = [{"candidates": [{"content": {"parts": [{"text": "click 1 2\n"}]}}]}, {"candidates": [last]}]

    def respond(request):
        return httpx.Response(200, stream=SplitStream(*events), headers={"content-type": "text/event-stream"})

    async def run():
        provider = GeminiProvider("gemini-3.8-flash", "test", "https://example.invalid")
        async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as client:
            monkeypatch.setattr(_http, "client", lambda _: client)
            stream = provider.stream([Message("user", "test")], max_tokens=32)
            assert [await anext(stream), await anext(stream)] == ["click 1 2\n", "press cmd"]
            with pytest.raises(ReplyCutOff) as cut:
                await anext(stream)
            assert cut.value.reason == (reason or "no finish reason")
            assert provider.timing.done_at is None

    asyncio.run(run())
