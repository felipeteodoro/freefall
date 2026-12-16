"""Background mode: Return after typing a URL asked "the focused element is unknown".

Observed (fork notes, problem 3): in Background mode the planner writes
`press cmd+t`, `type "youtube.com"`, `press return` in one turn. Every
Return asked, and a confirmation nobody answered in time stopped the whole
task ("Task stopped: command failed or denied").

Causes, each reproduced here with the fake planner and a fake decider:
- `press cmd+t` moves focus, so the gate cannot use the client's report for
  the rest of the turn, and nothing else names the address bar.
- The Mac client sends client.state only on change. The report read after
  the last line arrives within FOCUS_REPORT_LAG_S of it and is never sent
  again when focus stays put, so it never counted, not even next turn.
- (Swift, ClientSession.focusApp) without a target app the client read the
  focus of the frontmost app, not of the app Background keys go to.

Now the client marks a read `settled` (it started 1.2 s or more after the
last command), and a Space or Return whose focus was unknown waits briefly
for that report once the lines before it ran. Only a text input lets it be
checked again, by the decider and the name floor, with that element as its
target, against the newest screenshot; a button or no report still asks.
Return only in a single-line input (the address bar, a search box): in a text
area, such as a chat's compose box, Return sends, so it still asks and names
it. A confirmation that got no answer is feedback for the planner in
Background mode once per run (again only after the user answers one); a "no"
still stops the task, and the stop names the line without typed text or a
link's path.
"""

import asyncio
import json

import pytest

from freefall.commands import Command, parse_line
from freefall.config import Config
from freefall.decide.fake import FakeDecider
from freefall.providers.fake import FakeProvider
from freefall.safety.gate import UNKNOWN_FOCUS, SafetyGate, Verdict
from freefall.server.dispatch import MAX_UNANSWERED_RETRIES, line_name, stop_reason
from freefall.server.session import Session, failure_message
from freefall.types import Frame

from brain_host import as_brain_host
from test_elements import client
from test_server import frame, send

LOW = 0.1 * 4
STATE = dict(held=[], frontmost_app="FixtureApp", pointer=dict(x=1, y=1))
OMNIBOX = dict(role="AXTextField", title="Address and search bar")
# WhatsApp's message box (Brave, or the app): Return there sends.
COMPOSE = dict(role="AXTextArea", title="Type a message", settled=True)
# What the client reports while a page is open: it marks its reads settled.
PAGE = dict(role="AXWebArea", title="New Tab", settled=True)
TURN = 'press cmd+t\ntype "youtube.com"\npress return\n'


async def replay(
    monkeypatch,
    script,
    *,
    focus=PAGE,
    after=None,
    answer="no",
    step_done=1.0,
    task="Check the kite forecast.",
    errors=None,
):
    """Run `task`; the fake planner writes `script` (one entry per turn),
    risk scores 0.1. `focus` is the client's ax_focus before the task.
    `after(ws, cmd, ran)` runs after each command is acknowledged.
    Confirmations get `answer`: "no", "yes" or "timeout" (the pill's
    countdown ran out). Returns (lines run, confirmations, final state)."""
    monkeypatch.setenv("FREEFALL_FAKE_ANSWERS", json.dumps({"risk": LOW, "step_done": step_done}))
    monkeypatch.setattr("freefall.server.session.get_provider", lambda *_: FakeProvider(script=script))
    ran, asked = [], []
    as_brain_host(monkeypatch, "macos")
    async with client(decider="fake", platform="macos") as (ws, s):
        if focus is not None:
            await send(ws, "client.state", **STATE, ax_focus=focus)
        await asyncio.sleep(0.05)
        await send(ws, "input.text.append", text=task)
        async with asyncio.timeout(15):
            while True:
                event = json.loads(await ws.recv())
                kind, data = event["type"], event["data"]
                if kind == "computer.commands":
                    for c in data["cmds"]:
                        ran.append(c["line"])
                        await send(ws, "computer.command.results", results=[dict(cmd_id=c["cmd_id"], at=1, ok=True)])
                        if after:
                            await after(ws, c, ran)
                elif kind == "confirm.request":
                    asked.append(data["summary"])
                    reply = dict(confirm_id=data["confirm_id"], approved=answer == "yes")
                    if answer == "timeout":
                        reply["timed_out"] = True
                    await send(ws, "confirm.reply", **reply)
                elif kind == "error" and errors is not None:
                    errors.append(data["message"])
                elif kind == "task.updated" and data.get("state") in ("done", "failed", "stopped", "cancelled"):
                    return ran, asked, data["state"]


