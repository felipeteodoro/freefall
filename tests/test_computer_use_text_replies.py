"""A Gemini computer-use model that writes its actions as text (Freefall
command lines, or "I will click ...") and calls none of its functions runs
nothing. Such a turn used to end the task as if the model had asked the user,
which the app shows as finished. Now the model is told once to act through
its functions, and a second such reply ends the task with an error. A real
question or a final answer in text ends the run as before.

Offline: every model reply comes from an httpx MockTransport.
"""

from __future__ import annotations

import asyncio
import json
from contextlib import contextmanager
from unittest.mock import patch

import httpx
import pytest

from freefall.act.executor import Executor
from freefall.act.quartz import DryRunBackend
from freefall.brain import Brain, BrainConfig
from freefall.capture.ring import FrameRing
from freefall.clock import SessionClock
from freefall.decide.fake import FakeDecider
from freefall.providers import _http
from freefall.providers import gemini_computer_use as cu
from freefall.providers.base import Message
from freefall.safety.gate import SafetyGate
from freefall.safety.killswitch import KillSwitch
from freefall.server.session import failure_message
from freefall.types import DisplayGeometry, Frame

DISPLAY = DisplayGeometry(1, 0, 0, 1280, 800, 1.0)
FAILED = "the model replied in text instead of acting"
# What gemini-4-neon wrote instead of calling its functions.
IMITATION = 'press cmd+t\ntype "web.whatsapp.com"\npress return\n'


def sse(*parts: dict) -> bytes:
    return f"data: {json.dumps({'candidates': [{'content': {'parts': list(parts)}}]})}\n\n".encode()


def text(s: str) -> bytes:
    return sse({"text": s})


def call(name: str, **args) -> bytes:
    return sse({"functionCall": {"name": name, "args": args}})


@contextmanager
def replies(*bodies: bytes):
    """Answer each request with the next SSE body (the last one repeats).
    Yields the JSON payloads the provider sent."""
    sent: list[dict] = []

    def handle(request: httpx.Request) -> httpx.Response:
        sent.append(json.loads(request.content))
        return httpx.Response(200, content=bodies[min(len(sent), len(bodies)) - 1])

    orig = dict(_http._clients)
    _http._clients.clear()
    client = httpx.AsyncClient(transport=httpx.MockTransport(handle))
    with patch.object(_http, "client", return_value=client):
        try:
            yield sent
        finally:
            asyncio.run(client.aclose())
            _http._clients.clear()
            _http._clients.update(orig)


def request_text(payload: dict) -> str:
    return "\n".join(p.get("text", "") for c in payload["contents"] for p in c["parts"])


def make(max_turns: int = 4):
    clock = SessionClock()
    ring = FrameRing()
    ring.push(Frame(b"\xff\xd8jpeg", 1280, 800, clock.now(), display=DISPLAY))
    backend = DryRunBackend()
    ks = KillSwitch()
    decider = FakeDecider({"risk": 0, "step_done": 0.9})
    brain = Brain(
        provider=cu.GeminiComputerUseProvider(api_key="fixture"),
        decider=decider,
        ring=ring,
        executor=Executor(backend, clock, ks),
        gate=SafetyGate(decider),
        clock=clock,
        killswitch=ks,
        config=BrainConfig(max_turns=max_turns, app_response_timeout_s=0.01),
        printer=lambda msg: None,
    )
    return brain, backend


# ------------------------------------------------------------------ the loop


def test_actions_written_as_text_get_one_nudge_then_the_task_fails():
    brain, backend = make()
    with replies(text(IMITATION)) as sent:
        result = asyncio.run(brain.run("open WhatsApp Web"))
    # Not "asked" (shown as finished) and not "done": nothing ran.
    assert result.status == "error" and result.error == FAILED
    assert result.turns == 2 and len(sent) == 2
    assert backend.posted == []
    # The second request told the model to act through its functions.
    assert "calling your computer-use functions" not in request_text(sent[0])
    assert "calling your computer-use functions" in request_text(sent[1])
    # The typed text the model wrote out never becomes the task's summary.
    assert "whatsapp" not in result.summary.lower()
    assert failure_message(result) == f"Task failed: {FAILED}"


