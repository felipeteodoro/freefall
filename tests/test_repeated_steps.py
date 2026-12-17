"""Repeated steps of two or more lines (fork problem 2).

Seen live in Background mode: after `press return` the planner got a
screenshot of the whole display in which the browser it typed into was behind
other windows. It saw no change and ran `press cmd+t`, `type "<url>"`,
`press return` again, 3 to 4 times, each Return confirmed by the user. The
one-turn repeat guard never fired: something else on a real screen always
changes during a turn (the pointer moving to the Now button, a blinking caret,
a clock), and that counted as progress.

Now steps of two or more lines that ran in one of the last two turns that
acted are a repeat: always when they type text or open something, otherwise
only when the screen did not change. The planner is told once; when it starts
those steps a third time, nothing more of that turn runs and the task ends,
asking the user. No model, OS input or socket: the fake planner and the
dry-run backend, as in test_brain.
"""

import asyncio

from freefall.brain.prompt import BACKGROUND_HINT
from freefall.config import Config
from freefall.decide.fake import FakeDecider
from freefall.providers.fake import FakeProvider
from freefall.server.session import Session, failure_message
from freefall.types import Frame
from test_brain import _live, _screen_moves_after_each_action, make

NEW_TAB = 'press cmd+t\ntype "youtube.com"\npress return\n'


def typed(backend):
    return [e.text for e in backend.posted if e.kind == "unicode"]


def new_tabs(backend):
    return sum(e.kind == "key_down" and e.key == "t" for e in backend.posted)


def contexts(provider):
    return [c["messages"][1].content for c in provider.calls]


def confirm_everything(brain):
    """The gate asks, as in the app, and the user clicks Now every time."""
    asked = []

    async def confirm(cmd, verdict):
        asked.append(cmd.raw)
        return True

    brain.gate.live, brain.gate.confirm = True, confirm
    return asked


def test_the_same_steps_after_return_stop_before_a_third_run():
    brain, provider, backend, _ = _live(NEW_TAB, background=True)
    _screen_moves_after_each_action(brain)  # the full screen always changes somewhere
    asked = confirm_everything(brain)
    result = asyncio.run(brain.run("open youtube in Brave"))
    assert result.status == "stuck" and result.turns == 3 and len(provider.calls) == 3
    assert typed(backend) == ["youtube.com", "youtube.com"]  # the third run never typed
    assert new_tabs(backend) == 2  # nor opened a third tab
    assert asked.count("press return") == 2  # the user was not asked a third time
    # Told once, before the third turn: what ran, that the app may be hidden, what to do instead.
    warning = contexts(provider)[2]
    assert (
        'You ran the same steps again as in an earlier turn: press cmd+t; type "youtube.com"; press return' in warning
    )
    assert "behind other windows" in warning and "starting them a third time ends the task" in warning
    assert not any("ran the same steps again" in c for c in contexts(provider)[:2])
    # The reason never carries the typed text.
    assert result.error.startswith("skipped a third attempt at the same steps: press cmd+t")
    assert "youtube.com" not in result.error and "type [redacted]" in result.error


def test_the_rest_of_the_turn_after_a_third_start_does_not_run():
    third = NEW_TAB + 'click 640 300\ndone "opened"\n'
    brain, provider, backend, _ = _live([NEW_TAB, NEW_TAB, third])
    _screen_moves_after_each_action(brain)
    result = asyncio.run(brain.run("open youtube"))
    assert result.status == "stuck" and result.turns == 3
    assert not any(e.kind == "mouse_down" for e in backend.posted)  # the click after it never ran
    assert result.error == (
        "skipped a third attempt at the same steps: press cmd+t; type [redacted]; press return; click 640 300"
    )


def test_steps_repeated_two_turns_apart_count_too():
    scripts = [NEW_TAB, "click 300 40\n", NEW_TAB, NEW_TAB]
    brain, provider, backend, _ = _live(scripts, max_turns=8)
    _screen_moves_after_each_action(brain)
    result = asyncio.run(brain.run("open youtube"))
    assert result.status == "stuck" and result.turns == 4
    assert typed(backend) == ["youtube.com", "youtube.com"]
    assert "ran the same steps again" in contexts(provider)[3]


def test_the_same_steps_inside_a_longer_turn_count():
    # The first turn clicked into the window before the same three steps.
    first = "click 640 40\n" + NEW_TAB
    brain, provider, backend, _ = _live([first, NEW_TAB, first])
    _screen_moves_after_each_action(brain)
    result = asyncio.run(brain.run("open youtube"))
    assert result.status == "stuck" and result.turns == 3
    assert typed(backend) == ["youtube.com", "youtube.com"]
    # The third turn's click ran; the steps after it, which ran twice, did not.
    assert sum(e.kind == "mouse_down" for e in backend.posted) == 2
    assert result.error == "skipped a third attempt at the same steps: press cmd+t; type [redacted]; press return"


def test_a_message_typed_and_sent_twice_is_never_sent_a_third_time():
    # WhatsApp, the chat open: type, Return. The third copy would send a third
    # message. (Typing right after a click on a chat waits for a look at it:
    # test_chat_target_check.)
    send = 'type "see you at 8"\npress return\n'
    brain, provider, backend, _ = _live(send)
    _screen_moves_after_each_action(brain)
    result = asyncio.run(brain.run("tell Ana I will be there at 8"))
    assert result.status == "stuck" and typed(backend) == ["see you at 8", "see you at 8"]