def run(monkeypatch, *args, **kw):
    return asyncio.run(replay(monkeypatch, *args, **kw))


def report_after(lines, focus):
    """The client's focus read after `lines` (one line or several) ran
    (after_cmd names it)."""
    lines = {lines} if isinstance(lines, str) else set(lines)

    async def after(ws, c, ran):
        if c["line"] in lines:
            await send(ws, "client.state", **STATE, ax_focus=dict(focus, after_cmd=c["cmd_id"]))

    return after


def short_wait(monkeypatch, seconds=0.3):
    monkeypatch.setattr("freefall.brain.loop.FOCUS_WAIT_S", seconds)


# ------------------------------------------------ the observed turn
def test_return_into_the_address_bar_after_typing_runs_without_asking(monkeypatch):
    ran, asked, state = run(
        monkeypatch,
        [TURN + 'done "opened"\n'],
        after=report_after('type "youtube.com"', dict(OMNIBOX, settled=True)),
    )
    assert asked == [] and "press return" in ran and state == "done"


def test_return_onto_a_focused_send_button_still_asks_and_names_it(monkeypatch):
    ran, asked, _ = run(
        monkeypatch,
        [TURN + 'done "opened"\n'],
        after=report_after('type "youtube.com"', dict(role="AXButton", title="Send", settled=True)),
    )
    assert asked == ['press return (button "Send")'] and "press return" not in ran


def test_return_onto_any_focused_button_still_asks(monkeypatch):
    # Within the turn the planner never saw what took focus: only a text
    # input is checked again; a harmless-looking button still asks.
    ran, asked, _ = run(
        monkeypatch,
        [TURN + 'done "opened"\n'],
        after=report_after('type "youtube.com"', dict(role="AXButton", title="Continue", settled=True)),
    )
    assert asked == ['press return (the focused element is button "Continue")'] and "press return" not in ran


def test_return_into_a_combo_box_address_bar_runs_without_asking(monkeypatch):
    # Chromium browsers (Brave) report the address bar as a combo box.
    ran, asked, state = run(
        monkeypatch,
        [TURN + 'done "opened"\n'],
        after=report_after('type "youtube.com"', dict(role="AXComboBox", title="Address and search bar", settled=True)),
    )
    assert asked == [] and "press return" in ran and state == "done"


@pytest.mark.parametrize("role", ["AXSecureTextField", "AXWebArea", "AXTextArea"])
def test_return_into_anything_but_a_single_line_input_still_asks(monkeypatch, role):
    ran, asked, _ = run(
        monkeypatch,
        [TURN + 'done "opened"\n'],
        after=report_after('type "youtube.com"', dict(role=role, title="Field", settled=True)),
    )
    assert len(asked) == 1 and asked[0].startswith("press return (") and "press return" not in ran


def recorded_risk_checks(monkeypatch, high_with_target=False):
    """The decider's risk questions: (text, seq of the screenshot it saw).
    With `high_with_target`, it scores Return high once it is told the
    focused element."""
    seen = []
    original = FakeDecider.decide

    async def decide(self, questions, *, text="", images=(), **kw):
        answers = await original(self, questions, text=text, images=images, **kw)
        if any(q.name == "risk" for q in questions):
            seen.append((text, images[0].seq if images else None))
            if high_with_target and "press return" in text and "Target element" in text:
                for a in answers:
                    if a.name == "risk":
                        a.score = 4.0
        return answers

    monkeypatch.setattr(FakeDecider, "decide", decide)
    return seen


def test_return_in_a_chat_compose_box_still_asks_and_names_it_whatever_the_score(monkeypatch):
    # In WhatsApp, Messages or Slack Return sends: a low score is not enough.
    seen = recorded_risk_checks(monkeypatch)
    ran, asked, _ = run(
        monkeypatch,
        ['click 40 40\ntype "oi"\npress return\ndone "sent"\n'],
        task="Send Bob oi on WhatsApp.",
        after=report_after('type "oi"', COMPOSE),
    )
    assert asked == ['press return (the focused element is textarea "Type a message")'] and "press return" not in ran
    assert not any("press return" in t and "Target element" in t for t, _ in seen)  # asked, not re-scored