def test_after_the_nudge_the_model_acts_and_the_run_goes_on():
    brain, backend = make()
    with replies(text(IMITATION), call("click_at", x=500, y=500), text("Opened WhatsApp Web.")) as sent:
        result = asyncio.run(brain.run("open WhatsApp Web"))
    assert len(sent) == 3
    assert [e.kind for e in backend.posted][:3] == ["mouse_move", "mouse_down", "mouse_up"]
    # The final answer in text ends the run as before.
    assert result.status == "asked" and result.summary == "Opened WhatsApp Web."


def test_the_nudge_is_given_once_per_task():
    brain, backend = make(max_turns=6)
    with replies(
        text("I will click the search box."), call("click_at", x=500, y=500), text("Now I'll type the address.")
    ) as sent:
        result = asyncio.run(brain.run("open WhatsApp Web"))
    assert result.status == "error" and result.error == FAILED
    assert len(sent) == 3


def test_with_no_turn_left_for_the_nudge_the_task_fails_at_once():
    brain, _ = make(max_turns=1)
    with replies(text("I will click the search box and type the address.")) as sent:
        result = asyncio.run(brain.run("open WhatsApp Web"))
    assert result.status == "error" and result.error == FAILED
    assert result.turns == 1 and len(sent) == 1


def test_a_question_in_text_still_hands_over_to_the_user():
    brain, _ = make()
    with replies(text("Which contact should I message, Ana or Bruno?")) as sent:
        result = asyncio.run(brain.run("message my friend"))
    assert result.status == "asked" and result.turns == 1 and len(sent) == 1
    assert result.summary == "Which contact should I message, Ana or Bruno?"


# -------------------------------------------------------------- the provider


def test_provider_flags_only_a_reply_that_writes_actions_and_calls_nothing():
    provider = cu.GeminiComputerUseProvider(api_key="fixture")

    async def read():
        return [c async for c in provider.stream([Message("user", "open WhatsApp Web")])]

    with replies(
        text(IMITATION),
        text("I will click the search box.") + call("click_at", x=500, y=500),
        text("Which chat should I open?"),
    ):
        # Still shown as say lines; nothing in the text runs.
        assert asyncio.run(read()) == [
            'say "press cmd+t"\n',
            'say "type \\"web.whatsapp.com\\""\n',
            'say "press return"\n',
        ]
        assert provider.actions_as_text is True
        # Narration that comes with a function call is fine.
        assert asyncio.run(read()) == ['say "I will click the search box."\n', "click 640 400\n"]
        assert provider.actions_as_text is False
        asyncio.run(read())
        assert provider.actions_as_text is False


@pytest.mark.parametrize(
    "reply",
    [
        IMITATION,
        "click 500 300",
        "1. click 500 300\n2. press return",
        "`press return`",
        "click 500",  # a command line with a slip in it
        "Which contact?\nclick 300 400",  # a question that also writes a command
        'press return\ndone "Opened the page"',
        "I will click the search box.",
        "Let me type the address in the search bar.",
        "Now I'll press Enter to load the page.",
        "I\u2019m typing the message now.",
        "Clicking on Ana's chat.",
        "Vou clicar no contato da Ana.",
        "Agora vou digitar a mensagem.",
    ],
)
def test_text_that_writes_actions_is_recognised(reply):
    assert cu.imitates_actions(reply)


@pytest.mark.parametrize(
    "reply",
    [
        "",
        "Which contact should I message, Ana or Bruno?",
        "Should I click Send?",
        "I will send it once you confirm. Is that OK?",
        "Qual contato devo abrir?",
        "The message was sent to Ana.",
        "I opened WhatsApp Web and sent the message.",
        "I can't find a chat named Ana on the screen.",
        'done "Opened WhatsApp Web"',
        'say "Which contact?"',
        'note "Ana has two chats"',
        "Press Enter to send the message.",
    ],
)
def test_questions_and_final_answers_are_not_actions(reply):
    assert not cu.imitates_actions(reply)