def test_new_text_in_the_same_place_is_not_a_repeat():
    scripts = ['click 10 10\ntype "one"\n', 'click 10 10\ntype "two"\n', 'click 10 10\ntype "three"\n']
    brain, provider, backend, _ = _live(scripts, max_turns=3)
    _screen_moves_after_each_action(brain)
    result = asyncio.run(brain.run("fill the rows"))
    assert result.status == "max_turns" and typed(backend) == ["one", "two", "three"]
    assert not any("ran the same steps again" in c for c in contexts(provider))


def test_scrolls_that_keep_moving_the_page_are_progress():
    brain, provider, backend, _ = _live("scroll 640 400 0 500\nscroll 640 400 0 500\n", max_turns=5)
    _screen_moves_after_each_action(brain)
    result = asyncio.run(brain.run("find the pricing table"))
    assert result.status == "max_turns" and result.turns == 5
    assert not any("ran the same steps again" in c for c in contexts(provider))


def test_scrolls_that_change_nothing_are_a_repeat():
    brain, provider, backend, _ = _live("scroll 640 400 0 500\nscroll 640 400 0 500\n", max_turns=5)
    result = asyncio.run(brain.run("find the pricing table"))
    assert result.status == "stuck" and result.turns == 3
    assert "ran the same steps again" in contexts(provider)[2]


def test_doing_something_else_after_the_warning_goes_on():
    scripts = [NEW_TAB, NEW_TAB, 'say "I opened youtube.com in Brave, but its window is behind other windows."\n']
    brain, provider, backend, _ = _live(scripts, background=True)
    _screen_moves_after_each_action(brain)
    result = asyncio.run(brain.run("open youtube in Brave"))
    assert result.status == "asked" and result.turns == 3
    assert result.summary.startswith("I opened youtube.com in Brave")


# ------------------------------------------- Background: the app may be hidden


def test_background_hint_says_the_app_may_be_hidden_and_ok_lines_ran():
    assert "behind other windows" in BACKGROUND_HINT
    assert "not evidence that it failed" in BACKGROUND_HINT and "marked ok" in BACKGROUND_HINT
    # A click on another app's window over the one it works in is refused
    # (macOS `off_target_point`), so switching apps starts with open.
    assert 'To use another app, write open "Name" before clicking in it' in BACKGROUND_HINT
    assert "behind another window is refused" in BACKGROUND_HINT


def test_background_return_without_a_change_is_not_called_a_failure():
    brain, provider, _, _ = make(
        ['press return\ndone "searched"\n', 'say "I pressed Return; I cannot see the window."\n'],
        decider=FakeDecider({"risk": 0, "step_done": 0.1}),
        dry_run=False,
        background=True,
        app_response_timeout_s=0.01,
        early_done_threshold=None,
    )
    result = asyncio.run(brain.run("search for kites"))
    assert result.status == "asked" and len(provider.calls) == 2
    feedback = contexts(provider)[1]
    assert "No visible screen change after press return" in feedback
    assert "behind other windows" in feedback and "the line still ran" in feedback
    assert "did not take effect" not in feedback and "done was not accepted" in feedback


def test_outside_background_the_done_refusal_is_unchanged():
    brain, provider, _, _ = make(
        ['press return\ndone "searched"\n', 'done "already searched"\n'],
        decider=FakeDecider({"risk": 0, "step_done": 0.9}),
        dry_run=False,
        app_response_timeout_s=0.01,
        early_done_threshold=None,
    )
    result = asyncio.run(brain.run("search for kites"))
    assert result.status == "done" and len(provider.calls) == 2
    feedback = contexts(provider)[1]
    assert "did not take effect" in feedback and "behind other windows" not in feedback


# --------------------------------------------------------- the app's session


def test_session_skips_the_third_run_without_a_command_id_and_asks_the_user():
    async def run():
        s = Session(Config(provider="fake", decider="fake", app_response_timeout_s=0.01))
        s.local = False
        s.mode, s.modes = "background", {"dry-run", "background"}
        s.ring.push(Frame(b"test", 80, 60, 0))
        sent, started, finished, confirms = [], [], [], []

        async def emit(kind, **data):
            if kind == "computer.safety.started":
                started.append(data["cmd_id"])
            if kind == "computer.safety.finished":
                finished.append(data["cmd_id"])

        async def request(key, kind, timeout, **data):
            if kind == "confirm.request":
                confirms.append(data["summary"])
                return True  # the user clicks Now
            line = data["cmds"][0]["line"]
            sent.append(line)
            # Something on screen changes after every line (the pointer, a caret).
            s.ring.push(Frame(b"moved" + bytes([len(sent)]), 80, 60, s.clock.now()))
            return {"ok": True}

        s.emit, s.request = emit, request
        try:
            brain = s.brain(model=FakeProvider(script=NEW_TAB))
            result = await brain.run("open youtube in Brave")
            assert result.status == "stuck" and result.turns == 3
            assert sent == ["press cmd+t", 'type "youtube.com"', "press return"] * 2
            assert finished == started  # every line shown to the client was closed; the third run got none
            assert [c.split(" (")[0] for c in confirms] == ["press return"] * 2  # never asked a third time
            assert not brain.killswitch.stopped
            message = failure_message(result)
            assert "youtube.com" not in message
            assert message == (
                "Stopped before running the same steps a third time. Check the app, then tell me what to do next"
            )
        finally:
            await s.close()

    asyncio.run(run())


def test_the_one_turn_repeat_message_is_unchanged():
    from freefall.brain.loop import RunResult

    message = failure_message(RunResult("stuck", error="skipped a third attempt at the same actions: click 1 1"))
    assert message == "Stopped: the same actions kept repeating without progress"