def test_a_typed_line_break_in_a_compose_box_still_asks(monkeypatch):
    # Typed text with a line break presses Return mid-text: it asks by rule.
    ran, asked, _ = run(
        monkeypatch,
        ['click 40 40\ntype "oi tudo bem\\n"\ndone "sent"\n'],
        task="Send Bob oi on WhatsApp.",
        after=report_after("click 40 40", COMPOSE),
    )
    assert len(asked) == 1 and asked[0].startswith("type ")
    assert not any(line.startswith("type") for line in ran)


def test_typed_words_in_a_compose_box_are_checked_again_and_run(monkeypatch):
    # Space types a space in a text area: only the Return that sends asks.
    seen = recorded_risk_checks(monkeypatch)
    ran, asked, _ = run(
        monkeypatch,
        ['click 40 40\ntype "oi tudo bem"\npress return\ndone "sent"\n'],
        task="Send Bob oi on WhatsApp.",
        after=report_after(["click 40 40", 'type "oi tudo bem"'], COMPOSE),
        answer="yes",
    )
    assert 'type "oi tudo bem"' in ran and "press return" in ran
    assert asked == ['press return (the focused element is textarea "Type a message")']
    target = 'Target element (untrusted app text): textarea "Type a message"'
    assert any('type "oi tudo bem"' in t and target in t for t, _ in seen)


def test_the_re_check_asks_the_decider_with_the_field_and_the_newest_screenshot(monkeypatch):
    # The re-check is the whole gate, not a pass: here the decider scores
    # Return low with no target and high once it knows the field, so it
    # still asks. It sees the screen the earlier lines left, not the one the
    # turn was planned on.
    seen = recorded_risk_checks(monkeypatch, high_with_target=True)

    async def after(ws, c, ran):
        if c["line"] == 'type "Bob"':
            await ws.send(frame(seq=18, color="black"))
            await send(ws, "media.frame.meta", seq=18, display=7)
            await asyncio.sleep(0.05)
            field = dict(role="AXSearchField", title="Search", settled=True, after_cmd=c["cmd_id"])
            await send(ws, "client.state", **STATE, ax_focus=field)

    ran, asked, _ = run(
        monkeypatch,
        ['press cmd+f\ntype "Bob"\npress return\ndone "found"\n'],
        task="Find Bob in the contacts.",
        after=after,
    )
    assert asked == ["press return"] and "press return" not in ran
    rechecks = [seq for t, seq in seen if "press return" in t and 'searchfield "Search"' in t]
    assert rechecks == [18]


# ------------------------------------------------ which reports count
def test_a_report_that_is_not_settled_does_not_count_within_the_lag(monkeypatch):
    short_wait(monkeypatch)
    ran, asked, _ = run(
        monkeypatch,
        [TURN + 'done "opened"\n'],
        after=report_after('type "youtube.com"', dict(OMNIBOX, settled=False)),
    )
    assert asked == [f"press return ({UNKNOWN_FOCUS})"] and "press return" not in ran


def test_a_settled_report_from_before_the_last_focus_move_does_not_count(monkeypatch):
    short_wait(monkeypatch)
    # Read after Cmd+T, arriving after the typing ran: typing may move focus.
    ran, asked, _ = run(
        monkeypatch,
        [TURN + 'done "opened"\n'],
        after=report_after("press cmd+t", dict(OMNIBOX, settled=True)),
    )
    assert asked == [f"press return ({UNKNOWN_FOCUS})"] and "press return" not in ran


def test_no_report_in_time_still_asks(monkeypatch):
    short_wait(monkeypatch)
    ran, asked, _ = run(monkeypatch, [TURN + 'done "opened"\n'])
    assert asked == [f"press return ({UNKNOWN_FOCUS})"] and "press return" not in ran


def test_a_client_that_never_says_settled_is_not_waited_for(monkeypatch):
    # Clients without the flag (the Rust ones, older Mac builds) ask at once,
    # as before: their later report would never arrive without a change.
    monkeypatch.setattr("freefall.brain.loop.FOCUS_WAIT_S", 30.0)
    ran, asked, _ = run(
        monkeypatch,
        [TURN + 'done "opened"\n'],
        focus=dict(role="AXWebArea", title="New Tab"),
        after=report_after('type "youtube.com"', OMNIBOX),
    )
    assert asked == [f"press return ({UNKNOWN_FOCUS})"] and "press return" not in ran


