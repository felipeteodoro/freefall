"""Look before done: a reply that clicks, drags, types or presses keys and
writes done in the same reply gets one turn on a fresh screenshot to check
what those lines did (brain/loop.py `_check_before_done`). Asked to draw in
Excalidraw, a planner sent tool clicks and drags, then done, and the canvas
stayed empty: the task ended done without anyone looking."""

import asyncio

import pytest

from freefall.brain.loop import DONE_CHECKS, count_inputs
from freefall.decide.fake import FakeDecider

from test_brain import _clicks, _live, _screen_moves_after_each_action, make

PASSES = FakeDecider({"risk": 0, "step_done": 0.9})
EXCALIDRAW = (
    "click 675 77 left\n"
    "drag 300 300 500 300\n"
    "drag 500 300 500 450\n"
    "click 605 77 left\n"
    "drag 700 200 760 260\n"
    'done "Desenhei uma cena de natureza no Excalidraw."\n'
)


class Events:
    def __init__(self):
        self.items = []

    def event(self, type_, **fields):
        self.items.append((type_, fields))

    def of(self, type_):
        return [f for t, f in self.items if t == type_]


def context(provider, call):
    return provider.calls[call]["messages"][1].content


def test_input_and_done_in_one_reply_get_one_look_at_a_fresh_screenshot():
    scripts = ['click 10 10\ndrag 100 100 200 200\ndone "drew a line"\n', 'done "drew a line"\n']
    brain, provider, backend, _ = _live(scripts, decider=PASSES)
    _screen_moves_after_each_action(brain)
    brain.telemetry = events = Events()
    result = asyncio.run(brain.run("draw a line"))
    # The second done, after the look, ends the task; nothing ran twice.
    assert result.status == "done" and result.turns == 2 and len(provider.calls) == 2
    assert result.summary == "drew a line"  # the planner's own done, not an early step_done in its place
    assert _clicks(backend) == 2  # the click and the drag, once each
    second = context(provider, 1)
    assert "You wrote done in the same reply as your 1 click and 1 drag" in second
    assert "Check that this new screenshot shows the result of those actions" in second
    assert "never type or send again what the screenshot shows already arrived" in second
    assert "the screen did not change" not in second
    first, look = (t["frame_seq"] for t in events.of("turn"))
    assert look > first  # planned on the frame taken after the lines ran
    assert events.of("done_check")[0]["unchanged"] is False


def test_a_second_done_with_more_input_is_taken_without_another_look():
    scripts = ['click 10 10\ndone "selected"\n', 'click 20 20\ndone "selected"\n', 'click 30 30\ndone "x"\n']
    brain, provider, backend, _ = _live(scripts, decider=PASSES)
    _screen_moves_after_each_action(brain)
    result = asyncio.run(brain.run("select the item"))
    assert result.status == "done" and result.turns == 2 and len(provider.calls) == 2
    assert result.summary == "selected" and _clicks(backend) == 2
    assert brain._done_checks == DONE_CHECKS == 1


def test_a_planner_that_always_acts_and_says_done_never_loops():
    # Different input every turn with done each time: one look, then the done is taken.
    scripts = [f'click {10 * i} 10\ntype "{i}"\ndone "filled"\n' for i in range(1, 7)]
    brain, provider, backend, _ = _live(scripts, decider=PASSES, max_turns=6)
    _screen_moves_after_each_action(brain)
    result = asyncio.run(brain.run("fill the form"))
    assert result.status == "done" and result.turns == 2 and len(provider.calls) == 2


def test_the_same_input_and_done_on_a_still_screen_ends_stuck_not_looping():
    # Nothing ever changes on screen: the look, then the no-change check and
    # the repeat guard end the run; the check itself adds one turn only.
    brain, provider, backend, _ = _live('click 746 519\ndone "opened"\n', max_turns=6)
    result = asyncio.run(brain.run("open the video"))
    assert result.status == "stuck" and result.turns == 3 and len(provider.calls) == 3
    assert _clicks(backend) == 2 and brain._done_checks == 1


def test_a_screen_that_did_not_change_is_said_plainly():
    brain, provider, backend, _ = _live([EXCALIDRAW, 'say "Não consegui desenhar no Excalidraw."\n'])
    brain.telemetry = events = Events()
    result = asyncio.run(brain.run("desenha uma cena de natureza no Excalidraw"))
    assert result.status == "asked" and len(provider.calls) == 2
    second = context(provider, 1)
    assert "the screen did not change at all after your 2 clicks and 3 drags: they did not land" in second
    assert "so done was not accepted" in second and "Write done only once a screenshot shows the result" in second
    assert "You wrote done in the same reply" not in second
    assert events.of("done_check")[0]["unchanged"] is True


def test_background_mode_names_hidden_windows_and_drive_mode():
    brain, provider, backend, _ = _live([EXCALIDRAW, 'say "Não consegui."\n'], background=True)
    result = asyncio.run(brain.run("desenha no Excalidraw"))
    assert result.status == "asked"
    second = context(provider, 1)
    assert "the screen did not change at all after your 2 clicks and 3 drags" in second
    assert "hidden behind other windows" in second and "drawing may need Drive mode" in second
    assert "Do not run them again the same way" in second


