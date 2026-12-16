"""A planner reply cut off at the output token limit (max_tokens).

Seen with Gemini at max_tokens 600: the reply stops mid-line. Upstream #770
made the cut-off reply a ProviderError, which ended the whole task. Now the
lines the reply finished run, its unfinished last line never does (`click
500 5` of `click 500 520`, `press cmd` of `press cmd+w`), and the planner is
told on its next turn so it continues. A second cut-off reply in a row ends
the task with an error that names the limit. No model, OS input or socket:
the fake planner (or Gemini over a mock transport) and the dry-run backend.
"""

import asyncio
import json

import httpx

from freefall.act.executor import Executor
from freefall.act.quartz import DryRunBackend
from freefall.brain import Brain, BrainConfig
from freefall.capture.ring import FrameRing
from freefall.clock import SessionClock
from freefall.decide.fake import FakeDecider
from freefall.providers import _http
from freefall.providers.base import ReplyCutOff
from freefall.providers.fake import FakeProvider
from freefall.providers.gemini import GeminiProvider
from freefall.safety.gate import SafetyGate
from freefall.safety.killswitch import KillSwitch
from freefall.server.session import failure_message
from freefall.types import Frame
from test_brain import DISPLAY, make


class CutOffProvider(FakeProvider):
    """The scripted replies; those marked in `cut` stop after their text, as
    a provider does at max_tokens (providers/base.py ReplyCutOff)."""

    def __init__(self, script, cut):
        super().__init__(script=script, chunk=5)
        self.cut = cut

    async def stream(self, messages, **kwargs):
        turn = len(self.calls)
        async for piece in super().stream(messages, **kwargs):
            yield piece
        if self.cut[min(turn, len(self.cut) - 1)]:
            raise ReplyCutOff("response cut off at the token limit")


def run(script, cut, **cfg):
    brain, _, backend, _ = make("", **cfg)
    brain.provider = provider = CutOffProvider(script, cut)
    result = asyncio.run(brain.run("close the tab"))
    return result, provider, backend


def contexts(provider):
    return [c["messages"][1].content for c in provider.calls]


def ran(result):
    return [t.command for t in result.timings]


CUT_NOTE = "Your last reply was cut off at the output token limit"


def test_the_finished_lines_run_and_the_cut_off_last_line_does_not():
    result, provider, backend = run(["click 100 200\npress cmd", 'press cmd+w\ndone "closed"\n'], [True, False])
    assert result.status == "done" and result.turns == 2 and result.error is None
    # `press cmd` is a complete-looking line: it was the start of `press cmd+w`.
    assert ran(result) == ["click 100 200", "press cmd+w", 'done "closed"']
    assert [e.kind for e in backend.posted].count("mouse_down") == 1
    # The planner is told, on the next turn only, that the reply was cut off.
    first, second = contexts(provider)
    assert CUT_NOTE not in first
    assert CUT_NOTE + "; its unfinished last line did not run." in second
    assert "Reply with commands only" not in second  # one note, not two


def test_a_reply_cut_off_right_after_a_line_drops_nothing():
    result, provider, _ = run(["click 100 200\n", 'done "closed"\n'], [True, False])
    assert result.status == "done" and ran(result) == ["click 100 200", 'done "closed"']
    second = contexts(provider)[1]
    assert CUT_NOTE + ". Confirmed commands shows what ran." in second
    assert "unfinished last line" not in second


def test_two_cut_off_replies_in_a_row_end_the_task_with_a_clear_error():
    result, provider, backend = run(["click 100 200\nclick 30", "click 300 400\npress cmd"], [True], max_turns=6)
    assert result.status == "error" and result.turns == 2 and len(provider.calls) == 2
    assert ran(result) == ["click 100 200", "click 300 400"]  # neither unfinished line ran
    assert result.failed_model == "fake:scripted"
    assert result.error == "2 replies in a row were cut off at the token limit (max_tokens 600); raise max_tokens"
    assert failure_message(result).startswith("Model call failed (fake:scripted): 2 replies in a row were cut off")


def test_cut_offs_that_are_not_in_a_row_do_not_end_the_task():
    scripts = ["click 100 200\nclick 30", "click 300 400\n", "click 500 600\npress cmd", 'done "closed"\n']
    result, provider, _ = run(scripts, [True, False, True, False], max_turns=6)
    assert result.status == "done" and result.turns == 4
    assert ran(result) == ["click 100 200", "click 300 400", "click 500 600", 'done "closed"']


def test_a_reply_cut_off_after_done_is_done():
    # Lines after done never run anyway: the reply was complete enough.
    result, provider, _ = run(['click 100 200\ndone "closed"\nsay "it is clo'], [True])
    assert result.status == "done" and result.turns == 1 and len(provider.calls) == 1


def test_a_cut_off_reply_of_say_lines_is_not_a_question_to_the_user():
    # Only say lines ran, but the reply did not end there: the planner continues.
    result, provider, _ = run(['say "Closing the tab"\npress cm', "press cmd+w\n", 'done "closed"\n'], [True, False])
    assert result.status == "done" and result.turns == 3
    assert ran(result) == ['say "Closing the tab"', "press cmd+w", 'done "closed"']


def test_a_cut_off_guide_answer_gets_another_turn():
    result, provider, _ = run(
        ['say "The Save button is at the top', 'say "The Save button is top right."\n'], [True, False], guide=True
    )
    assert result.status == "done" and result.turns == 2
    assert ran(result) == ['say "The Save button is top right."']


def test_a_cut_off_gemini_reply_keeps_its_finished_lines(monkeypatch):
    """End to end with the Gemini adapter: the cutoff arrives with the last
    fragment, which finishes one line and starts another."""

    def event(text, finish=None):
        cand = {"content": {"parts": [{"text": text}]}}
        if finish:
            cand["finishReason"] = finish
        return f"data: {json.dumps({'candidates': [cand]})}\r\n\r\n".encode()

    replies = [
        event("click 100 2") + event("00\nclick 500 5", "MAX_TOKENS"),
        event('done "clicked"\n', "STOP"),
    ]
    calls = []

    def respond(request):
        calls.append(request)
        return httpx.Response(200, content=replies[len(calls) - 1], headers={"content-type": "text/event-stream"})

    async def go():
        async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as client:
            monkeypatch.setattr(_http, "client", lambda _: client)
            clock = SessionClock()
            ring = FrameRing()
            ring.push(Frame(b"\xff\xd8jpeg", 1280, 831, clock.now(), display=DISPLAY))
            backend, ks = DryRunBackend(), KillSwitch()
            decider = FakeDecider({"risk": 0, "step_done": 0.9})
            brain = Brain(
                provider=GeminiProvider("gemini-3.8-flash", "test", "https://example.invalid"),
                decider=decider,
                ring=ring,
                executor=Executor(backend, clock, ks),
                gate=SafetyGate(decider),
                clock=clock,
                killswitch=ks,
                config=BrainConfig(max_turns=3),
                printer=lambda msg: None,
            )
            return await brain.run("click the button"), backend

    result, backend = asyncio.run(go())
    assert result.status == "done" and result.turns == 2 and len(calls) == 2
    # Grid points read as frame pixels: 100 200 is 128 166 on 1280x831.
    assert ran(result) == ["click 128 166 left", 'done "clicked"']  # never `click 500 5`
    assert [e.kind for e in backend.posted].count("mouse_down") == 1
    assert CUT_NOTE in json.loads(calls[1].content)["contents"][-1]["parts"][-1]["text"]