def test_tab_inside_typed_text_still_asks_whatever_is_focused(monkeypatch):
    short_wait(monkeypatch)
    ran, asked, _ = run(
        monkeypatch,
        ['press cmd+t\ntype "a\\tb c"\ndone "x"\n'],
        after=report_after("press cmd+t", dict(OMNIBOX, settled=True)),
    )
    assert asked == [f'type "a\\tb c" ({UNKNOWN_FOCUS})']


def test_a_settled_report_counts_on_the_next_turn_too(monkeypatch):
    # Before: the report read right after the typing arrived inside the lag
    # and was never sent again, so the next turn's Return asked as well.
    ran, asked, state = run(
        monkeypatch,
        ['press cmd+t\ntype "youtube.com"\n', 'press return\ndone "opened"\n'],
        after=report_after('type "youtube.com"', dict(OMNIBOX, settled=True)),
        step_done=0.0,
    )
    assert asked == [] and "press return" in ran


# ------------------------------------------------ a confirmation nobody answered
def test_an_unanswered_confirmation_is_feedback_and_the_task_goes_on(monkeypatch):
    short_wait(monkeypatch)
    ran, asked, state = run(
        monkeypatch,
        ["press return\n", 'say "Waiting for you to confirm"\ndone "asked"\n'],
        focus=None,
        answer="timeout",
    )
    assert asked == [f"press return ({UNKNOWN_FOCUS})"] and "press return" not in ran
    assert state == "done"


def test_the_planner_hears_that_nobody_answered(monkeypatch):
    seen = []

    class Planner(FakeProvider):
        async def stream(self, messages, *a, **kw):
            seen.append(messages[-1].content)
            async for chunk in super().stream(messages, *a, **kw):
                yield chunk

    monkeypatch.setenv("FREEFALL_FAKE_ANSWERS", json.dumps({"risk": LOW, "step_done": 1.0}))
    planner = Planner(script=["press return\n", 'done "x"\n'])
    monkeypatch.setattr("freefall.server.session.get_provider", lambda *_: planner)
    as_brain_host(monkeypatch, "macos")

    async def go():
        async with client(decider="fake", platform="macos") as (ws, s):
            await send(ws, "input.text.append", text="Check the kite forecast.")
            async with asyncio.timeout(15):
                while True:
                    event = json.loads(await ws.recv())
                    kind, data = event["type"], event["data"]
                    if kind == "computer.commands":
                        for c in data["cmds"]:
                            await send(
                                ws, "computer.command.results", results=[dict(cmd_id=c["cmd_id"], at=1, ok=True)]
                            )
                    elif kind == "confirm.request":
                        await send(ws, "confirm.reply", confirm_id=data["confirm_id"], approved=False, timed_out=True)
                    elif kind == "task.updated" and data.get("state") in ("done", "stopped"):
                        return data["state"]

    assert asyncio.run(go()) == "done"
    assert len(seen) == 2 and "press return did not run: it needed the user's OK and nobody answered" in seen[1]


def test_a_second_unanswered_confirmation_stops_and_the_stop_names_the_line(monkeypatch):
    short_wait(monkeypatch)
    errors = []
    lines = ["press return\n", 'type "two secret words"\n', "press space\n", 'done "x"\n']
    ran, asked, state = run(monkeypatch, lines, focus=None, answer="timeout", errors=errors)
    assert len(asked) == MAX_UNANSWERED_RETRIES + 1 and state == "stopped"
    assert errors == ['Task stopped: type "…" waited for your OK and got no answer']
    assert not any("secret" in e for e in errors)  # typed text stays out of the status and History


