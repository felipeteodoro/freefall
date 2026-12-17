"""No Accessibility: the task stops at the first input line and says which setting to turn on.

Felipe's Excalidraw tests after a permission reset: Accessibility was off
for Freefall, macOS dropped every click, key and drag the app posted, and
each line still came back ok. The model kept drawing into nothing for ten
turns. The macOS client now refuses such a line with `no_input_permission`
(nothing posted). No other line can work without the permission, so the
brain does not hand it back to the planner as a refusal to work around: the
task stops, and the user reads what to turn on.

No TCP, model or OS input: real WebSocket frames against a fake planner.
"""

import asyncio
import json
from pathlib import Path

import pytest

from freefall.server.dispatch import NO_INPUT_PERMISSION, recoverable, stop_reason
from freefall.commands import parse_line
from brain_host import as_brain_host
from test_background_recovery import planner, refuse
from test_companion import FIELD_FOCUS
from test_instant import NoNetwork
from test_server import client, send, until

# The macOS client's refusal, word for word (Executor.noInputPermission).
CLIENT_ERROR = (
    "no_input_permission: macOS is not letting Freefall control the mouse and keyboard (Accessibility is off "
    "for Freefall in System Settings > Privacy & Security), so nothing was sent"
)
PROTOCOL = Path(__file__).resolve().parents[1] / "protocol" / "freefall-protocol.v1.json"


def test_the_stop_names_the_setting_and_is_never_a_recoverable_refusal():
    drag = parse_line("drag 10 10 50 50", width=1000, height=1000)
    assert stop_reason(drag, CLIENT_ERROR, {}) == NO_INPUT_PERMISSION
    assert stop_reason(drag, "no_input_permission", {}) == NO_INPUT_PERMISSION
    assert "Privacy & Security > Accessibility" in NO_INPUT_PERMISSION
    assert "add it again" in NO_INPUT_PERMISSION  # a switch that looks on can belong to an older build
    assert len("Task stopped: " + NO_INPUT_PERMISSION) <= 300  # the status line's limit
    # An instant command's message keeps all of it with the longest title it shows.
    assert len(f"“{'x' * 80}” did not run: {NO_INPUT_PERMISSION}") <= 300
    for mode in ("background", "drive", "dry-run", "guide"):
        assert recoverable(CLIENT_ERROR, mode) is None
    # Other failures keep their wording.
    assert stop_reason(drag, "something new", {}) == "command failed or denied"


def test_the_protocol_lists_the_error():
    assert "no_input_permission" in json.loads(PROTOCOL.read_text())["x-client-errors"]


@pytest.mark.parametrize("mode", ["background", "drive"])
def test_the_task_stops_at_the_first_refused_line_and_says_what_to_turn_on(monkeypatch, mode):
    as_brain_host(monkeypatch, "macos")
    seen = []
    planner(monkeypatch, [["press r", "drag 100 100 300 200"], ['done "drew it"']], seen)

    async def run():
        async with client(mode, platform="macos", drive_consent=True) as (ws, s):
            s.cfg.provider = "openrouter:test/planner"
            s.cfg.max_turns = 10
            await send(ws, "input.text.append", text="draw a box in Excalidraw")
            c = (await until(ws, "computer.commands"))["cmds"][0]
            await refuse(ws, c, CLIENT_ERROR)
            error = await until(ws, "error")
            await until(ws, "task.updated", state="stopped")
            return error["message"]

    message = asyncio.run(run())
    assert message == "Task stopped: " + NO_INPUT_PERMISSION
    assert len(seen) == 1  # no second turn drawing into nothing


def test_an_instant_command_says_what_to_turn_on(monkeypatch):
    NoNetwork(monkeypatch)

    async def run():
        async with client("background") as (ws, s):
            await send(ws, "input.text.append", text="next tab")
            c = (await until(ws, "computer.commands"))["cmds"][0]
            assert c["line"] == "press control+tab"
            await refuse(ws, c, CLIENT_ERROR)
            err = await until(ws, "error", code="instant")
            await asyncio.wait_for(s.job, 3)
            return err["message"]

    assert asyncio.run(run()) == f"“next tab” did not run: {NO_INPUT_PERMISSION}"


def test_insert_says_what_to_turn_on(monkeypatch):
    async def run():
        async with client("background") as (ws, s):
            await send(ws, "client.state", **FIELD_FOCUS)
            await send(ws, "answer.insert", text="The meeting is at 3 pm.")
            c = (await until(ws, "computer.commands"))["cmds"][0]
            await refuse(ws, c, CLIENT_ERROR)
            err = await until(ws, "error", code="insert")
            await asyncio.wait_for(s.job, 3)
            return err["message"]

    assert asyncio.run(run()) == f"Insert did not run: {NO_INPUT_PERMISSION}"
