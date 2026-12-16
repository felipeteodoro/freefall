"""Provider contract shared by every model adapter.

A provider streams plain text. The brain parses complete command lines out of
that text while the model is still writing, so adapters must yield text
deltas as soon as they arrive and never buffer the whole reply.

Adapter conventions (all providers, including the OpenAI ones):

- Module exposes `create(model: str, config) -> Provider`. `config` is an
  `freefall.config.Config`; use `config.api_key(vendor)` and
  `config.base_url(vendor)` instead of reading env vars directly.
- Set `self.timing` (a `StreamTiming`) at the start of every `stream()` call so
  the brain can split transport time from inference time. Optional: the brain
  falls back to first-token time if it is missing.
- Use httpx directly. No vendor SDKs.
- Never log or raise with the API key in the message.
- An adapter that can see the same text twice (a retried turn, a reconnect
  that resends, a tool call delivered again) yields `Delta`s: text with its
  position in the reply and the attempt it belongs to. The brain then runs
  each line once (`brain/stream_guard.py`). Plain `str` deltas are taken as
  they come.
- An adapter whose model acts through function calls and whose text only
  becomes `say` lines (Gemini computer use) has a bool `actions_as_text`,
  set True after a reply that called nothing and wrote its actions out as
  text. The brain holds such an adapter's `say` lines until the reply calls
  a function or ends and never speaks a flagged reply; it tells the model to
  act, and fails the task if the next reply is flagged too (`brain/loop.py`).
  An optional `planner_note` string is added after the brain's system prompt
  when the provider plans a task, never in Guide.
- A reply that stopped before it ended (at `max_tokens`, or for any other
  reason than a normal stop) must not end like a complete one: yield its
  text, then raise `ReplyCutOff`, so its unfinished last line never runs.
  Only the Gemini adapter does so for now; Anthropic (stop_reason
  max_tokens), the OpenAI-compatible ones (finish_reason length) and
  Responses (response.incomplete) are a follow-up.
"""

from __future__ import annotations

import time
from dataclasses import dataclass, field
from typing import AsyncIterator, Protocol, Sequence, runtime_checkable

from ..types import Frame, Message, ToolSpec

__all__ = [
    "Frame",
    "Message",
    "ToolSpec",
    "Provider",
    "StreamTiming",
    "ProviderError",
    "ReplyCutOff",
    "Delta",
]


class Delta(str):
    """A text delta that says where it belongs: `offset` is its position in
    the reply's text for this `attempt`. A provider that starts the reply over
    (a retried turn, a reconnect that resends) counts `attempt` up and starts
    again at offset 0. The text is the str itself."""

    offset: int
    attempt: int

    def __new__(cls, text: str, offset: int, attempt: int = 0) -> Delta:
        d = super().__new__(cls, text)
        d.offset = offset
        d.attempt = attempt
        return d


class ProviderError(RuntimeError):
    """Raised for HTTP or protocol errors. The message is scrubbed of
    configured keys and token shapes (`freefall.redact`) as a backstop;
    adapters should still never put a key in it."""

    def __init__(self, *args: object) -> None:
        from ..redact import redact

        super().__init__(*(redact(a) if isinstance(a, str) else a for a in args))


class ReplyCutOff(ProviderError):
    """The reply stopped before it ended. `reason`: "max_tokens" (the output
    token limit), else the provider's word for the stop (Gemini: SAFETY,
    RECITATION, OTHER...) or "no finish reason" (the stream ended without
    saying the reply was complete). Raised after the reply's last text: the
    lines it finished stand, and its last line may be unfinished. The
    planner loop drops that line, never runs it, and tells the model on its
    next turn. Any other caller sees a ProviderError, as for a failed call.
    Only the Gemini adapter raises it for now (see the conventions above)."""

    def __init__(self, message: str, reason: str = "max_tokens") -> None:
        super().__init__(message)
        self.reason = reason


@dataclass
class StreamTiming:
    """Wall-clock marks (time.monotonic seconds) for one streamed request."""

    request_start: float = field(default_factory=time.monotonic)
    headers_at: float | None = None  # response headers received (transport done)
    first_token_at: float | None = None  # first non-empty text delta
    done_at: float | None = None
    input_tokens: int | None = None
    output_tokens: int | None = None

    def mark_headers(self) -> None:
        if self.headers_at is None:
            self.headers_at = time.monotonic()

    def mark_token(self) -> None:
        if self.first_token_at is None:
            self.first_token_at = time.monotonic()

    def mark_done(self) -> None:
        self.done_at = time.monotonic()


@runtime_checkable
class Provider(Protocol):
    name: str  # "openai:gpt-6.1-terra"
    supports_images: bool
    supports_audio_in: bool

    def stream(
        self,
        messages: list[Message],
        *,
        images: Sequence[Frame] = (),
        tools: Sequence[ToolSpec] = (),
        max_tokens: int = 800,
    ) -> AsyncIterator[str]:
        """Yield text deltas. Implemented as `async def ... yield`."""
        ...