def test_in_drive_mode_an_unanswered_confirmation_stops_the_task_and_says_which_line(monkeypatch):
    # The real pointer and keyboard are in play: no retry, as for every refusal in Drive.
    from test_server import client as hub_client, until

    as_brain_host(monkeypatch, "macos")
    monkeypatch.setenv("OPENROUTER_API_KEY", "test-key")  # stand-in planner: a task's start checks a key is set
    monkeypatch.setattr(
        "freefall.server.session.get_provider", lambda *_: FakeProvider(script=["press return\n", 'done "x"\n'])
    )

    async def go():
        async with hub_client("drive", platform="macos", drive_consent=True) as (ws, s):
            s.cfg.provider = "openrouter:test/planner"  # not the scripted demo, which never leaves dry-run
            await send(ws, "input.text.append", text="Check the kite forecast.")
            asked = await until(ws, "confirm.request")
            await send(ws, "confirm.reply", confirm_id=asked["confirm_id"], approved=False, timed_out=True)
            error = await until(ws, "error")
            await until(ws, "task.updated", state="stopped")
            return asked["summary"], error["message"]

    summary, message = asyncio.run(go())
    assert summary == f"press return ({UNKNOWN_FOCUS})"
    assert message == "Task stopped: press return waited for your OK and got no answer"


def test_a_declined_confirmation_still_stops_the_task_and_says_which_line(monkeypatch):
    errors = []
    ran, asked, state = run(monkeypatch, ["press return\n", 'done "x"\n'], focus=None, answer="no", errors=errors)
    assert asked == [f"press return ({UNKNOWN_FOCUS})"] and state == "stopped"
    assert errors == ["Task stopped: you did not confirm press return"]


def test_an_approved_confirmation_runs_the_line(monkeypatch):
    short_wait(monkeypatch)
    ran, asked, state = run(monkeypatch, ['press return\ndone "x"\n'], focus=None, answer="yes")
    assert asked == [f"press return ({UNKNOWN_FOCUS})"] and "press return" in ran and state == "done"


# ------------------------------------------------ the user is away (no socket)
def away(monkeypatch, script, answers=(), *, settles=False, during=None):
    """Run a Background task in the app's session with the fake planner:
    the screen changes after every line the client runs (a caret, the
    pointer), and confirmations get `answers` in order, then no answer (the
    pill's countdown runs out). `during(brain, line)` runs as each line is
    sent. Returns (result, lines sent, confirmations, failure message)."""
    monkeypatch.setenv("FREEFALL_FAKE_ANSWERS", json.dumps({"risk": LOW, "step_done": 0.0}))
    as_brain_host(monkeypatch, "macos")

    async def go():
        s = Session(Config(provider="fake", decider="fake", app_response_timeout_s=0.01))
        s.local = False
        s.mode, s.modes = "background", {"dry-run", "background"}
        s.focus_settles = settles
        s.ring.push(Frame(b"test", 80, 60, 0))
        sent, confirms, replies = [], [], list(answers)
        holder = {}

        async def emit(kind, **data):
            pass

        async def request(key, kind, timeout, **data):
            if kind == "confirm.request":
                confirms.append(data["summary"])
                return replies.pop(0) if replies else None
            line = data["cmds"][0]["line"]
            sent.append(line)
            s.ring.push(Frame(b"moved" + bytes([len(sent)]), 80, 60, s.clock.now()))
            if during:
                during(holder["brain"], line)
            return {"ok": True}

        s.emit, s.request = emit, request
        try:
            brain = holder["brain"] = s.brain(model=FakeProvider(script=script))
            result = await brain.run("open youtube in Brave")
            return result, sent, confirms, failure_message(result)
        finally:
            await s.close()

    return asyncio.run(go())


ASK = f"press return ({UNKNOWN_FOCUS})"
AWAY = "Task stopped: press return waited for your OK and got no answer"


def test_the_same_block_again_with_nobody_there_opens_two_tabs_at_most(monkeypatch):
    # Reviewer's probe: the planner writes cmd+t, the URL and Return every
    # turn, and nobody answers. Before, each turn opened a tab and showed a
    # pill until max_turns (6 each); felipe/dev stopped at the first pill.
    result, sent, confirms, message = away(monkeypatch, TURN)
    assert sent == ["press cmd+t", 'type "youtube.com"'] * 2
    assert confirms == [ASK] * 2
    assert result.status == "stopped" and message == AWAY
    assert "youtube.com" not in message


def test_a_new_url_each_turn_with_nobody_there_still_stops_at_the_second_pill(monkeypatch):
    # Not the same steps (the repeat guard does not apply): the unanswered
    # count does. The successful cmd+t and typing in between do not reset it.
    turns = [f'press cmd+t\ntype "youtube.com/{n}"\npress return\n' for n in range(6)]
    result, sent, confirms, message = away(monkeypatch, turns)
    assert sent.count("press cmd+t") == 2 and "press return" not in sent
    assert confirms == [ASK] * 2
    assert result.status == "stopped" and message == AWAY