def test_a_frame_with_new_bytes_is_not_called_unchanged():
    # A heartbeat-like frame (not marked changed) whose picture differs, as the
    # CLI's change gate can keep below its threshold: no claim of no change.
    brain, provider, backend, _ = _live(['click 10 10\ndone "ok"\n', 'done "ok"\n'], decider=PASSES)
    run = brain.executor.execute

    async def execute(cmd, frame):
        res = await run(cmd, frame)
        f = brain.ring.newest()
        brain.ring.push(type(f)(b"\xff\xd8small change", f.width, f.height, f.t, display=f.display, changed=False))
        return res

    brain.executor.execute = execute
    result = asyncio.run(brain.run("press the button"))
    assert result.status == "done" and len(provider.calls) == 2
    assert "You wrote done in the same reply as your 1 click" in context(provider, 1)


@pytest.mark.parametrize(
    "reply",
    [
        'answer "The capital of France is Paris."\ndone "answered"\n',
        'say "It is Paris."\ndone "answered"\n',
        'wait 50\ndone "waited"\n',
        'open "https://example.com"\ndone "opened the page"\n',
        'note "the user likes Paris"\ndone "noted"\n',
    ],
)
def test_a_done_without_input_ends_at_once(reply):
    brain, provider, backend, _ = _live(reply, decider=PASSES)
    result = asyncio.run(brain.run("what is the capital of France?"))
    assert result.status == "done" and result.turns == 1 and len(provider.calls) == 1
    assert brain._done_checks == 0


def test_done_alone_after_a_turn_that_looked_ends_normally():
    brain, provider, backend, _ = _live(
        ["click 10 10\n", 'done "clicked"\n'], decider=PASSES, early_done_threshold=None
    )
    _screen_moves_after_each_action(brain)
    result = asyncio.run(brain.run("click it"))
    assert result.status == "done" and result.turns == 2 and len(provider.calls) == 2
    assert "You wrote done" not in context(provider, 1) and brain._done_checks == 0


def test_dry_run_and_guide_take_done_as_before():
    brain, provider, backend, _ = make('click 10 10\ndone "ok"\n')  # dry-run: the screen never changes
    result = asyncio.run(brain.run("t"))
    assert result.status == "done" and result.turns == 1 and len(provider.calls) == 1
    brain, provider, backend, _ = make('click 10 10\npoint 10 10 "here"\ndone "shown"\n', guide=True)
    brain.cfg.dry_run = False
    result = asyncio.run(brain.run("where is the button?"))
    assert result.status == "done" and len(provider.calls) == 1 and backend.posted == []


def test_no_look_on_the_last_turn_or_when_turned_off():
    for cfg in ({"max_turns": 1}, {"check_done_after_input": False}):
        brain, provider, backend, _ = _live('click 10 10\ndone "ok"\n', decider=PASSES, **cfg)
        _screen_moves_after_each_action(brain)
        result = asyncio.run(brain.run("press the button"))
        assert result.status == "done" and result.turns == 1 and len(provider.calls) == 1, cfg


def test_denied_input_does_not_count_as_input_that_ran():
    # A risky type line denied in live mode never reached the app; the run
    # stops on it (stops_on_refused_line) before any done check.
    brain, provider, backend, _ = _live('type "delete everything"\ndone "x"\n', decider=FakeDecider({"risk": 4}))
    brain.gate.live = True
    result = asyncio.run(brain.run("t"))
    assert backend.posted == [] and brain._done_checks == 0
    assert result.status == "stopped"


def test_count_inputs_names_each_kind_once_in_order():
    assert count_inputs(["click", "drag", "drag", "click", "drag"]) == "2 clicks and 3 drags"
    assert count_inputs(["type"]) == "1 type line"
    assert count_inputs([]) == ""
    assert count_inputs(["press", "type", "el_type", "scroll"]) == "1 key press, 2 type lines and 1 scroll"
    assert count_inputs(["hold", "move", "move", "release"]) == "1 hold, 2 moves with the button held and 1 release"


def test_the_app_session_holds_done_for_a_look_too():
    from freefall.config import Config
    from freefall.providers.fake import FakeProvider
    from freefall.server.session import Session
    from freefall.types import Frame

    async def run():
        s = Session(Config(provider="fake", decider="fake"))
        s.local = False
        s.modes.add("background")
        s.mode = "background"
        s.cfg.app_response_timeout_s = 0.05
        s.ring.push(Frame(b"test", 80, 60, 0))
        sent = []

        async def emit(kind, **data):
            pass

        async def request(key, kind, timeout, *, cmds):
            sent.append(cmds[0]["line"])
            return {"ok": True}

        s.emit, s.request = emit, request
        try:
            model = FakeProvider(script=['click 10 10\ndrag 20 20 40 40\ndone "drew"\n', 'say "Nothing changed."\n'])
            result = await s.brain(model=model).run("draw a line")
            # The done went to the client as a line, but did not end the task.
            assert result.status == "asked" and len(model.calls) == 2
            assert sent == ["click 10 10", "drag 20 20 40 40", 'done "drew"', 'say "Nothing changed."']
            second = model.calls[1]["messages"][1].content
            assert "the screen did not change at all after your 1 click and 1 drag" in second
            assert "drawing may need Drive mode" in second
        finally:
            await s.close()

    asyncio.run(run())


def test_a_message_sent_with_done_gets_its_look_and_is_sent_once():
    # The chat target check holds the typing after the click; the reply that
    # types and sends with done gets its look; the done after it ends the task.
    from test_chat_target_check import CLICK_AND_SEND, SEND, SENT, TASK, contexts, returns, run, typed

    brain, provider, backend = run([CLICK_AND_SEND, SEND, 'done "sent"\n'])
    result = asyncio.run(brain.run(TASK))
    assert result.status == "done" and result.turns == 3 and result.summary == "sent"
    assert typed(backend) == [SENT] and returns(backend) == 1
    assert "You wrote done in the same reply as your 1 type line and 1 key press" in contexts(provider)[2]