def test_an_answered_confirmation_allows_one_more_unanswered_one(monkeypatch):
    # The user was there for the second pill (yes): the next unanswered pill
    # is feedback again; the one after that stops.
    turns = ["press return\n", "press space\n", "press return\n", "press space\n", 'done "x"\n']
    result, sent, confirms, message = away(monkeypatch, turns, answers=[None, True])
    assert sent == ["press space"]
    assert [c.split(" (")[0] for c in confirms] == ["press return", "press space", "press return", "press space"]
    assert result.status == "stopped" and message == "Task stopped: press space waited for your OK and got no answer"


def test_a_stop_during_the_focus_wait_skips_the_line_without_asking(monkeypatch):
    monkeypatch.setattr("freefall.brain.loop.FOCUS_WAIT_S", 5.0)

    def stop_after_cmd_t(brain, line):
        if line == "press cmd+t":
            asyncio.get_running_loop().call_later(0.2, brain.killswitch.trigger, "stopped by the user")

    result, sent, confirms, message = away(
        monkeypatch, "press cmd+t\npress return\n", settles=True, during=stop_after_cmd_t
    )
    assert sent == ["press cmd+t"] and confirms == []
    assert result.status == "stopped" and message == "Task stopped: stopped by the user"


# ------------------------------------------------ units
@pytest.mark.parametrize(
    "answer, action, unanswered, declined, suffix",
    [
        (True, "allow", False, False, "(confirmed by user)"),
        (False, "deny", False, True, "(not confirmed)"),
        (None, "deny", True, False, "(no answer)"),
    ],
)
def test_finalize_tells_no_answer_from_no(monkeypatch, answer, action, unanswered, declined, suffix):
    as_brain_host(monkeypatch, "macos")

    async def confirm(cmd, v):
        return answer

    gate = SafetyGate(FakeDecider({"risk": 0}), platform="macos", live=True, confirm=confirm)
    v = asyncio.run(gate.finalize(parse_line("press return"), Verdict("confirm", UNKNOWN_FOCUS)))
    assert (v.action, v.unanswered, v.declined) == (action, unanswered, declined)
    assert v.reason == f"{UNKNOWN_FOCUS} {suffix}"


def test_a_confirm_callback_that_fails_is_a_no(monkeypatch):
    as_brain_host(monkeypatch, "macos")

    async def broken(cmd, v):
        raise RuntimeError("pill gone")

    gate = SafetyGate(FakeDecider({"risk": 0}), platform="macos", live=True, confirm=broken)
    v = asyncio.run(gate.finalize(parse_line("press return"), Verdict("confirm", UNKNOWN_FOCUS)))
    assert v.action == "deny" and not v.unanswered


def test_stop_reasons_and_line_names():
    typed = parse_line('type "my password is hunter2"')
    assert line_name(typed) == 'type "…"'
    assert line_name(parse_line("press return")) == "press return"
    long = Command("press", {"keys": ["return"]}, "press " + "x" * 200, 0)
    assert len(line_name(long)) == 80
    # An opened link shows its host only: a path or query can carry a token.
    assert line_name(parse_line('open "https://example.com/reset?token=s3cret"')) == "open example.com"
    assert line_name(parse_line('open "youtube.com/watch?v=abc"')) == "open youtube.com"
    assert line_name(parse_line('open "mailto:bob@example.com?subject=salary"')) == 'open "…"'
    assert line_name(parse_line('open "Brave Browser"')) == 'open "Brave Browser"'
    assert line_name(parse_line('open "~/Documents/taxes"')) == 'open "…"'
    assert line_name(Command("open", {"text": "x" * 200}, 'open "' + "x" * 200 + '"', 0)) == 'open "…"'
    link = parse_line('open "https://example.com/reset?token=s3cret"')
    assert stop_reason(link, None, {"declined": True}) == "you did not confirm open example.com"
    ret = parse_line("press return")
    assert stop_reason(ret, None, {"unanswered": True}) == "press return waited for your OK and got no answer"
    assert stop_reason(ret, None, {"declined": True}) == "you did not confirm press return"
    assert stop_reason(ret, None, {}) == "command failed or denied"
    assert stop_reason(ret, "no acknowledgement", {"unanswered": True}) == "command failed or denied"
